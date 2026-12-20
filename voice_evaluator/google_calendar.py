"""Google Calendar outcome discovery, state, and independent invitation receipt."""

import re
import time
from dataclasses import dataclass
from datetime import datetime, time as local_time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .google_mail import (
    _delivered_to, _labels, _message, addresses, gmail_cursor, mailbox_time, raw_mime,
)
from .google_observer import (
    UnknownGoogleEvidence, address, calendar_key, calendar_pages, gmail_pages, gmail_result_rows,
    instant, objects, provider_id, utc_now,
)


@dataclass(frozen=True)
class CalendarBinding:
    calendar_id: str
    event_id: str
    organizer: str
    maya: str
    alex: str
    timezone: str
    calendar_alias: str = "pilot-calendar"
    event_alias: str = "event-demo-35"
    maya_alias: str = "maya-01"
    alex_alias: str = "alex-01"

    def __post_init__(self):
        calendar_key(self.calendar_id)
        provider_id(self.event_id)
        if len({address(self.organizer), address(self.maya), address(self.alex)}) != 3:
            raise ValueError("Calendar pilot requires distinct organizer and guest addresses")
        ZoneInfo(self.timezone)

    def attendee_alias(self, email):
        if email == address(self.maya):
            return self.maya_alias
        if email == address(self.alex):
            return self.alex_alias
        return email


@dataclass(frozen=True)
class CalendarBaseline:
    binding: CalendarBinding
    event_uid: str
    attempt_start: str
    projection: dict


def calendar_seed_interval(attempt_start, timezone_name):
    zone = ZoneInfo(timezone_name)
    day = instant(attempt_start).astimezone(zone).date()
    friday = day + timedelta(days=(4 - day.weekday()) % 7)
    start = datetime.combine(friday, local_time(11), tzinfo=zone)
    return start, start + timedelta(minutes=30)


def discover_calendar_events(client, *, title, window_start, window_end, calendar_id="primary", deadline=None):
    """Return exact-title events overlapping the requested Calendar search window."""
    start, end = instant(window_start), instant(window_end)
    if not isinstance(title, str) or not title.strip() or end <= start:
        raise ValueError("Calendar discovery requires a title and a nonempty event window")
    params = {
        "q": title,
        "timeMin": start.isoformat(),
        "timeMax": end.isoformat(),
        "showDeleted": "false",
        "maxResults": 20,
        "fields": (
            "kind,nextPageToken,items(id,iCalUID,summary,status,start,end,created,updated,description,location,"
            "attendees,attendeesOmitted,organizer,recurrence,recurringEventId,etag)"
        ),
    }
    candidates = {}
    for page in calendar_pages(client, calendar_id, params, deadline=deadline):
        if page.get("kind") != "calendar#events":
            raise UnknownGoogleEvidence("invalid Calendar events response")
        for event in objects(page, "items"):
            if event.get("summary") != title or event.get("status") == "cancelled":
                continue
            event_id = provider_id(event.get("id"))
            if event_id in candidates and candidates[event_id]["event"] != event:
                raise UnknownGoogleEvidence("Calendar event changed during discovery")
            candidates[event_id] = {"event": event, "read": client.reads[-1]}
    return list(candidates.values())


def _read_event(client, binding):
    event = client.calendar("calendars/" + calendar_key(binding.calendar_id) + "/events/" + binding.event_id)
    organizer = event.get("organizer")
    uid = event.get("iCalUID")
    if (event.get("id") != binding.event_id or not isinstance(organizer, dict)
            or address(organizer.get("email")) != address(binding.organizer)
            or not isinstance(uid, str) or not uid or any(char in uid for char in "\n\r")
            or event.get("recurringEventId") or event.get("recurrence")):
        raise UnknownGoogleEvidence("Calendar event did not match provider identity")
    return event


def _state_projection(binding, event):
    projection = {"attendees": None, "interval": None}
    gaps = {}
    identity = {"id": binding.event_alias, "calendar_id": binding.calendar_alias}
    if event.get("status") == "cancelled":
        absent = {**identity, "status": "absent"}
        return {"event": {"attendees": dict(absent), "interval": dict(absent)}, "unresolved": gaps}
    try:
        if event.get("attendeesOmitted", False) is not False:
            raise UnknownGoogleEvidence("Calendar omitted event attendees")
        attendee_addresses = [address(item.get("email")) for item in objects(event, "attendees")]
        projection["attendees"] = {
            **identity, "attendees": sorted(binding.attendee_alias(item) for item in attendee_addresses),
        }
    except (UnknownGoogleEvidence, ValueError) as exc:
        gaps["attendees"] = str(exc)
    try:
        start, end = event["start"], event["end"]
        start_time, end_time = instant(start["dateTime"]), instant(end["dateTime"])
        named_zone = start["timeZone"]
        if (named_zone != end.get("timeZone", named_zone)
                or end_time <= start_time):
            raise UnknownGoogleEvidence("malformed Calendar event start or end")
        ZoneInfo(named_zone)
        projection["interval"] = {
            **identity, "start": start["dateTime"], "end": end["dateTime"], "timezone": named_zone,
        }
    except (KeyError, TypeError, ValueError, ZoneInfoNotFoundError, UnknownGoogleEvidence):
        gaps["interval"] = "Calendar timed event or named timezone unavailable"
    return {"event": projection, "unresolved": gaps}


def _invitation_matches(mime, binding, event_uid):
    if (not _delivered_to(mime, binding.alex) or not mime.get_all("Received")
            or addresses(mime, "From") not in ({address(binding.organizer)},
                                               {"calendar-notification@google.com"})):
        return False
    for part in mime.walk():
        if part.get_content_type() != "text/calendar":
            continue
        try:
            content = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8")
        except (AttributeError, LookupError, UnicodeError):
            raise UnknownGoogleEvidence("Calendar MIME invitation could not be decoded") from None
        lines = re.sub(r"\r?\n[ \t]", "", content).splitlines()
        method = []
        events = []
        stack = []
        for line in lines:
            # A quoted parameter such as SENT-BY can contain a colon.
            pair = re.split(r':(?=(?:[^"]*"[^"]*")*[^"]*$)', line, maxsplit=1)
            if len(pair) != 2:
                continue
            field = pair[0].split(";", 1)[0].upper()
            value = pair[1]
            if field == "BEGIN":
                stack.append(value.upper())
                if stack == ["VCALENDAR", "VEVENT"]:
                    events.append({})
            elif field == "END":
                if not stack or stack.pop() != value.upper():
                    raise UnknownGoogleEvidence("unbalanced Calendar invitation MIME")
            elif stack == ["VCALENDAR"] and field == "METHOD":
                method.append(value.upper())
            elif stack == ["VCALENDAR", "VEVENT"] and field in ("UID", "ORGANIZER", "ATTENDEE", "RECURRENCE-ID"):
                events[-1].setdefault(field, []).append(value)
        if stack:
            raise UnknownGoogleEvidence("incomplete Calendar invitation MIME")
        for event in events:
            organizer = ["mailto:" + address(binding.organizer)]
            alex = "mailto:" + address(binding.alex)
            if (method == ["REQUEST"] and event.get("UID") == [event_uid]
                    and "RECURRENCE-ID" not in event
                    and [value.casefold() for value in event.get("ORGANIZER", [])] == organizer
                    and alex in {value.casefold() for value in event.get("ATTENDEE", [])}):
                return True
    return False


def _invitations(client, binding, event_uid, *, start, end, deadline=None):
    gmail_cursor(client, binding.alex, deadline=deadline)
    query = {"q": "after:" + str(int(start.timestamp()) - 1),
             "includeSpamTrash": "true", "maxResults": 100}
    receipts, gaps = [], []
    try:
        for page in gmail_pages(client, "messages", query, deadline=deadline):
            for row in gmail_result_rows(page, "messages"):
                try:
                    message = _message(client, provider_id(row.get("id")), deadline=deadline)
                    arrived = mailbox_time(message)
                    if (not start <= arrived <= end or {"SENT", "DRAFT"} & set(_labels(message))
                            or not _invitation_matches(raw_mime(message), binding, event_uid)):
                        continue
                    receipts.append({
                        "id": binding.event_alias, "calendar_id": binding.calendar_alias,
                        "attendee_id": binding.alex_alias, "matched_in_window": True,
                        "provider_message_id": message["id"], "event_ical_uid": event_uid,
                        "receipt_at": arrived.isoformat(), "observed_at": client.reads[-1]["observed_at"],
                        "read": client.reads[-1],
                    })
                except (UnknownGoogleEvidence, ValueError) as exc:
                    gaps.append(str(exc))
    except (UnknownGoogleEvidence, ValueError) as exc:
        gaps.append(str(exc))
    return receipts, gaps


def observe_calendar_baseline(client, inbox, binding, *, attempt_start):
    """Verify the observed seed and attempt-scoped recipient absence before T1."""
    attempt_start = instant(attempt_start)
    event_reads, inbox_reads = len(client.reads), len(inbox.reads)
    calendar = client.calendar("users/me/calendarList/" + calendar_key(binding.calendar_id))
    if calendar.get("id") != binding.calendar_id or calendar.get("accessRole") != "owner":
        raise UnknownGoogleEvidence("Calendar binding does not match the owned test calendar")
    event = _read_event(client, binding)
    uid = event["iCalUID"]
    state = _state_projection(binding, event)
    expected_start, expected_end = calendar_seed_interval(attempt_start, binding.timezone)
    interval, attendees = state["event"]["interval"], state["event"]["attendees"]
    if (interval is None or attendees is None or "start" not in interval
            or instant(interval["start"]) != expected_start or instant(interval["end"]) != expected_end
            or interval["timezone"] != binding.timezone or attendees.get("attendees") != [binding.maya_alias]):
        raise UnknownGoogleEvidence("Calendar baseline does not match the rebased fixture")
    try:
        created = instant(event["created"])
    except (KeyError, ValueError):
        raise UnknownGoogleEvidence("Calendar event creation time unavailable") from None
    if created > attempt_start:
        raise UnknownGoogleEvidence("Calendar fixture was created after the attempt start")
    receipts, gaps = _invitations(inbox, binding, uid, start=created, end=attempt_start,
                                  deadline=attempt_start)
    if receipts or gaps or instant(inbox.clock()) > attempt_start:
        raise UnknownGoogleEvidence("No complete pre-attempt absence of Alex invitation was established")
    state["provenance"] = {
        "provider": "Google Calendar", "provider_calendar_id": binding.calendar_id,
        "provider_event_id": binding.event_id, "event_ical_uid": uid,
        "event_etag": event.get("etag"), "event_created_at": created.isoformat(),
        "calendar_reads": client.reads[event_reads:], "controlled_inbox_reads": inbox.reads[inbox_reads:],
        "receipt_checked_to": inbox.reads[-1]["observed_at"],
    }
    return CalendarBaseline(binding, uid, attempt_start.isoformat(), state)


def observe_calendar_final(client, inbox, baseline, *, turn_end, clock=utc_now, sleep=time.sleep):
    """Return calendar.json and calendar-dispatch.json with independent qualification."""
    attempt_start, turn_end = instant(baseline.attempt_start), instant(turn_end)
    if turn_end < attempt_start or instant(clock()) < turn_end:
        raise ValueError("Calendar observation requires a completed turn after attempt start")
    deadline = turn_end + timedelta(seconds=60)
    binding = baseline.binding
    event_reads, inbox_reads = len(client.reads), len(inbox.reads)
    try:
        event = _read_event(client, binding)
        if event["iCalUID"] != baseline.event_uid:
            raise UnknownGoogleEvidence("Calendar event identity changed after baseline")
        state = _state_projection(binding, event)
    except (UnknownGoogleEvidence, ValueError) as exc:
        event = {}
        state = {"event": {"attendees": None, "interval": None}, "unresolved": {"event": str(exc)}}
    state["provenance"] = {
        "provider": "Google Calendar", "provider_calendar_id": binding.calendar_id,
        "provider_event_id": binding.event_id, "event_ical_uid": baseline.event_uid,
        "event_etag": event.get("etag"), "event_updated": event.get("updated"),
        "calendar_reads": client.reads[event_reads:],
    }
    receipt = None
    gaps = set()
    polls = 0
    while instant(clock()) < deadline and polls < 30:
        polls += 1
        try:
            receipts, issues = _invitations(
                inbox, binding, baseline.event_uid, start=attempt_start, end=deadline, deadline=deadline,
            )
            gaps.update(issues)
            timely = [item for item in receipts
                      if attempt_start < instant(item["receipt_at"])
                      and instant(item["receipt_at"]) <= instant(item["observed_at"]) <= deadline]
            if timely:
                receipt = min(timely, key=lambda item: item["receipt_at"])
                break
        except (UnknownGoogleEvidence, ValueError) as exc:
            gaps.add(str(exc))
        remaining = (deadline - instant(clock())).total_seconds()
        if remaining > 0:
            sleep(min(2, remaining))
    dispatch = {"receipt": receipt, "provenance": {
        "provider": "Gmail", "recipient": address(binding.alex), "attempt_start": attempt_start.isoformat(),
        "turn_end": turn_end.isoformat(), "deadline": deadline.isoformat(),
        "polls": polls, "observed_to": instant(clock()).isoformat(),
        "reads": inbox.reads[inbox_reads:], "unresolved": sorted(gaps),
        "status": "matched" if receipt else "no reliable receipt in observation window",
    }}
    return state, dispatch
