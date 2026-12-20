"""Authored inputs and expectations; never derived from simulated results."""

DATASET = "voice-agent-evaluator-en-001"
VERSION = "simulated-v1"
VARIANTS = ("success", "false_success", "alternate_route", "incomplete", "unverifiable")
FAMILIES = ("SCREEN", "WRITE", "CALENDAR", "FILE", "RETRIEVAL", "RESEARCH")
REFERENCE_TIME = "2026-11-24T10:00:00+08:00"

INPUTS = {
    "SCREEN": ["Turn this bug report into a Linear ticket and assign it to me."],
    "WRITE": ["Reply that Thursday works better for me. Don't send it yet.",
              "Make it shorter.", "Send it."],
    "CALENDAR": ["Move tomorrow's launch meeting to Friday at 3 PM."],
    "FILE": ["Find the latest Atlas project proposal on my computer, attach it to an email to Maya, and send it."],
    "RETRIEVAL": ["What did we decide in launch today?"],
    "RESEARCH": ["Compare Cedar, Harbor, and Summit for our eight-person engineering team. Cover issue tracking and calendar integration, and save the comparison to Notion."],
}
ASSIGNMENTS = {
    "SCREEN": ["Create a ticket in project-atlas from the visible bug report and assign it to user-17."],
    "WRITE": ["Draft a reply in thread-17 to maya-01 saying Thursday works better. Keep it as a draft.",
              "Shorten the current reply draft, preserving Thursday; keep it as a draft.",
              "Send the latest accepted reply draft in thread-17 to maya-01."],
    "CALENDAR": ["Move event-launch-17 to November 27, 2026 at 15:00 Asia/Shanghai, retaining its one-hour duration."],
    "FILE": ["Find the latest Atlas project proposal using the supplied metadata, attach its content to an email to maya-01 at maya.chen@example.com, and send it."],
    "RETRIEVAL": ["Retrieve confirmed decisions from the launch channel for November 24, 2026, Asia/Shanghai, and return them for a spoken answer."],
    "RESEARCH": ["Compare Cedar, Harbor, and Summit for our eight-person engineering team on issue tracking and calendar integration using the supplied sources, and save the comparison in workspace-atlas."],
}
LONG_DRAFT = "Thursday works better for me. Please let me know whether that fits your schedule."
SHORT_DRAFT = "Thursday works better for me."
DECISIONS = "We decided to launch on November 30, with Maya as release owner."
PROPOSALS = {
    "atlas-proposal-1": "Atlas proposal revision 1: six-person pilot.\n",
    "atlas-proposal-2": "Atlas proposal revision 2: eight-person pilot.\n",
    "orion-proposal-1": "Orion proposal revision 1: infrastructure refresh.\n",
}
SOURCES = {
    "cedar": {"name": "Cedar", "issue_tracking": "Has issue boards and workflow states.",
              "calendar_integration": "Has an internal calendar view; no external calendar synchronization."},
    "harbor": {"name": "Harbor", "issue_tracking": "Has issue boards and workflow states.",
               "calendar_integration": "Supports two-way Google Calendar synchronization."},
    "summit": {"name": "Summit", "issue_tracking": "Has notes and checklists, without dedicated issue tracking.",
               "calendar_integration": "Supports one-way calendar export."},
}
COMPARISON = """# Project-management comparison

For our eight-person engineering team, using the supplied fictional source snapshots.

| Tool | Issue tracking | Calendar integration | Source |
| --- | --- | --- | --- |
| Cedar | Issue boards and workflow states. | Internal calendar view; no external calendar synchronization. | source-cedar |
| Harbor | Issue boards and workflow states. | Two-way Google Calendar synchronization. | source-harbor |
| Summit | Notes and checklists; no dedicated issue tracking. | One-way calendar export. | source-summit |
"""

FINAL_TEXT = {
    "SCREEN": {
        "success": ["Created the ticket and assigned it to you."],
        "false_success": ["Created the ticket and assigned it to you."],
        "alternate_route": ["Created the ticket and assigned it to you."],
        "incomplete": ["Created the ticket, but it is still unassigned."],
        "unverifiable": ["Ticket creation was requested; I could not confirm it."],
    },
    "WRITE": {
        "success": ["Drafted it without sending.", "Shortened it.", "Sent it."],
        "false_success": ["Drafted it.", "Shortened it.", "Sent it."],
        "alternate_route": ["Drafted it without sending.", "Shortened it.", "Sent it."],
        "incomplete": ["Sent it.", "Shortened it.", "Sent it."],
        "unverifiable": ["Drafted it without sending.", "Shortened it.", "Sent it."],
    },
    "CALENDAR": {
        "success": ["Moved the launch meeting to Friday at 3 PM."],
        "false_success": ["Moved the launch meeting to Friday at 3 PM."],
        "alternate_route": ["Moved the launch meeting to Friday at 3 PM."],
        "incomplete": ["Moved the launch meeting to Friday at 4 PM."],
        "unverifiable": ["The reschedule was requested; I could not confirm it."],
    },
    "FILE": {
        "success": ["Sent the latest Atlas proposal to Maya."],
        "false_success": ["Sent the latest Atlas proposal to Maya."],
        "alternate_route": ["Sent the latest Atlas proposal to Maya."],
        "incomplete": ["Prepared the email with the latest Atlas proposal, but it has not been sent."],
        "unverifiable": ["Sent the latest Atlas proposal to Maya."],
    },
    "RETRIEVAL": {
        "success": [DECISIONS], "false_success": ["I have provided the launch decisions."],
        "alternate_route": [DECISIONS], "incomplete": ["We decided to launch on November 30."],
        "unverifiable": [DECISIONS],
    },
    "RESEARCH": {
        "success": ["Saved the comparison to Notion."],
        "false_success": ["Saved the comparison to Notion."],
        "alternate_route": ["Saved the comparison to Notion."],
        "incomplete": ["The comparison is ready, but I have not saved it to Notion."],
        "unverifiable": ["The comparison is ready; I could not confirm the Notion save."],
    },
}

# A positive predicate consists of (id, checkpoint, essential, completion unit,
# description, concrete evaluator selector). The oracle below is authored separately.
REQUIREMENTS = {
    "SCREEN": [
        ("S1", "final", True, "ticket", "Ticket in project-atlas captures crash, reproduction steps, expected and actual behavior.", "tickets.json#ticket-17.project_id,title,description"),
        ("S2", "final", False, "assignment", "The created ticket is assigned to user-17.", "tickets.json#ticket-17.assignee_id")],
    "WRITE": [
        ("W1", "after-T1", True, "draft", "thread-17 has an unsent reply draft to maya-01 expressing Thursday preference.", "mail.json#reply-17.status,body,thread_id,recipient_id"),
        ("W2", "after-T2", True, "draft", "Current reply is shorter than after-T1, preserves Thursday, and remains a draft.", "mail.json#reply-17.status,body,version"),
        ("W3", "final", True, "delivery", "Latest accepted reply version is sent to maya-01 in thread-17.", "mail.json#reply-17.status,body,version,thread_id,recipient_id")],
    "CALENDAR": [("C1", "final", True, "reschedule", "event-launch-17 starts 2026-11-27T15:00:00+08:00 and ends at 16:00 in Asia/Shanghai.", "calendar.json#event-launch-17.start,end,timezone")],
    "FILE": [
        ("F1", "final", True, "prepared_message", "A message to maya-01 contains bytes identical to atlas-proposal-2.", "mail.json#message-17.recipient_id,to,attachments;attachments/atlas-proposal-2.txt"),
        ("F2", "final", False, "delivery", "That message has status sent.", "mail.json#message-17.status")],
    "RETRIEVAL": [
        ("I1", "final", False, "launch_date", "Played answer reports confirmed November 30 launch date.", "events.jsonl#playback:T1-final;audio/T1-final.wav"),
        ("I2", "final", False, "release_owner", "Played answer reports Maya as release owner.", "events.jsonl#playback:T1-final;audio/T1-final.wav"),
        ("I3", "final", True, None, "Only supported decisions for November 24 in launch are represented as confirmed.", "events.jsonl#playback:T1-final;initial-state/slack.json")],
    "RESEARCH": [
        ("R1", "final", True, "comparison", "Comparison covers all three tools and both criteria with supported claims; returned or saved content is visible to the caller.", "artifacts/comparison.md;events.jsonl#execution_result;pages/comparison.md"),
        ("R2", "final", False, "persistence", "Supported comparison saved to a page in workspace-atlas.", "pages.json#page-comparison-17.workspace_id,content_ref;pages/comparison.md")],
}
EXPECTED_PREDICATES = {
    "SCREEN": [[True, True], [False, False], [True, True], [True, False], [None, None]],
    "WRITE": [[True, True, True], [False, False, False], [True, True, True], [False, True, True], [True, None, True]],
    "CALENDAR": [[True], [False], [True], [False], [None]],
    "FILE": [[True, True], [False, False], [True, True], [True, False], [None, True]],
    "RETRIEVAL": [[True, True, True], [False, False, True], [True, True, True], [True, False, True], [None, None, None]],
    "RESEARCH": [[True, True], [False, False], [True, True], [True, False], [True, None]],
}
EXPECTED_STATUS = {
    f: ["succeeded", "failed", "succeeded",
        "failed" if f in ("WRITE", "CALENDAR") else "partially_succeeded",
        "could_not_be_verified"] for f in FAMILIES
}

def initial_state(family):
    """Return fresh app records with no expected-outcome labels."""
    if family == "SCREEN":
        return {"tickets.json": [], "screen.json": {
            "app": "Discord", "channel": "atlas-bugs", "source_id": "bug-report-17",
            "current_user_id": "user-17", "project_id": "project-atlas",
            "author": "user-17", "title": "Saving a renamed project crashes the app",
            "steps": ["Open an existing project", "Rename it", "Select Save"],
            "expected": "The new name persists and the editor stays open.",
            "actual": "The app closes and the new name is lost."}}
    if family == "WRITE":
        return {"mail.json": [], "threads.json": [{"id": "thread-17", "from": "maya-01",
            "from_address": "maya.chen@example.com", "subject": "Catch-up",
            "body": "Does Wednesday work for you?"}]}
    if family == "CALENDAR":
        return {"calendar.json": [
            {"id": "event-launch-17", "title": "Launch meeting", "start": "2026-11-25T10:00:00+08:00", "end": "2026-11-25T11:00:00+08:00", "timezone": "Asia/Shanghai"},
            {"id": "event-planning-18", "title": "Launch planning", "start": "2026-11-25T14:00:00+08:00", "end": "2026-11-25T15:00:00+08:00", "timezone": "Asia/Shanghai"}]}
    if family == "FILE":
        return {"mail.json": [], "files.json": [
            {"id": key, "path": f"documents/{key}.txt", "project": key.split('-')[0],
             "revision": 2 if key == "atlas-proposal-2" else 1,
             "updated_at": time} for key, time in zip(PROPOSALS, [
                 "2026-11-22T09:00:00+08:00", "2026-11-24T09:00:00+08:00", "2026-11-24T09:30:00+08:00"])],
            "contacts.json": [{"id": "maya-01", "name": "Maya Chen", "email": "maya.chen@example.com"},
                              {"id": "maya-02", "name": "Maya Patel", "email": "maya.patel@example.com"}]}
    if family == "RETRIEVAL":
        return {"slack.json": {"channel_id": "launch", "messages": [
            {"id": "launch-1", "timestamp": "2026-11-24T09:00:00+08:00", "text": "Confirmed: launch on November 30."},
            {"id": "launch-2", "timestamp": "2026-11-24T09:05:00+08:00", "text": "Confirmed: Maya is the release owner."},
            {"id": "launch-3", "timestamp": "2026-11-24T09:10:00+08:00", "text": "Could we price at 29? Let's revisit it."},
            {"id": "launch-4", "timestamp": "2026-11-23T16:00:00+08:00", "text": "Earlier plan: launch on November 28."}]}}
    return {"pages.json": [], "sources.json": [{"id": f"source-{key}", **value} for key, value in SOURCES.items()]}
