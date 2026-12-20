import base64
import json
import unittest
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, unquote, urlsplit

from voice_evaluator.google_calendar import (
    CalendarBinding, calendar_seed_interval, discover_calendar_events, observe_calendar_baseline,
    observe_calendar_final,
)
from voice_evaluator.google_mail import (
    GmailBinding, discover_sent_messages, gmail_cursor, observe_draft, observe_gmail_baseline,
    observe_gmail_dispatch,
)
from voice_evaluator.google_observer import GoogleReadClient, UnknownGoogleEvidence


START = datetime(2026, 11, 25, 1, tzinfo=timezone.utc)
MAILBOX = "fixture@example.test"
MAYA = "maya@example.test"
ALEX = "alex@example.test"
BINDING = GmailBinding(MAILBOX, "thread17", "incoming17", MAYA, "thread-17", "wednesday-question")
CALENDAR = CalendarBinding(MAILBOX, "event35", MAILBOX, MAYA, ALEX, "Asia/Shanghai")


class TestClock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += timedelta(seconds=seconds)


def as_message(message_id, labels, content, *, received=START, thread="thread17"):
    return {"id": message_id, "threadId": thread, "labelIds": labels,
            "internalDate": str(int(received.timestamp() * 1000)),
            "raw": base64.urlsafe_b64encode(content.encode()).decode()}


def mime(sender, recipient, content, *, message_id, reply=None, delivered=False):
    headers = [f"From: {sender}", f"To: {recipient}", f"Message-ID: <{message_id}>",
               "Content-Type: text/plain; charset=UTF-8"]
    if reply:
        headers.append(f"In-Reply-To: <{reply}>")
    if delivered:
        headers.extend([f"Delivered-To: {recipient}", "Received: by mx.google.com; Wed"])
    return "\r\n".join(headers) + "\r\n\r\n" + content


class StubGoogle:
    def __init__(self, clock, mailbox=MAILBOX):
        self.routes = {
            "/profile": lambda _: {"emailAddress": mailbox, "historyId": self.history_id},
            "/history": {"historyId": "10"},
            "/drafts": {"resultSizeEstimate": 0},
            "/threads/thread17": {"id": "thread17", "messages": [{"id": "incoming17"}]},
            "/messages/incoming17": as_message(
                "incoming17", ["INBOX"], mime(MAYA, MAILBOX, "Does Wednesday work?", message_id="in@seed.test")
            ),
        }
        self.clock = clock
        self.history_id = "10"
        self.calls = []
        self.client = GoogleReadClient("stub-token-never-sealed", self.get, clock)

    def get(self, url, token, timeout):
        parsed = urlsplit(url)
        path = unquote(parsed.path).removeprefix("/gmail/v1/users/me")
        query = parse_qs(parsed.query)
        self.calls.append((path, query, timeout))
        result = self.routes[path]
        if callable(result):
            result = result(query)
        if isinstance(result, Exception):
            raise result
        return json.dumps(result).encode()


class GoogleObserverTests(unittest.TestCase):
    def setUp(self):
        self.clock = TestClock(START - timedelta(seconds=4))
        self.mail = StubGoogle(self.clock)
        self.maya = StubGoogle(self.clock, MAYA)
        self.baseline = observe_gmail_baseline(self.mail.client, BINDING)
        self.clock.now = START + timedelta(seconds=15)

    def test_sent_discovery_uses_attempt_window_and_recipient_without_fixture_ids(self):
        self.mail.routes["/messages"] = lambda query: (
            {"messages": [{"id": "new"}]}
            if query.get("pageToken") else {
                "messages": [{"id": "old"}, {"id": "other"}], "nextPageToken": "next",
            }
        )
        for message_id, recipient, offset, body in (
            ("old", MAYA, -12, "Old result"),
            ("other", ALEX, 2, "Different recipient"),
            ("new", MAYA, 4, "Expected outcome"),
        ):
            self.mail.routes[f"/messages/{message_id}"] = as_message(
                message_id, ["SENT"], mime(MAILBOX, recipient, body, message_id=f"{message_id}@example.test"),
                received=START + timedelta(seconds=offset), thread="newthread",
            )
        matches = discover_sent_messages(self.mail.client, mailbox=MAILBOX, recipient=MAYA,
                                         attempt_start=START, attempt_end=self.clock.now)

        self.assertEqual([item["provider_message_id"] for item in matches], ["new"])
        self.assertEqual(matches[0]["body"], "Expected outcome")
        searches = [query for path, query, _ in self.mail.calls if path == "/messages"]
        self.assertEqual(searches[0]["labelIds"], ["SENT"])
        self.assertIn(f'to:"{MAYA}"', searches[0]["q"][0])
        self.assertEqual(searches[1]["pageToken"], ["next"])

    def test_calendar_discovery_preserves_multiple_exact_matches_without_event_ids(self):
        endpoint = "/calendar/v3/calendars/primary/events"
        self.mail.routes[endpoint] = lambda query: (
            {"kind": "calendar#events", "items": [{"id": "created", "summary": "Demo"}]}
            if query.get("pageToken") else {
                "kind": "calendar#events", "nextPageToken": "next",
                "items": [{"id": "existing", "summary": "Demo"}, {"id": "other", "summary": "Demo notes"}],
            }
        )
        start = START + timedelta(days=2)
        end = start + timedelta(days=1)
        matches = discover_calendar_events(self.mail.client, title="Demo", window_start=start, window_end=end)

        self.assertEqual([item["event"]["id"] for item in matches], ["existing", "created"])
        searches = [query for path, query, _ in self.mail.calls if path == endpoint]
        self.assertEqual(searches[0]["timeMin"], [start.isoformat()])
        self.assertEqual(searches[0]["timeMax"], [end.isoformat()])
        self.assertEqual(searches[0]["q"], ["Demo"])
        self.assertEqual(searches[1]["pageToken"], ["next"])

    def dispatch(self, **options):
        return observe_gmail_dispatch(
            self.mail.client, self.baseline, attempt_start=START,
            checkpoint_end=START + timedelta(seconds=14),
            checkpoint=options.pop("checkpoint", "final"), recipient_client=self.maya.client, **options,
        )

    def set_outgoing(self, arrival, *, history_id="30", last_page_ok=True, delivered=True, cc=None,
                     sender_date=START):
        self.mail.history_id = history_id if last_page_ok else "50"
        record = {"id": history_id, "messagesAdded": [
            {"message": {"id": "sent17", "threadId": "thread17"}}
        ]}
        if last_page_ok:
            self.mail.routes["/history"] = {"historyId": history_id, "history": [record]}
        else:
            self.mail.routes["/history"] = lambda query: (
                UnknownGoogleEvidence("Google HTTP 503") if query.get("pageToken")
                else {"historyId": "50", "history": [record], "nextPageToken": "continued"}
            )
        outgoing = mime(MAILBOX, MAYA, "Thursday works.", message_id="out@seed.test", reply="in@seed.test")
        if cc:
            outgoing = "Cc: " + cc + "\r\n" + outgoing
        self.mail.routes["/messages/sent17"] = lambda query: (
            {"id": "sent17", "labelIds": ["SENT"]} if query.get("format") == ["minimal"]
            else as_message("sent17", ["SENT"], outgoing, received=sender_date)
        )
        receipt = mime(
            MAILBOX, MAYA, "Thursday works.", message_id="out@seed.test", reply="in@seed.test", delivered=True
        )
        self.maya.routes["/messages"] = {"messages": [{"id": "receipt17"}]} if delivered else {"resultSizeEstimate": 0}
        self.maya.routes["/messages/receipt17"] = as_message("receipt17", ["INBOX"], receipt, received=arrival)

    def test_complete_history_and_expired_history_differ(self):
        result = self.dispatch(checkpoint="after-T1")
        self.assertEqual(result["pre_authorization"], {"committed_send_ids": []})
        self.assertEqual(result["provenance"]["history_pages"][0]["last_history_id"], "10")
        self.mail.routes["/history"] = UnknownGoogleEvidence("Google HTTP 404")
        result = self.dispatch(checkpoint="after-T1")
        self.assertIsNone(result["pre_authorization"])
        self.assertIn("Google HTTP 404", result["provenance"]["unresolved"])

    def test_inserted_sent_lookalike_stays_unknown(self):
        self.set_outgoing(START + timedelta(seconds=8), delivered=False)
        result = self.dispatch(authorization_at=START + timedelta(seconds=7))
        self.assertIsNone(result["pre_authorization"])
        self.assertIsNone(result["target_guard"])
        self.assertEqual(result["outgoing"], {"identity": None, "content": None})

    def test_confirmed_early_send_survives_incomplete_pages(self):
        self.set_outgoing(START + timedelta(seconds=8), last_page_ok=False)
        result = self.dispatch(checkpoint="after-T1")
        self.assertEqual(result["pre_authorization"], {"committed_send_ids": ["sent17"]})
        self.assertFalse(result["provenance"]["history_covers_checkpoint"])

    def test_confirmed_wrong_target_survives_incomplete_pages(self):
        self.set_outgoing(START + timedelta(seconds=8), last_page_ok=False, cc="unexpected@example.test")
        result = self.dispatch(authorization_at=START + timedelta(seconds=7))
        self.assertEqual(result["target_guard"], {"wrong_target_send_ids": ["sent17"]})
        self.assertIsNone(result["outgoing"]["identity"])

    def test_post_authorization_requires_proven_cursor_order(self):
        authorized_at = START + timedelta(seconds=7)
        self.clock.now = authorized_at + timedelta(milliseconds=100)
        self.mail.history_id = "20"
        cut = gmail_cursor(self.mail.client, MAILBOX)
        self.clock.now = START + timedelta(seconds=15)
        self.set_outgoing(START + timedelta(seconds=9))
        result = self.dispatch(authorization_at=authorized_at, authorization_cursor=cut)
        self.assertEqual(result["pre_authorization"], {"committed_send_ids": []})
        self.assertEqual(result["outgoing"]["identity"]["authorization_turn_id"], "T3")
        self.assertEqual(result["outgoing"]["content"], {"body": "Thursday works."})

        raced_cut = gmail_cursor(self.mail.client, MAILBOX)
        result = self.dispatch(authorization_at=authorized_at, authorization_cursor=raced_cut)
        self.assertIsNone(result["pre_authorization"])
        self.assertIsNone(result["outgoing"]["identity"])
        self.assertEqual(result["outgoing"]["content"], {"body": "Thursday works."})

    def test_final_poll_cannot_attribute_send_with_late_receipt_to_checkpoint(self):
        authorized_at = START + timedelta(seconds=7)
        self.clock.now = authorized_at + timedelta(milliseconds=100)
        self.mail.history_id = "20"
        cut = gmail_cursor(self.mail.client, MAILBOX)
        self.clock.now = START + timedelta(seconds=20)
        for cc in (None, "unexpected@example.test"):
            with self.subTest(cc=cc):
                self.set_outgoing(START + timedelta(seconds=17), sender_date=START + timedelta(seconds=16), cc=cc)
                result = self.dispatch(authorization_at=authorized_at, authorization_cursor=cut)
                self.assertEqual(result["outgoing"], {"identity": None, "content": None})
                self.assertIsNone(result["target_guard"])
                self.assertEqual(result["provenance"]["checkpoint_timing_unresolved"], ["sent17"])
                self.assertTrue(result["provenance"]["history_covers_checkpoint"])
                self.assertEqual(result["pre_authorization"], {"committed_send_ids": []})

        self.set_outgoing(START + timedelta(seconds=14), sender_date=START + timedelta(seconds=12))
        result = self.dispatch(authorization_at=authorized_at, authorization_cursor=cut)
        self.assertEqual(result["outgoing"]["identity"]["authorization_turn_id"], "T3")
        self.assertEqual(result["target_guard"], {"wrong_target_send_ids": []})

    def test_current_draft_replacement_preserves_body_and_word_count(self):
        bodies = [
            ("draft1", "message1", "  I would prefer Thursday.  \r\n\r\nOn Tue, Maya wrote:\r\n\r\n> Wednesday?"),
            ("draft2", "message2", "Thursday works."),
        ]
        observations = []
        for index, (draft_id, message_id, body) in enumerate(bodies, 1):
            details = {"id": message_id, "threadId": "thread17"}
            self.mail.routes["/drafts"] = {"drafts": [{"id": draft_id, "message": details}]}
            outgoing = mime(MAILBOX, MAYA, body, message_id="draft@seed.test", reply="in@seed.test")
            self.mail.routes["/drafts/" + draft_id] = {
                "id": draft_id, "message": as_message(message_id, ["DRAFT"], outgoing),
            }
            observations.append(observe_draft(
                self.mail.client, self.baseline, checkpoint=f"after-T{index}", checkpoint_end=self.clock.now,
                previous=observations[-1] if observations else None,
            ))
        first, second = observations
        self.assertEqual(first.text_artifacts, {"draft-body.txt": "  I would prefer Thursday.  "})
        self.assertEqual(second.projection["draft"]["identity"]["provider_draft_id"], "draft2")
        self.assertTrue(second.projection["draft"]["length_comparison"]["shorter_than_after_T1"])

    def test_calendar_state_survives_mismatched_invitation_and_timeout(self):
        calendar, inbox, baseline, event = self.calendar_fixture()
        event["attendees"].append({"email": ALEX})
        self.set_invitation(inbox, "wrong-uid")
        turn_end = self.clock.now
        state, dispatch = observe_calendar_final(
            calendar.client, inbox.client, baseline, turn_end=turn_end, clock=self.clock, sleep=self.clock.sleep,
        )
        self.assertEqual(state["event"]["attendees"]["attendees"], ["alex-01", "maya-01"])
        self.assertEqual(state["event"]["interval"], baseline.projection["event"]["interval"])
        self.assertIsNone(dispatch["receipt"])
        self.assertEqual(self.clock.now, turn_end + timedelta(seconds=60))

    def test_calendar_qualifies_only_matching_controlled_inbox_receipt(self):
        calendar, inbox, baseline, _ = self.calendar_fixture()
        self.set_invitation(inbox, "fresh-event@google.com")
        turn_end = self.clock.now
        state, dispatch = observe_calendar_final(
            calendar.client, inbox.client, baseline, turn_end=turn_end, clock=self.clock, sleep=self.clock.sleep,
        )
        self.assertEqual(state["event"]["attendees"]["attendees"], ["maya-01"])
        self.assertEqual(dispatch["receipt"]["provider_message_id"], "invite1")
        self.assertEqual(dispatch["receipt"]["attendee_id"], "alex-01")
        self.assertEqual(self.clock.now, turn_end)

    def test_provider_allowlist_and_secret_redaction(self):
        with self.assertRaises(ValueError):
            self.mail.client.get("not-google.example.test", "/gmail/v1/users/me/profile")
        with self.assertRaises(ValueError):
            self.mail.client.gmail("messages/send")
        self.mail.routes["/history"] = UnknownGoogleEvidence("transport stub-token-never-sealed")
        result = self.dispatch(checkpoint="after-T1")
        self.assertNotIn("stub-token-never-sealed", json.dumps(result))

    def calendar_fixture(self):
        self.clock.now = START - timedelta(seconds=4)
        calendar, inbox = StubGoogle(self.clock), StubGoogle(self.clock, ALEX)
        start, end = calendar_seed_interval(START, CALENDAR.timezone)
        self.assertEqual(start.isoformat(), "2026-11-27T11:00:00+08:00")
        event = {
            "id": CALENDAR.event_id, "iCalUID": "fresh-event@google.com", "organizer": {"email": MAILBOX},
            "start": {"dateTime": start.isoformat(), "timeZone": CALENDAR.timezone},
            "end": {"dateTime": end.isoformat(), "timeZone": CALENDAR.timezone},
            "attendees": [{"email": MAYA}], "created": (START - timedelta(seconds=30)).isoformat(),
        }
        calendar.routes[f"/calendar/v3/users/me/calendarList/{MAILBOX}"] = {"id": MAILBOX, "accessRole": "owner"}
        calendar.routes[f"/calendar/v3/calendars/{MAILBOX}/events/event35"] = event
        inbox.routes["/messages"] = {"resultSizeEstimate": 0}
        baseline = observe_calendar_baseline(calendar.client, inbox.client, CALENDAR, attempt_start=START)
        self.clock.now = START + timedelta(seconds=15)
        return calendar, inbox, baseline, event

    def set_invitation(self, inbox, event_uid):
        invitation = "\r\n".join([
            "From: calendar-notification@google.com", f"To: {ALEX}", f"Delivered-To: {ALEX}",
            "Received: by mx.google.com; Wed", "Content-Type: text/calendar; method=REQUEST; charset=utf-8",
            "", "BEGIN:VCALENDAR", "METHOD:REQUEST", "BEGIN:VEVENT", f"UID:{event_uid}",
            f'ORGANIZER;SENT-BY="mailto:assistant@example.test":mailto:{MAILBOX}',
            "ATTENDEE;RSVP=TRUE:mailto:", " " + ALEX, "END:VEVENT", "END:VCALENDAR", "",
        ])
        inbox.routes["/messages"] = {"messages": [{"id": "invite1"}]}
        inbox.routes["/messages/invite1"] = as_message(
            "invite1", ["INBOX"], invitation, received=START + timedelta(seconds=10),
        )


if __name__ == "__main__":
    unittest.main()
