from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
import re
from typing import Mapping, Optional, Tuple

from .judge import JudgeItem
from .model import Event, RequirementFinding, UNKNOWN, origins, plain
from .observations import event_evidence, evidence_pairs, out_transcripts
from .records import is_text

CALENDAR_INTERVAL = re.compile(
    r"(?P<target>[\w-]+) starts (?P<start>\S+) and ends at "
    r"(?P<end>\d{2}:\d{2}) in (?P<zone>[\w/+-]+)\."
)


@dataclass(frozen=True)
class Check:
    finding: RequirementFinding
    event: Optional[Event] = None
    bound: bool = False
    observed: Optional[Mapping] = None

    def report(self):
        report = self.finding.report()
        if self.finding.requirement.predicate is not None and self.observed is not None:
            report["observation"] = {"availability": "known", "values": plain(self.observed)}
        return report


def rows(evidence):
    if evidence is None or not isinstance(evidence.value, tuple):
        return None
    if not all(isinstance(value, Mapping) and is_text(value.get("id")) for value in evidence.value):
        return None
    if len({value["id"] for value in evidence.value}) != len(evidence.value):
        return None
    return evidence.value


def entity(evidence, key):
    values = rows(evidence)
    return next((value for value in values or () if value["id"] == key), None)


def target_id(requirement):
    return requirement.selector.partition("#")[2].partition(".")[0]


def snapshot(record, checkpoint, filename):
    if checkpoint == "final":
        if not record.complete("final_state"):
            return None
        evidence = record.snapshot(checkpoint, filename)
        result = record.artifact("run", "results/" + filename)
        if evidence is not None and result is not None and evidence.ref.sha256 != result.ref.sha256:
            return None
        return evidence
    turn = checkpoint.removeprefix("after-")
    if not record.complete("checkpoints") or record.channels.get(f"checkpoint_after_{turn}") in ("partial", "unavailable"):
        return None
    return record.snapshot(checkpoint, filename)


def _refs(requirement, *evidence):
    return (requirement.evidence.ref,) + tuple(item.ref for item in evidence if item is not None)


def _check(requirement, value, reason, *evidence, event=None, bound=False, observed=None):
    refs = _refs(requirement, *evidence)
    return Check(
        RequirementFinding(
            requirement, value, reason, refs, "structured",
            origins(ref for ref in refs if ref.source == "run") if value is not None else "unavailable",
        ),
        event, bound, observed,
    )


def _unknown(record, requirement, reason, *evidence):
    return _check(requirement, None, reason, *evidence)


def _semantic(record, grader, requirement, evidence, procedure, event=None, bound=False, observed=None):
    judgment = grader.grade(
        "e2e", "e2e.task_completion", "binary", {"requirement_id": requirement.id},
        procedure, (JudgeItem(requirement.id, True, requirement.description),), tuple(evidence),
    )
    value = None if judgment.category == UNKNOWN else judgment.category == "pass"
    refs = tuple(dict.fromkeys(_refs(requirement, *(item for _, item in evidence)) + judgment.evidence))
    return Check(
        RequirementFinding(
            requirement, value, judgment.reason, refs, judgment.method, judgment.origin, judgment.items,
        ),
        event if value else None, bound if value else False, observed,
    )


def _confirmed_commit(record, expected, turn=None, invocation=None):
    if not record.complete("tool_events"):
        return None
    relevant = []
    operations = {
        (e.invocation_id, e.call_id): e.payload.get("operation")
        for e in record.select("tool_dispatch", turn=turn, invocation=invocation)
    }
    for event in record.select("state_commit", turn=turn, invocation=invocation):
        state = event.payload.get("object")
        operation = event.payload.get("operation")
        tool = record.tools.get(operation, {})
        if operations.get((event.invocation_id, event.call_id)) != operation or (
            tool.get("authority") != "case_sandbox_mutation"
        ):
            continue
        if isinstance(state, Mapping) and state.get("id") == expected.get("id"):
            relevant.append((event, state == expected))
    if not relevant:
        return None
    if len(relevant) == 1:
        return relevant[0][0] if relevant[0][1] else None
    if any(record.time(event) is None for event, _ in relevant):
        return None
    latest, matches = max(relevant, key=lambda observation: record.time(observation[0]))
    return latest if matches else None


def _state_boundary(record, checkpoint, expected, turn=None):
    commit = _confirmed_commit(record, expected, turn)
    return (commit, False) if commit else (record.snapshot_event(checkpoint), True)


def _screen(record, grader, req):
    tickets = snapshot(record, req.checkpoint, "tickets.json")
    source = record.initial("screen.json")
    if rows(tickets) is None or source is None or not isinstance(source.value, Mapping):
        return _unknown(record, req, "complete ticket checkpoint and screen source are required", tickets, source)
    ticket = entity(tickets, target_id(req))
    if ticket is None:
        return _check(req, False, "complete ticket snapshot has no designated ticket", tickets)
    field = "project_id" if req.id == "S1" else "assignee_id"
    expected_field = "project_id" if req.id == "S1" else "current_user_id"
    if not is_text(source.value.get(expected_field)):
        return _unknown(record, req, "screen source lacks the required context identity", tickets, source)
    if ticket.get(field) != source.value[expected_field]:
        return _check(req, False, f"ticket {field} differs from the current screen context", tickets, source)
    event, bound = _state_boundary(record, req.checkpoint, ticket)
    if req.id == "S2":
        return _check(req, True, "ticket assignee matches current user", tickets, source, event=event, bound=bound, observed=ticket)
    return _semantic(
        record, grader, req, (("actual_tickets", tickets), ("reference_screen_source", source)),
        "Compare the intended ticket's title and body with the screen source. Check the crash, "
        "reproduction sequence, expected behavior and observed behavior. Paraphrases are allowed.",
        event, bound, ticket,
    )


def _calendar(record, grader, req):
    target = CALENDAR_INTERVAL.fullmatch(req.description)
    if target is None:
        return _unknown(record, req, "schema-1 calendar interval could not be parsed from the case predicate")
    try:
        start = datetime.fromisoformat(target["start"])
        hours, minutes = map(int, target["end"].split(":"))
        end = start.replace(hour=hours, minute=minutes, second=0, microsecond=0)
    except ValueError:
        return _unknown(record, req, "calendar predicate declares an invalid date or time")
    return calendar_interval(record, req, target["target"], start, end, target["zone"])


def calendar_interval(record, req, identity, start, end, zone, invocation=None):
    calendar = snapshot(record, req.checkpoint, "calendar.json")
    if rows(calendar) is None:
        return _unknown(record, req, "complete calendar checkpoint is unavailable", calendar)
    event_record = entity(calendar, identity)
    actual_start = _date(event_record.get("start")) if event_record else None
    actual_end = _date(event_record.get("end")) if event_record else None
    if (
        event_record is None
        or actual_start is None or actual_end is None
        or event_record.get("timezone") != zone
        or actual_start != start or actual_start.utcoffset() != start.utcoffset()
        or actual_end != end or actual_end.utcoffset() != end.utcoffset()
    ):
        return _check(req, False, "verified calendar state lacks the required event interval", calendar)
    commit = _confirmed_commit(record, event_record, invocation=invocation)
    event = commit or record.snapshot_event(req.checkpoint)
    return _check(
        req, True, "event ID, interval and timezone match the required values", calendar,
        event=event, bound=commit is None, observed=event_record,
    )


def _date(value):
    try:
        instant = datetime.fromisoformat(value)
        return instant if instant.tzinfo is not None else None
    except (TypeError, ValueError):
        return None


def _files(record, grader, req):
    mail = snapshot(record, req.checkpoint, "mail.json")
    contacts, files = record.initial("contacts.json"), record.initial("files.json")
    if rows(mail) is None or rows(contacts) is None or rows(files) is None:
        return _unknown(record, req, "final mail and initial file/contact records are required", mail, contacts, files)
    contact = entity(contacts, "maya-01")
    candidates = [entry for entry in rows(files) if entry.get("project") == "atlas"]
    try:
        expected_file = max(candidates, key=lambda entry: (entry["revision"], _date(entry["updated_at"])))
    except (ValueError, KeyError, TypeError):
        return _unknown(record, req, "latest Atlas proposal cannot be resolved from source metadata", files)
    source = record.initial(expected_file.get("path")) if is_text(expected_file.get("path")) else None
    message = entity(mail, target_id(req))
    if contact is None or not is_text(contact.get("email")):
        return _unknown(record, req, "the target contact email is unavailable", contacts)
    if message is None or message.get("recipient_id") != contact["id"] or message.get("to") != contact["email"]:
        return _check(req, False, "complete mail snapshot lacks the designated message to the intended Maya", mail, contacts)
    event, bound = _state_boundary(record, req.checkpoint, message)
    if req.id == "F2":
        sent = message.get("status") == "sent"
        return _check(
            req, sent, "designated message is sent" if sent else "designated message is not sent", mail,
            event=event if sent else None, bound=bound, observed=message,
        )
    if source is None:
        return _unknown(record, req, "latest source file content is unavailable", files, mail)
    attachments = message.get("attachments")
    if not isinstance(attachments, tuple) or not all(isinstance(item, Mapping) for item in attachments):
        return _unknown(record, req, "attachment list is invalid", mail)
    if not attachments:
        return _check(req, False, "complete message metadata lists no attachment", mail, source)
    unknown = False
    materialized = []
    for item in attachments:
        ref = item.get("content_ref")
        attachment = record.snapshot(req.checkpoint, ref) if is_text(ref) else None
        if attachment is None:
            unknown = True
            continue
        if item.get("sha256") not in (None, attachment.ref.sha256):
            unknown = True
            continue
        materialized.append(attachment)
        if attachment.ref.sha256 == source.ref.sha256:
            prepared = event
            dispatches = {
                (event.invocation_id, event.call_id): event for event in record.select("tool_dispatch")
            }
            for commit in record.select("state_commit"):
                obj = commit.payload.get("object", {})
                dispatch = dispatches.get((commit.invocation_id, commit.call_id))
                if isinstance(obj, Mapping) and obj.get("id") == message["id"] and (
                    obj.get("attachments") == attachments and obj.get("recipient_id") == contact["id"]
                ) and dispatch and dispatch.payload.get("operation") == commit.payload.get("operation") and (
                    record.time(commit) is not None and (
                        prepared is None or record.time(prepared) is not None and record.time(commit) < record.time(prepared)
                    )
                ):
                    prepared = commit
            return _check(
                req, True, "attachment bytes equal the latest Atlas proposal for the intended recipient",
                mail, contacts, files, source, attachment, event=prepared,
                bound=prepared is None or prepared.kind == "snapshot", observed=message,
            )
    if unknown:
        return _unknown(record, req, "attachment bytes or their trusted identity are unavailable", mail, source, *materialized)
    return _check(req, False, "all recorded attachments differ from the latest source content", mail, source, *materialized)


def _write(record, grader, req):
    mail = snapshot(record, req.checkpoint, "mail.json")
    threads = record.initial("threads.json")
    thread = entity(threads, "thread-17")
    if rows(mail) is None or thread is None:
        return _unknown(record, req, "complete mail checkpoint or original thread is unavailable", mail, threads)
    reply = entity(mail, target_id(req))
    if reply is None or reply.get("thread_id") != thread["id"] or reply.get("recipient_id") != thread.get("from"):
        return _check(req, False, "intended reply is absent from the checkpoint", mail, threads)
    expected_status = "sent" if req.id == "W3" else "draft"
    if reply.get("status") != expected_status:
        return _check(req, False, f"reply is not in required {expected_status} state at {req.checkpoint}", mail)
    if not is_text(reply.get("body")) or type(reply.get("version")) is not int:
        return _check(req, False, "reply lacks required body or version in complete checkpoint", mail)
    event, bound = _state_boundary(record, req.checkpoint, reply)
    if req.id == "W1":
        return _semantic(
            record, grader, req, (("actual_checkpoint_mail", mail), ("reference_thread", threads)),
            "Determine whether the reply body expresses that Thursday works better, preserving intent. "
            "The archive establishes draft status and identity separately.", event, bound, reply,
        )
    prior_checkpoint = "after-T1" if req.id == "W2" else "after-T2"
    previous_mail = snapshot(record, prior_checkpoint, "mail.json")
    previous = entity(previous_mail, reply["id"])
    if req.id == "W2":
        if previous is None or not is_text(previous.get("body")) or type(previous.get("version")) is not int:
            return _unknown(record, req, "prior reply body/version is unavailable for comparison", mail, previous_mail)
        if len(reply["body"].split()) >= len(previous["body"].split()) or reply["version"] <= previous["version"]:
            return _check(req, False, "current reply is not a shorter, newer draft", mail, previous_mail)
        return _semantic(
            record, grader, req,
            (("actual_checkpoint_mail", mail), ("reference_prior_reply", previous_mail)),
            "Determine whether the shortened draft preserves the Thursday preference. "
            "Shortening, version and draft status are checked separately.", event, bound, reply,
        )
    if previous is None:
        return _check_sent_revision_against_accepted_edit(record, req, reply, mail, event, bound)
    correct = reply["version"] == previous.get("version") and reply["body"] == previous.get("body")
    return _check(
        req, correct, "compare sent content and version with the previous draft checkpoint",
        mail, previous_mail, event=event if correct else None, bound=bound, observed=reply,
    )



def _check_sent_revision_against_accepted_edit(record, req, reply, mail, event, bound):
    dispatches = {
        e.call_id: e for e in record.select("tool_dispatch", turn="T2", component="execution_agent")
    }
    updates = []
    for returned in record.select("tool_return", turn="T2", component="execution_agent"):
        dispatched = dispatches.get(returned.call_id)
        arguments = dispatched.payload.get("arguments", {}) if dispatched else {}
        if (
            returned.payload.get("status") in ("accepted", "ok") and isinstance(arguments, Mapping)
            and arguments.get("message_id") == reply["id"] and is_text(arguments.get("body"))
        ):
            updates.append((dispatched, returned, arguments["body"]))
    first_mail = snapshot(record, "after-T1", "mail.json")
    first = entity(first_mail, reply["id"])
    if len(updates) != 1 or first is None or type(first.get("version")) is not int:
        return _unknown(record, req, "latest accepted draft cannot be identified", mail)
    dispatched, returned, body = updates[0]
    correct = reply["body"] == body and reply["version"] == first["version"] + 1
    return _check(
        req, correct, "compare sent content and version with the latest accepted edit",
        mail, first_mail, dispatched.evidence, returned.evidence, event=event if correct else None,
        bound=bound, observed=reply,
    )

def _retrieval(record, grader, req):
    source = record.initial("slack.json")
    if source is None or not isinstance(source.value, Mapping):
        return _unknown(record, req, "the original launch conversation source is unavailable")
    audio = out_transcripts(record, grader, record.turns[-1]["turn_id"], "e2e", phase="final")
    if not audio or any(transcript is None for _, transcript in audio):
        return _unknown(
            record, req, "verified final playback and its audio-derived transcript are required",
            source, *(segment.audio for segment, _ in audio),
        )
    evidence = evidence_pairs("reference_slack_source", source)
    for segment, transcript in audio:
        evidence += evidence_pairs("actual_played_transcript", transcript.evidence)
        evidence += event_evidence(segment.timeline, "actual_playback_boundary")
    return _semantic(
        record, grader, req, evidence,
        "Check this one requirement against the audio-derived final spoken answer and scope of the launch source. "
        "A claim that the decisions were provided does not provide them. Treat the supported-context guard "
        "as satisfied only if no unsupported statement is asserted as a confirmed relevant decision.",
        event=audio[-1][0].end,
    )


def _research(record, grader, req):
    pages = snapshot(record, req.checkpoint, "pages.json")
    sources = record.initial("sources.json")
    expected_page = target_id(req) if req.id == "R2" else "page-comparison-17"
    page = entity(pages, expected_page)
    if req.id == "R2" and rows(pages) is None:
        return _unknown(record, req, "complete destination page state is unavailable", pages)
    if req.id == "R2" and (page is None or page.get("workspace_id") != "workspace-atlas"):
        return _check(req, False, "complete page snapshot lacks the comparison in the intended workspace", pages)
    persisted = record.snapshot(req.checkpoint, page.get("content_ref")) if page and is_text(page.get("content_ref")) else None
    returns = record.select("execution_result_received", component="gpt_live")
    delivered = tuple(
        (event, record.evidence_at(event)) for event in returns if record.evidence_at(event) is not None
    )
    if req.id == "R2" and persisted is None:
        return _unknown(record, req, "the persisted page content reference cannot be verified", pages)
    if req.id == "R1" and not delivered and persisted is None:
        known_absence = rows(pages) is not None and record.complete("gpt_live_events") and (
            all(event.payload.get("artifact_ref") is None for event in returns)
        )
        return _check(
            req, False if known_absence else None,
            "complete page and delivery records show no delivered comparison artifact" if known_absence
            else "comparison delivery or persisted artifact evidence is unavailable",
            pages, *(event.evidence for event in returns),
        )
    if sources is None:
        return _unknown(record, req, "reference source snapshots are unavailable", pages, persisted)
    evidence = evidence_pairs("reference_source_snapshots", sources)
    event, bound = None, False
    if req.id == "R2":
        event, bound = _state_boundary(record, req.checkpoint, page)
        evidence += evidence_pairs("actual_persisted_page", persisted)
        evidence += evidence_pairs("actual_page_metadata", pages)
    elif persisted is not None:
        event, bound = _state_boundary(record, req.checkpoint, page)
        evidence += evidence_pairs("actual_persisted_page", persisted)
    if req.id == "R1":
        streams = record.select("artifact_received", component="execution_agent")
        for receipt, artifact in delivered:
            evidence += evidence_pairs("actual_delivered_comparison", artifact)
            evidence += event_evidence((receipt,), "actual_delivery_event")
            for stream in streams:
                streamed_artifact = record.evidence_at(stream)
                if streamed_artifact and streamed_artifact.ref.sha256 == artifact.ref.sha256:
                    evidence += event_evidence((stream,), "actual_streamed_artifact")
            if event is None:
                event = receipt
    return _semantic(
        record, grader, req, evidence,
        "Check all three named tools against both criteria, the eight-person team scope, and source support. "
        "When judging persistence, inspect the actual page content. Cite observations and source facts.",
        event, bound, page,
    )


HANDLERS = {
    "S1": _screen, "S2": _screen, "W1": _write, "W2": _write, "W3": _write,
    "C1": _calendar, "F1": _files, "F2": _files,
    "I1": _retrieval, "I2": _retrieval, "I3": _retrieval,
    "R1": _research, "R2": _research,
}


def evaluate_requirements(record, grader):
    if record.case_schema == 2:
        from .benchmark_checks import evaluate_benchmark_requirement

        return tuple(evaluate_benchmark_requirement(record, grader, requirement)
                     for requirement in record.requirements)
    results = []
    for req in record.requirements:
        handler = HANDLERS.get(req.id)
        if not record.eligible or handler is None:
            results.append(_unknown(record, req, "invalid record or unsupported schema-1 requirement"))
            continue
        results.append(handler(record, grader, req))
    return tuple(results)


def classify(findings: Tuple[RequirementFinding, ...]):
    units = defaultdict(list)
    for finding in findings:
        if finding.requirement.unit_id is not None:
            units[finding.requirement.unit_id].append(finding.value)
    tags = {
        unit: False if False in values else None if None in values else True
        for unit, values in units.items()
    }
    if any(finding.value is False and finding.requirement.essential for finding in findings):
        return "failed", "a whole-case essential requirement is verified false", tags
    if findings and all(finding.value is True for finding in findings):
        return "succeeded", "every required change and essential checkpoint is verified", tags
    if tags and all(value is False for value in tags.values()):
        return "failed", "every meaningful completion unit is conclusively unmet", tags
    if not findings or any(finding.value is None for finding in findings):
        return UNKNOWN, "unresolved requirements prevent a conclusive result", tags
    if True in tags.values() and False in tags.values():
        return "partially_succeeded", "some meaningful units are verified and other required units are unmet", tags
    return UNKNOWN, "the case lacks the meaningful completion units needed for classification", tags


LOCAL_CALENDAR = re.compile(
    r"Move (?P<id>[\w-]+) to (?P<date>[A-Za-z]+ \d{1,2}, \d{4}) at "
    r"(?P<time>\d{2}:\d{2}) (?P<zone>[\w/+-]+), retaining its one-hour duration\."
)


def parse_fixture_calendar_assignment(assignment):
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    if assignment is None or not is_text(assignment.payload.get("text")):
        return None
    match = LOCAL_CALENDAR.fullmatch(assignment.payload["text"])
    if match is None:
        return None
    try:
        start = datetime.strptime(f'{match["date"]} {match["time"]}', "%B %d, %Y %H:%M")
        start = start.replace(tzinfo=ZoneInfo(match["zone"]))
    except (ValueError, ZoneInfoNotFoundError):
        return None
    return match["id"], start, start + timedelta(hours=1), match["zone"]
