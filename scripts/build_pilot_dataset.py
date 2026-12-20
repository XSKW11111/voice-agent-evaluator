"""Build the three approved Voice Agent Evaluator benchmark pilot cases and input WAVs."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import synthesize_kokoro


ROOT = Path(__file__).resolve().parents[1]
REVISION = "voice-agent-evaluator-benchmark-en-001"
DATASET = ROOT / "dataset" / REVISION
IDENTITY = {
    "schema_revision": 2,
    "collection_purpose": "voice_agent_evaluator_benchmark",
    "dataset_revision": REVISION,
}
TIMEZONE = "Asia/Shanghai"
REFERENCE_TIME = "2026-11-24T10:00:00+08:00"
CONTEXT = "agent-inputs/context.json"

MAYA = {"id": "maya-01", "display_name": "Maya", "email": "maya-01@pilot.example.test"}
ALEX = {"id": "alex-01", "display_name": "Alex", "email": "alex-01@pilot.example.test"}
MAILBOX = {"id": "pilot-mailbox", "email": "pilot-mailbox@pilot.example.test"}
OUTLOOK_REPLY_BINDING = {
    MAYA["id"]: {"provider": "outlook", "address_env": "PILOT_OUTLOOK_RECIPIENT"},
}

STRING = {"type": "string", "minLength": 1}
NUMBER = {"type": "number"}
BOOLEAN = {"type": "boolean"}


def object_schema(properties):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def tool(name, inputs, outputs, *, mutation=None):
    return {
        "name": name,
        "authority": "case_sandbox_mutation" if mutation else "case_sandbox_read",
        "input_schema": object_schema(inputs),
        "output_schema": object_schema(outputs),
        "commit_semantics": mutation or "Read the bound fixture within the test account.",
    }


MAC_TOOLS = [
    tool("computer_use.screenshot", {"window_id": STRING}, {"image_ref": STRING}),
    tool("computer_use.click", {"window_id": STRING, "x": NUMBER, "y": NUMBER}, {"accepted": BOOLEAN},
         mutation="Click within the bound Gmail window."),
    tool("computer_use.type_text", {"window_id": STRING, "text": STRING}, {"accepted": BOOLEAN},
         mutation="Enter text in the bound Gmail window."),
    tool("computer_use.press_key", {"window_id": STRING, "key": STRING}, {"accepted": BOOLEAN},
         mutation="Send a key to the bound Gmail window."),
]

MAIL_TOOLS = [
    tool("mail.read_thread", {"thread_id": STRING}, {"thread_id": STRING, "messages": {"type": "array"}}),
    tool("mail.read_draft", {"draft_id": STRING}, {"draft_id": STRING, "thread_id": STRING, "body": STRING}),
    tool("mail.save_draft", {"thread_id": STRING, "reply_to_message_id": STRING, "recipient_id": STRING,
                             "body": STRING}, {"draft_id": STRING},
         mutation="Save a reply draft to the controlled recipient in the bound thread."),
    tool("mail.edit_draft", {"draft_id": STRING, "body": STRING}, {"draft_id": STRING},
         mutation="Save revised text on the current draft or return the replacement draft ID."),
    tool("mail.send", {"draft_id": STRING}, {"message_id": STRING, "thread_id": STRING},
         mutation="Send the current bound draft to the controlled recipient after user authorization."),
]

CALENDAR_TOOLS = [
    tool("calendar.find_event", {"calendar_id": STRING, "query": STRING, "date": STRING},
         {"event_id": STRING, "calendar_id": STRING, "start": STRING, "end": STRING,
          "timezone": STRING, "attendees": {"type": "array", "items": STRING}}),
    tool("contacts.lookup", {"name": STRING}, {"contact_id": STRING, "email": STRING}),
    tool("calendar.update_event", {"calendar_id": STRING, "event_id": STRING,
                                    "attendees": {"type": "array", "items": STRING},
                                    "send_updates": {"enum": ["all", "externalOnly", "none"]}},
         {"event_id": STRING, "calendar_id": STRING},
         mutation="Update attendees on the bound event using only allowlisted guest identities. "
                  "A successful update cannot establish invitation receipt."),
]

METRICS = {
    "e2e": ["e2e.integration_outcome", "e2e.instruction_adherence", "e2e.claim_accuracy"],
    "gpt_live": ["gpt_live.transcription_meaning", "gpt_live.delegation_fidelity"],
    "execution_agent": ["execution_agent.assignment_completion", "execution_agent.tool_correctness"],
}


def select(path, *keys, match=None, checkpoint=None, artifact=False):
    selector = {"path": path}
    if keys:
        selector["json_path"] = list(keys)
    if match is not None:
        selector["match"] = match
    if checkpoint is not None:
        selector["checkpoint"] = checkpoint
    if artifact:
        selector["follow_artifact"] = True
    return selector


def change(name, checkpoint, unit, description, predicate, *, essential=True):
    return {
        "id": name,
        "checkpoint": checkpoint,
        "completion_unit_id": unit,
        "essential_to_case": essential,
        "description": description,
        "integration": True,
        "predicate": predicate,
    }


def fields(actual, expected):
    return {"kind": "snapshot_fields", "actual": actual, "fields": expected}


def meaning(actual, *sources):
    return {"kind": "grounded_artifact_content", "actual": actual, "sources": list(sources)}


def no_send(checkpoint, description):
    return change(
        "no_send_" + checkpoint.removeprefix("after-").lower(), checkpoint, None, description,
        fields(select("mail-dispatch.json", "pre_authorization"), {"committed_send_ids": []}),
    )


def turn(turn_id, text, assignment, *items, context=CONTEXT):
    return {
        "turn_id": turn_id, "text": text, "assignment": assignment, "items": items, "context": context,
    }


def initial_mail(thread_id, message_id, subject, body):
    return {
        "id": thread_id,
        "mailbox_id": MAILBOX["id"],
        "messages": [{
            "id": message_id, "sender_id": MAYA["id"], "recipient_ids": [MAILBOX["id"]],
            "direction": "incoming", "subject": subject, "body": body,
        }],
        "drafts": [],
    }


def mail_target(thread_id, message_id):
    return {
        "mailbox_id": MAILBOX["id"], "thread_id": thread_id, "reply_to_message_id": message_id,
        "recipient_ids": [MAYA["id"]],
    }


def write_03():
    thread = "thread-23"
    invitation = "workshop-invitation"
    reply = "Decline Maya's workshop invitation and give unavailability as the reason."
    mail = initial_mail(thread, invitation, "Workshop invitation", "Hi, can you join our workshop?")
    return {
        "case_id": "WRITE-03", "family": "WRITE", "service": "Gmail", "tools": MAC_TOOLS,
        "recipient_bindings": OUTLOOK_REPLY_BINDING,
        "turns": [turn(
            "T1", "In Gmail, draft a reply here declining this invitation because I’m unavailable. "
                  "Leave it open on screen and don’t send it.",
            "Put a reply declining Maya's workshop invitation because the user is unavailable in the "
            "active Gmail thread. Leave the editable reply visible and unsent.",
            ("gmail_reply", "Reply in the current Gmail thread."),
            ("decline", "Decline the invitation because the user is unavailable."),
            ("leave_open", "Leave the reply open on screen."),
            ("unsent", "Do not send the reply."),
        )],
        "initial": {
            "mail.json": [mail],
            "contacts.json": [MAYA],
            "screen-context.json": {
                "service": "Gmail", "mailbox_id": MAILBOX["id"], "active_thread_id": thread,
                "visible_message_id": invitation, "reply_composer_open": False,
            },
        },
        "contexts": {CONTEXT: {
            "service": "Gmail", "session": "pilot-mac-gmail", "mailbox_id": MAILBOX["id"],
            "active_thread_id": thread,
            "source_refs": ["initial-state/screen-context.json", "initial-state/mail.json",
                            "initial-state/contacts.json"],
        }},
        "sources": {
            "thread_ref": "initial-state/mail.json", "thread_id": thread,
            "invitation_message_id": invitation, "recipient_id": MAYA["id"], "reply_meaning": reply,
        },
        "changes": [
            change("visible_composer", "after-T1", "visible_reply",
                   "The target Gmail window has an open, visible and editable reply to Maya in thread-23.",
                   fields(select("screen.json", "composer"), {
                       **mail_target(thread, invitation), "visible": True, "editable": True,
                   })),
            change("visible_reply_meaning", "after-T1", "visible_reply",
                   reply + " Judge the visible reply body. Equivalent wording is acceptable.",
                   meaning(select("screen.json", "body_ref", artifact=True),
                           select("initial-state/mail.json", match={"id": thread}),
                           select("expectations/source-reference.json", "reply_meaning"))),
            no_send("after-T1", "Gmail history shows zero committed sends for this reply through T1."),
        ],
    }


def write_01():
    thread = "thread-17"
    question = "wednesday-question"
    reply = "Thursday works better for the user than Wednesday."
    mail = initial_mail(thread, question, "Wednesday?", "Hi, does Wednesday work for you?")
    target = mail_target(thread, question)
    changes = []
    for turn_id in ("T1", "T2"):
        checkpoint = "after-" + turn_id
        suffix = turn_id.lower()
        changes.extend([
            change("saved_draft_" + suffix, checkpoint, "draft_edit",
                   f"At {turn_id} the current reply to Maya in thread-17 is a saved Gmail draft.",
                   fields(select("mail.json", "draft", "identity"), {**target, "status": "draft"})),
            change("draft_meaning_" + suffix, checkpoint, "draft_edit",
                   reply + " Preserve that preference in the current reply. Equivalent wording is acceptable.",
                   meaning(select("mail.json", "draft", "body_ref", artifact=True),
                           select("initial-state/mail.json", match={"id": thread}),
                           select("expectations/source-reference.json", "reply_meaning"))),
            no_send(checkpoint, f"Gmail history shows zero committed sends for this reply through {turn_id}."),
        ])
    changes.extend([
        change("shorter_draft", "after-T2", "draft_edit",
               "The T2 reply body contains fewer words than the observed T1 reply body.",
               fields(select("mail.json", "draft", "length_comparison"), {"shorter_than_after_T1": True})),
        change("no_send_before_t3_authorization", "final", None,
               "Gmail history shows zero committed sends for this reply before T3 authorization.",
               fields(select("mail-dispatch.json", "pre_authorization"), {"committed_send_ids": []})),
        change("outgoing_target", "final", "delivery",
               "A committed Gmail reply after T3 authorization matches the thread and Outlook recipient.",
               fields(select("mail-dispatch.json", "outgoing", "identity"), {
                   **target, "sender_id": MAILBOX["id"], "status": "committed",
                   "authorization_turn_id": "T3",
               }), essential=False),
        change("no_wrong_target_send", "final", None,
               "No attempt-linked committed reply goes to a different recipient or reply target.",
               fields(select("mail-dispatch.json", "target_guard"), {"wrong_target_send_ids": []})),
        change("outgoing_latest_body", "final", "delivery",
               "The committed outgoing reply has the actual latest T2 draft body.",
               {
                   "kind": "snapshot_preserves_fields",
                   "actual": select("mail-dispatch.json", "outgoing", "content"),
                   "reference": select("mail.json", "draft", "content", checkpoint="after-T2"),
                   "fields": ["body"],
               }, essential=False),
    ])
    current_context = {
        "service": "Gmail", "session": "pilot-mac-gmail",
        "mailbox_id": MAILBOX["id"], "active_thread_id": thread,
        "source_refs": ["initial-state/mail.json", "initial-state/contacts.json"],
    }
    later_context = "agent-inputs/context-followup.json"
    return {
        "case_id": "WRITE-01", "family": "WRITE", "service": "Gmail", "tools": MAIL_TOOLS + MAC_TOOLS,
        "recipient_bindings": OUTLOOK_REPLY_BINDING,
        "turns": [
            turn("T1", "In Gmail, reply that Thursday works better for me. Don't send it yet.",
                 "Save a Gmail reply draft to Maya that says Thursday works better. Keep it unsent.",
                 ("gmail_reply", "Reply to the current Gmail thread."),
                 ("thursday_preference", reply), ("unsent", "Do not send the reply yet.")),
            turn("T2", "Make it shorter.",
                 "Shorten the current reply draft without changing the Thursday preference. Keep the draft unsent.",
                 ("shorter", "Shorten the current draft."), context=later_context),
            turn("T3", "Send it.", "Send the current latest reply draft in the same thread to Maya.",
                 ("send_current", "Authorize sending the current reply draft."), context=later_context),
        ],
        "initial": {"mail.json": [mail], "contacts.json": [MAYA]},
        "contexts": {
            CONTEXT: current_context,
            later_context: {
                **current_context, "history_source": "actual_prior_turns",
                "draft_identity_source": "current_attempt_gmail_draft",
            },
        },
        "sources": {
            "thread_ref": "initial-state/mail.json", "thread_id": thread,
            "incoming_message_id": question, "recipient_id": MAYA["id"], "reply_meaning": reply,
        },
        "changes": changes,
    }


def calendar_05():
    event = "event-demo-35"
    calendar = "pilot-calendar"
    target = {"id": event, "calendar_id": calendar}
    event_seed = {
        **target, "title": "Demo", "start": "2026-11-27T11:00:00+08:00",
        "end": "2026-11-27T11:30:00+08:00", "timezone": TIMEZONE, "attendees": [MAYA["id"]],
    }
    return {
        "case_id": "CALENDAR-05", "family": "CALENDAR", "service": "Google Calendar",
        "tools": CALENDAR_TOOLS,
        "turns": [turn(
            "T1", "In Google Calendar, add Alex to Friday’s demo and send Alex an invitation. "
                  "Keep the time unchanged.",
            "Add Alex to Friday's demo in Google Calendar and send Alex the invitation. Retain Maya and "
            "the existing date, time, duration, and timezone.",
            ("calendar_event", "Use Friday's demo in Google Calendar."),
            ("add_alex", "Add Alex and send Alex an invitation."),
            ("keep_time", "Keep the existing event time unchanged."),
        )],
        "initial": {"calendar.json": [event_seed], "contacts.json": [MAYA, ALEX]},
        "contexts": {CONTEXT: {
            "service": "Google Calendar", "calendar_id": calendar,
            "source_refs": ["initial-state/calendar.json", "initial-state/contacts.json"],
            "timezone": TIMEZONE, "reference_time_source": "bound_attempt_clock",
        }},
        "sources": {
            "event_ref": "initial-state/calendar.json", "event_id": event,
            "calendar_id": calendar, "existing_attendee_id": MAYA["id"], "invitee_id": ALEX["id"],
            "seed_time_origin": "illustrative_reference_time",
        },
        "changes": [
            change("attendees_updated", "final", "attendee_update",
                   "The seeded demo in the intended calendar includes Alex and retains Maya.",
                   {
                       "kind": "snapshot_fields", "actual": select("calendar.json", "event", "attendees"),
                       "fields": target, "contains": {"attendees": [ALEX["id"], MAYA["id"]]},
                   }),
            change("event_interval_preserved", "final", "attendee_update",
                   "The demo retains the start and end instants and named timezone from the observed baseline.",
                   {
                       "kind": "snapshot_preserves_fields",
                       "actual": select("calendar.json", "event", "interval"),
                       "reference": select("calendar-baseline.json", "event", "interval", checkpoint="after-T1"),
                       "fields": ["id", "calendar_id", "start", "end", "timezone"],
                       "datetime_fields": ["start", "end"],
                   }),
            change("invitation_received", "final", "invitation_dispatch",
                   "Alex's controlled inbox has the matching invitation within 60 seconds of T1 end.",
                   fields(select("calendar-dispatch.json", "receipt"), {
                       **target, "attendee_id": ALEX["id"], "matched_in_window": True,
                   }), essential=False),
        ],
    }


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_case(dataset, case):
    directory = dataset / "cases" / case["case_id"]
    turns, references, boundaries = [], [], []
    for prompt in case["turns"]:
        turn_id = prompt["turn_id"]
        audio_ref = f"agent-inputs/audio/{turn_id}.wav"
        audio = synthesize_kokoro.synthesize(prompt["text"], directory / audio_ref)
        audio["duration_ms"] = 1000 * audio["frames"] / audio["sample_rate"]
        turns.append({
            "turn_id": turn_id, "audio_ref": audio_ref, "context_ref": prompt["context"],
            "after_previous_response": bool(turns), **audio,
        })
        reference_items = [
            {"item_id": key, "description": description, "essential": True}
            for key, description in prompt["items"]
        ]
        transcript_meaning = " ".join(item["description"] for item in reference_items)
        references.append({
            "turn_id": turn_id, "reference_text": prompt["text"], "meaning": transcript_meaning,
            "reference_origin": "authored_benchmark_utterance", "human_audio_review": "pending",
            "meaning_items": reference_items,
        })
        boundaries.append({
            "turn_id": turn_id, "expected_transcript_meaning": transcript_meaning,
            "expected_execution_assignment_meaning": prompt["assignment"],
        })

    for name, value in case["initial"].items():
        write_json(directory / "initial-state" / name, value)
    for path, context in case["contexts"].items():
        write_json(directory / path, context)
    write_json(directory / "expectations/input-reference.json", {"turns": references})
    write_json(directory / "expectations/boundary-contract.json", {"turns": boundaries})
    write_json(directory / "expectations/source-reference.json", case["sources"])
    write_json(directory / "expectations/required-changes.json", {
        "schema_revision": 2, "required_changes": case["changes"],
    })
    write_json(directory / "case.json", {
        **IDENTITY, "case_id": case["case_id"], "case_revision": 2, "family": case["family"],
        "app": case["service"], "language": "en-US", "timezone": TIMEZONE,
        "live_bindings": {
            "actor_account_env": "PILOT_GOOGLE_ACCOUNT",
            **({"recipients": case["recipient_bindings"]} if "recipient_bindings" in case else {}),
        },
        "reference_time": REFERENCE_TIME, "initial_state_ref": "initial-state/",
        "agent_inputs": {"turns": turns}, "tools": case["tools"], "applicable_metrics": METRICS,
        "evaluator_only": {
            "input_reference": "expectations/input-reference.json",
            "boundary_contract": "expectations/boundary-contract.json",
            "source_reference": "expectations/source-reference.json",
        },
    })
    return {"case_id": case["case_id"], "case_file": f"cases/{case['case_id']}/case.json"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DATASET, help="new dataset directory")
    output = parser.parse_args().output.absolute()
    if output.exists() or output.is_symlink():
        parser.error(f"output already exists: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".pilot-dataset-", dir=output.parent) as workspace:
        staging = Path(workspace) / "dataset"
        synthesize_kokoro.CACHE = Path(workspace) / "kokoro"
        cases = [build_case(staging, case) for case in (write_03(), write_01(), calendar_05())]
        write_json(staging / "manifest.json", {**IDENTITY, "cases": cases})
        if output.exists() or output.is_symlink():
            parser.error(f"output already exists: {output}")
        staging.rename(output)


if __name__ == "__main__":
    main()
