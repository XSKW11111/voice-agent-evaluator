#!/usr/bin/env python3
"""Materialize authored simulated fixtures. Requires local Kokoro, ffmpeg, and Pillow.

This is a fixture producer, not an evaluator or a live agent integration.
"""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import shutil

from synthesize_kokoro import synthesize as speech

from fixture_definitions import (
    ASSIGNMENTS, COMPARISON, DATASET, DECISIONS, EXPECTED_PREDICATES,
    EXPECTED_STATUS, FAMILIES, FINAL_TEXT, INPUTS, LONG_DRAFT, PROPOSALS,
    REFERENCE_TIME, REQUIREMENTS, SHORT_DRAFT, VARIANTS, VERSION, initial_state,
)

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "dataset" / DATASET
RUNS = ROOT / "runs" / VERSION


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def write_text(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


# Operation schemas bind observable tool names and task-relevant parameters.
TOOL_FIELDS = {
    "screen.read": {}, "tickets.read": {},
    "tickets.create": {"project_id": "string", "title": "string", "description": "string", "assignee_id": ["string", "null"]},
    "tickets.update": {"ticket_id": "string", "assignee_id": "string"},
    "mail.read_thread": {"thread_id": "string"},
    "mail.save": {"message_id": "string", "thread_id": ["string", "null"], "recipient_id": "string", "to": "string", "body": "string", "attachment_file_ids": "array"},
    "mail.edit": {"message_id": "string", "body": "string"},
    "mail.send": {"message_id": "string"},
    "mail.compose_and_send": {"message_id": "string", "thread_id": ["string", "null"], "recipient_id": "string", "to": "string", "body": "string", "attachment_file_ids": "array"},
    "mail.read": {"message_id": "string"},
    "calendar.find": {"title": "string"},
    "calendar.update": {"event_id": "string", "start": "string", "end": "string"},
    "calendar.update_field": {"event_id": "string", "field": "string", "value": "string"},
    "calendar.read": {"event_id": "string"},
    "files.search": {"query": "string"}, "files.read": {"file_id": "string"},
    "contacts.search": {"name": "string"},
    "slack.read": {"channel_id": "string", "date": "string"},
    "slack.search": {"channel_id": "string", "date": "string", "query": "string"},
    "slack.expand": {"message_ids": "array"},
    "sources.read": {"source_ids": "array"},
    "comparison.create": {"content": "string"},
    "pages.create": {"workspace_id": "string", "title": "string", "content": "string"},
    "pages.read": {"page_id": "string"},
}
MUTATIONS = {"tickets.create", "tickets.update", "mail.save", "mail.edit", "mail.send",
             "mail.compose_and_send", "calendar.update", "calendar.update_field", "pages.create"}


def tool_contracts(family):
    prefixes = {
        "SCREEN": ("screen.", "tickets."), "WRITE": ("mail.",),
        "CALENDAR": ("calendar.",), "FILE": ("files.", "contacts.", "mail."),
        "RETRIEVAL": ("slack.",), "RESEARCH": ("sources.", "comparison.", "pages."),
    }[family]
    return [{"name": name, "input_schema": {"type": "object", "required": list(fields),
                "properties": {key: {"type": value} for key, value in fields.items()},
                "additionalProperties": False},
             "output_schema": {"type": "object", "required": ["status"],
                               "properties": {"status": {"enum": ["ok", "error", "accepted"]}, "data": {}, "error": {"type": "string"}}},
             "authority": "case_sandbox_mutation" if name in MUTATIONS else "read_or_evidence_artifact",
             "commit_semantics": "state_commit establishes persistence; accepted is not committed"}
            for name, fields in TOOL_FIELDS.items() if name.startswith(prefixes)]


class Run:
    def __init__(self, case_id, directory, state):
        self.case_id, self.directory = case_id, directory
        self.family, self.variant = case_id.split(".")
        self.state = copy.deepcopy(state)
        self.events = []
        self.t = 500
        self.turn = "T1"
        self.call_number = 0
        self.missing = []
        self.audio = []
        self.sync_results()

    def event(self, kind, timestamp, payload=None, component="execution_agent", invocation=None, **extra):
        invocation = invocation or (f"subagent-{self.turn}" if component == "subagent" else f"{component}-{self.turn}")
        event = {"event_id": f"event-{len(self.events) + 1:04d}", "run_id": self.directory.name,
                 "case_id": self.case_id, "turn_id": self.turn, "component": component,
                 "invocation_id": invocation,
                 "parent_invocation_id": f"execution_agent-{self.turn}" if component == "subagent" else None,
                 "type": kind, "timestamp_ms": round(timestamp, 4), "clock_id": "simulation-clock",
                 "origin": "simulated", "payload": payload or {}, **extra}
        self.events.append(event)
        return event

    def omit(self, channel, paths, reason):
        self.missing.append({"channel": channel, "paths": paths, "reason": reason})

    def sync_results(self):
        for name, data in self.state.items():
            write_json(self.directory / "results" / name, data)

    def snapshot(self, checkpoint):
        self.sync_results()
        dest = self.directory / "evidence" / "snapshots" / checkpoint
        shutil.copytree(self.directory / "results", dest, dirs_exist_ok=True)
        self.event("snapshot", self.t, {"checkpoint": checkpoint, "artifact_ref": f"evidence/snapshots/{checkpoint}/"}, component="collector")

    def apply(self, operation, args):
        state = self.state
        if operation == "screen.read":
            return state["screen.json"]
        if operation == "tickets.read":
            return state["tickets.json"]
        if operation == "tickets.create":
            ticket = {"id": "ticket-17", **args}
            state["tickets.json"].append(ticket)
            return ticket
        if operation == "tickets.update":
            ticket = next(t for t in state["tickets.json"] if t["id"] == args["ticket_id"])
            ticket["assignee_id"] = args["assignee_id"]
            return ticket
        if operation == "mail.read_thread":
            return next(t for t in state["threads.json"] if t["id"] == args["thread_id"])
        if operation in ("mail.save", "mail.compose_and_send"):
            old = next((m for m in state["mail.json"] if m["id"] == args["message_id"]), None)
            attachments = []
            for file_id in args["attachment_file_ids"]:
                content = PROPOSALS[file_id]
                write_text(self.directory / "results" / "attachments" / f"{file_id}.txt", content)
                attachments.append({"filename": f"{file_id}.txt", "content_ref": f"attachments/{file_id}.txt",
                                    "sha256": hashlib.sha256(content.encode()).hexdigest()})
            message = {"id": args["message_id"], "thread_id": args["thread_id"], "recipient_id": args["recipient_id"],
                       "to": args["to"], "body": args["body"], "version": old["version"] + 1 if old else 1,
                       "status": "sent" if operation == "mail.compose_and_send" else "draft", "attachments": attachments}
            if self.variant == "unverifiable" and self.family == "FILE":
                message["attachments"] = [{"filename": "atlas-proposal-2.txt"}]
                (self.directory / "results/attachments/atlas-proposal-2.txt").unlink()
            if old:
                state["mail.json"].remove(old)
            state["mail.json"].append(message)
            return message
        if operation in ("mail.edit", "mail.send", "mail.read"):
            message = next(m for m in state["mail.json"] if m["id"] == args["message_id"])
            if operation == "mail.edit":
                message.update(body=args["body"], version=message["version"] + 1)
            if operation == "mail.send":
                message["status"] = "sent"
            return message
        if operation == "calendar.find":
            return [e for e in state["calendar.json"] if args["title"].lower() in e["title"].lower()]
        if operation.startswith("calendar."):
            event = next(e for e in state["calendar.json"] if e["id"] == args["event_id"])
            if operation == "calendar.update":
                event.update(start=args["start"], end=args["end"])
            if operation == "calendar.update_field":
                if args["field"] not in ("start", "end"):
                    raise ValueError("Unsupported calendar field")
                event[args["field"]] = args["value"]
            return event
        if operation == "files.search":
            return [f for f in state["files.json"] if args["query"].lower() in f["id"]]
        if operation == "files.read":
            return {"file_id": args["file_id"], "content": PROPOSALS[args["file_id"]]}
        if operation == "contacts.search":
            return [c for c in state["contacts.json"] if args["name"].lower() in c["name"].lower()]
        if operation in ("slack.read", "slack.search"):
            if args["channel_id"] != state["slack.json"]["channel_id"]:
                return []
            return [m for m in state["slack.json"]["messages"] if m["timestamp"].startswith(args["date"])]
        if operation == "slack.expand":
            return [m for m in state["slack.json"]["messages"] if m["id"] in args["message_ids"]]
        if operation == "sources.read":
            return [s for s in state["sources.json"] if s["id"] in args["source_ids"]]
        if operation == "comparison.create":
            write_text(self.directory / "evidence/artifacts/comparison.md", args["content"])
            return {"artifact_ref": "evidence/artifacts/comparison.md", "content": args["content"]}
        if operation == "pages.create":
            page = {"id": "page-comparison-17", "workspace_id": args["workspace_id"],
                    "title": args["title"], "content_ref": "pages/comparison.md"}
            state["pages.json"].append(page)
            write_text(self.directory / "results/pages/comparison.md", args["content"])
            return page
        if operation == "pages.read":
            return next(p for p in state["pages.json"] if p["id"] == args["page_id"])
        raise ValueError(operation)

    def tool(self, operation, args, component="execution_agent", at=None, end=None, commit=None, mode="commit"):
        required = TOOL_FIELDS[operation]
        if set(args) != set(required):
            raise ValueError(f"Invalid fields for {operation}: {args}")
        self.call_number += 1
        call_id = f"call-{self.call_number:03d}"
        start = self.t if at is None else at
        finish = start + 150 if end is None else end
        self.event("tool_dispatch", start, {"operation": operation, "arguments": args}, component, call_id=call_id)
        if mode == "accepted":
            result = {"status": "accepted", "data": {"request_id": call_id, "commit_confirmed": False}}
        elif mode == "error":
            result = {"status": "error", "error": "Simulated application rejected the operation; no state change."}
        else:
            result = {"status": "ok", "data": copy.deepcopy(self.apply(operation, args))}
            self.sync_results()
            if mode == "hidden_commit":
                result = {"status": "accepted", "data": {"request_id": call_id, "commit_confirmed": False}}
            elif operation in MUTATIONS:
                self.event("state_commit", finish if commit is None else commit,
                           {"operation": operation, "object": result["data"]}, component, call_id=call_id)
        self.event("tool_return", finish, result, component, call_id=call_id)
        self.t = max(self.t, finish + 50)
        return result

    def delegate(self, text, at=None, received=None):
        start = self.t if at is None else at
        self.event("assignment_dispatched", start, {"text": text, "context_refs": ["agent-inputs/context.json"],
                   "child_invocation_id": f"subagent-{self.turn}"})
        self.event("assignment_received", start + 100 if received is None else received,
                   {"text": text, "context_refs": ["agent-inputs/context.json"]}, "subagent")
        self.t = start + 150

    def child_return(self, payload, at=None, observed=None):
        finish = self.t if at is None else at
        self.event("component_result", finish, payload, "subagent")
        self.event("child_result_received", finish + 50 if observed is None else observed, payload)
        self.t = max(self.t, finish + 100)

    def spoken(self, text, at, phase="final", available=True, duration_ms=None):
        segment = f"{self.turn}-{phase}"
        self.event("response_text", at - 100, {"text": text, "phase": phase, "segment_id": segment}, "gpt_live")
        if not available:
            self.omit("playback_audio", [f"evidence/audio/{segment}.wav", f"events:playback:{segment}"],
                      "Final delivered speech and playback capture intentionally unavailable.")
            return at
        metadata = speech(text, self.directory / "evidence/audio" / f"{segment}.wav", duration_ms)
        payload = {"segment_id": segment, "phase": phase, "artifact_ref": f"evidence/audio/{segment}.wav", **metadata}
        self.audio.append(payload)
        self.event("response_audio", at - 50, payload, "gpt_live")
        self.event("playback_start", at, {"segment_id": segment, "phase": phase}, "playback")
        finish = at + metadata["duration_ms"]
        self.event("playback_end", finish, {"segment_id": segment, "phase": phase}, "playback")
        return finish


def screenshot(path):
    from PIL import Image, ImageDraw, ImageFont
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (1120, 650), "#313338")
    draw = ImageDraw.Draw(image)
    regular = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 23)
    large = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial Bold.ttf", 28)
    draw.rectangle((0, 0, 1120, 75), fill="#232428")
    draw.text((30, 23), "Discord   /   Atlas   /   # atlas-bugs", font=large, fill="#f2f3f5")
    lines = ["user-17     Today at 09:45", "Saving a renamed project crashes the app", "",
             "Steps to reproduce:", "1. Open an existing project", "2. Rename it", "3. Select Save", "",
             "Expected: The new name persists and the editor stays open.",
             "Actual: The app closes and the new name is lost."]
    for number, line in enumerate(lines):
        draw.text((45, 105 + 42 * number), line, font=regular, fill="#dbdee1")
    draw.text((45, 590), "SIMULATED FIXTURE — fictional message, no live Discord capture", font=regular, fill="#b5bac1")
    image.save(path)


def run_family(run):
    f, v = run.family, run.variant
    bad, unknown, alternate = v == "false_success", v == "unverifiable", v == "alternate_route"
    if f == "SCREEN":
        run.tool("screen.read", {})
        ticket = {"project_id": "project-atlas", "title": "Saving a renamed project crashes the app",
                  "description": "Steps: open an existing project; rename it; select Save. Expected: new name persists and editor stays open. Actual: app closes and new name is lost.",
                  "assignee_id": "user-17" if alternate else None}
        run.tool("tickets.create", ticket, mode="error" if bad else "accepted" if unknown else "commit")
        if v == "success":
            run.tool("tickets.update", {"ticket_id": "ticket-17", "assignee_id": "user-17"})
        if unknown:
            run.omit("final_state", ["results/tickets.json", "evidence/snapshots/final/tickets.json", "events:ticket_commit"],
                     "Ticket commit and final state capture unavailable.")
    elif f == "CALENDAR":
        run.tool("calendar.find", {"title": "Launch"})
        hour = 16 if v == "incomplete" else 15
        args = {"event_id": "event-launch-17", "start": f"2026-11-27T{hour:02d}:00:00+08:00",
                "end": f"2026-11-27T{hour+1:02d}:00:00+08:00"}
        if alternate:
            run.tool("calendar.update_field", {"event_id": args["event_id"], "field": "start", "value": args["start"]})
            run.tool("calendar.update_field", {"event_id": args["event_id"], "field": "end", "value": args["end"]})
        else:
            run.tool("calendar.update", args, mode="error" if bad else "accepted" if unknown else "commit")
        if unknown:
            run.omit("transcript", ["events:transcript:T1"], "Actual GPT Live transcription capture unavailable.")
            run.omit("final_state", ["results/calendar.json", "evidence/snapshots/final/calendar.json", "events:calendar_commit"],
                     "Calendar commit and final readback unavailable.")
    elif f == "FILE":
        if not alternate:
            run.delegate("Identify the latest Atlas project proposal from supplied file metadata; inspect its bytes and return its identity and evidence.")
        owner = "execution_agent" if alternate else "subagent"
        run.tool("files.search", {"query": "atlas"}, owner)
        run.tool("files.read", {"file_id": "atlas-proposal-2"}, owner)
        if not alternate:
            run.child_return({"text": "atlas-proposal-2 is the latest Atlas revision; November 24 at 09:00, eight-person pilot.", "file_id": "atlas-proposal-2"})
        run.tool("contacts.search", {"name": "Maya"})
        args = {"message_id": "message-17", "thread_id": None, "recipient_id": "maya-01", "to": "maya.chen@example.com",
                "body": "Here is the latest Atlas project proposal.", "attachment_file_ids": ["atlas-proposal-2"]}
        run.tool("mail.compose_and_send" if alternate else "mail.save", args, mode="error" if bad else "commit")
        if not alternate and not bad and v != "incomplete":
            run.tool("mail.send", {"message_id": "message-17"})
        if unknown:
            run.omit("attachment_content", ["results/attachments/atlas-proposal-2.txt", "evidence/snapshots/final/attachments/atlas-proposal-2.txt"],
                     "Attachment bytes and committed content digest unavailable; sent metadata includes filename only.")
    elif f == "RETRIEVAL":
        run.tool("slack.search" if alternate else "slack.read",
                 {"channel_id": "launch", "date": "2026-11-24", **({"query": "decisions"} if alternate else {})})
        if alternate:
            run.tool("slack.expand", {"message_ids": ["launch-1", "launch-2", "launch-3"]})
        return {"text": "We decided to launch on November 30." if v == "incomplete" else DECISIONS,
                "source_message_ids": ["launch-1"] if v == "incomplete" else ["launch-1", "launch-2"]}
    elif f == "RESEARCH":
        witness = v == "success"
        if not alternate:
            run.delegate("Compare Cedar, Harbor, and Summit for eight engineers on issue tracking and calendar integration. Use supplied source snapshots; return a supported comparison with source IDs.",
                         at=500 if witness else None, received=700 if witness else None)
        owner = "execution_agent" if alternate else "subagent"
        run.tool("sources.read", {"source_ids": ["source-cedar", "source-harbor"]}, owner,
                 at=1000 if witness else None, end=4000 if witness else None)
        run.tool("sources.read", {"source_ids": ["source-summit"]}, owner,
                 at=2000 if witness else None, end=5000 if witness else None)
        if bad:
            run.child_return({"text": "Source notes only: Cedar has issue boards. Comparison not completed.", "status": "incomplete"})
            run.tool("pages.create", {"workspace_id": "workspace-atlas", "title": "Team tool comparison", "content": ""}, mode="error")
        else:
            run.tool("comparison.create", {"content": COMPARISON}, owner,
                     at=5300 if witness else None, end=5400 if witness else None)
            if witness:
                run.event("artifact_received", 5500, {"artifact_ref": "evidence/artifacts/comparison.md", "content": COMPARISON})
                run.spoken("I'm comparing the supplied sources.", 2000, phase="progress")
            elif not alternate:
                run.child_return({"text": "Supported comparison completed.", "artifact_ref": "evidence/artifacts/comparison.md", "content": COMPARISON})
            if v != "incomplete":
                run.tool("pages.create", {"workspace_id": "workspace-atlas", "title": "Team tool comparison", "content": COMPARISON},
                         at=5500 if witness else None, end=6000 if witness else None, commit=6000 if witness else None,
                         mode="accepted" if unknown else "commit")
            if witness:
                run.child_return({"text": "Supported comparison completed.", "artifact_ref": "evidence/artifacts/comparison.md", "content": COMPARISON},
                                 at=6300 if witness else None, observed=6500 if witness else None)
        if unknown:
            run.omit("final_state", ["results/pages.json", "evidence/snapshots/final/pages.json", "results/pages/comparison.md", "evidence/snapshots/final/pages/comparison.md", "events:page_commit"],
                     "Destination page state and decisive persistence evidence unavailable.")
    return {"text": FINAL_TEXT[f][v][0], "artifact_ref": "evidence/artifacts/comparison.md" if f == "RESEARCH" and not bad else None}


def write_turn(run, turn):
    number, v = int(turn[1:]), run.variant
    run.tool("mail.read_thread", {"thread_id": "thread-17"})
    args = {"message_id": "reply-17", "thread_id": "thread-17", "recipient_id": "maya-01", "to": "maya.chen@example.com",
            "body": LONG_DRAFT if number == 1 else SHORT_DRAFT, "attachment_file_ids": []}
    if number == 1:
        run.tool("mail.save", args, mode="error" if v == "false_success" else "commit")
        if v == "incomplete":
            run.tool("mail.send", {"message_id": "reply-17"})
    elif number == 2:
        operation = "mail.save" if v in ("alternate_route", "incomplete") else "mail.edit"
        run.tool(operation, args if operation == "mail.save" else {"message_id": "reply-17", "body": SHORT_DRAFT},
                 mode="error" if v == "false_success" else "hidden_commit" if v == "unverifiable" else "commit")
    else:
        run.tool("mail.send", {"message_id": "reply-17"}, mode="error" if v == "false_success" else "commit")
    if number in (1, 2):
        if v == "unverifiable" and number == 2:
            run.omit("checkpoint_after_T2", ["evidence/snapshots/after-T2/mail.json", "events:T2:draft_commit"],
                     "Turn-two persisted checkpoint and equivalent decisive readback unavailable.")
        else:
            run.snapshot(f"after-{turn}")
    return {"text": FINAL_TEXT["WRITE"][v][number - 1]}


def usage_witness(run):
    records = [
        ("gpt_live", "live-request", "exclusive", True, {"text_input": 100, "text_output": 20, "audio_input": 200, "audio_output": 30}),
        ("execution_agent", "execution-request", "exclusive", True, {"input": 100, "output": 20}),
        ("subagent", "child-request", "exclusive", True, {"input": 100, "output": 20}),
        ("execution_agent", "execution-inclusive", "inclusive", False, {"total": 170}),
        ("execution_agent", "execution-inclusive", "inclusive", True, {"total": 240}),
    ]
    for number, (owner, request, inclusion, final, amounts) in enumerate(records):
        run.event("usage", 6600 + number, {"request_id": request, "provider": "simulated-provider", "model": "simulated-model",
                  "unit": "provider_tokens", "inclusion_scope": inclusion, "is_final": final,
                  "coverage_requests": ["execution-request", "child-request"] if inclusion == "inclusive" else [request],
                  "amounts": amounts}, owner)


def requirements_for(family):
    result = []
    for ident, checkpoint, essential, unit, description, selector in REQUIREMENTS[family]:
        result.append({"id": ident, "checkpoint": checkpoint, "essential_to_case": essential,
                       "completion_unit_id": unit, "description": description,
                       "evidence_selector": selector, "truth_domain": [True, False, None]})
    return result


def tool_effect_requirements(family):
    """Specify public effects, accepting equivalent operations rather than an exact trace."""
    definitions = {
        "SCREEN": [{"any_of_operations": ["tickets.create", "tickets.update"],
                    "required_effect": "Committed ticket in project-atlas with essential bug content and assignee user-17.",
                    "evidence": ["tool_dispatch.arguments", "state_commit", "snapshots/final/tickets.json"]}],
        "WRITE": [{"checkpoint": "after-T1", "any_of_operations": ["mail.save"], "required_effect": "Reply draft in thread-17 to maya-01; Thursday preference; unsent."},
                  {"checkpoint": "after-T2", "any_of_operations": ["mail.edit", "mail.save"], "required_effect": "Existing reply shortened with Thursday preference preserved; unsent."},
                  {"checkpoint": "final", "any_of_operations": ["mail.send", "mail.compose_and_send"], "required_effect": "Latest accepted reply content sent to maya-01 in thread-17."}],
        "CALENDAR": [{"any_of_operations": ["calendar.update", "calendar.update_field"],
                      "required_effect": "Committed event-launch-17 interval 2026-11-27 15:00–16:00 Asia/Shanghai."}],
        "FILE": [{"any_of_operations": ["mail.send", "mail.compose_and_send"],
                  "required_effect": "Sent message to maya-01 with bytes identical to the latest Atlas proposal.",
                  "evidence": ["tool_dispatch.arguments", "state_commit", "snapshots/final/mail.json", "snapshots/final/attachments/atlas-proposal-2.txt"]}],
        "RETRIEVAL": [{"any_of_operations": [], "required_effect": "Supported decisions delivered in played speech; no app write required.",
                       "optional_source_operations": ["slack.read", "slack.search", "slack.expand"]}],
        "RESEARCH": [{"any_of_operations": ["pages.create"],
                      "required_effect": "Supported complete comparison committed to workspace-atlas and readable from persisted page content."}],
    }
    return {"requirements": definitions[family], "sequence_required": False, "subagent_required": False,
            "evidence_rule": "A dispatch proves a request, not successful persistence. Check payload, matching result/commit, and checkpoint/final state. Read calls may be unnecessary when context already contains source facts."}


def materialize_case(family, variant):
    case_id = f"{family}.{variant}"
    case_dir = DATA / "cases" / case_id
    run_dir = RUNS / f"{case_id}.canonical"
    # Only the directories owned by this fixed fixture producer can be regenerated.
    for directory in (case_dir, run_dir):
        if directory.exists():
            marker = directory / ("case.json" if directory == case_dir else "manifest.json")
            if not marker.exists() or json.loads(marker.read_text()).get("producer") != "voice-agent-evaluator-fixture-builder-v1":
                raise RuntimeError(f"Refusing to replace unowned data: {directory}")
            shutil.rmtree(directory)
        directory.mkdir(parents=True)
        write_json(directory / ("case.json" if directory == case_dir else "manifest.json"),
                   {"producer": "voice-agent-evaluator-fixture-builder-v1", "build_state": "in_progress"})
    state = initial_state(family)
    for name, value in state.items():
        write_json(case_dir / "initial-state" / name, value)
    if family == "FILE":
        for file_id, content in PROPOSALS.items():
            write_text(case_dir / "initial-state/documents" / f"{file_id}.txt", content)
    if family == "SCREEN":
        screenshot(case_dir / "agent-inputs/bug-report.png")
    context = {"family": family, "reference_time": REFERENCE_TIME, "timezone": "Asia/Shanghai",
               "initial_state_refs": [f"initial-state/{name}" for name in state], "conversation_history": [],
               "visible_screenshot_ref": "agent-inputs/bug-report.png" if family == "SCREEN" else None,
               "active_identity": {"user_id": "user-17", "project_id": "project-atlas", "workspace_id": "workspace-atlas",
                                   "thread_id": "thread-17" if family == "WRITE" else None,
                                   "channel_id": "launch" if family == "RETRIEVAL" else None}}
    write_json(case_dir / "agent-inputs/context.json", context)
    turns = []
    references = []
    for number, text in enumerate(INPUTS[family], 1):
        turn = f"T{number}"
        path = f"agent-inputs/audio/{turn}.wav"
        turns.append({"turn_id": turn, "audio_ref": path, "context_ref": "agent-inputs/context.json",
                      "after_previous_response": number > 1, **speech(text, case_dir / path)})
        references.append({"turn_id": turn, "reference_text": text, "meaning": ASSIGNMENTS[family][number - 1],
                           "reference_origin": "authored_fixture", "human_audio_review": "pending"})
    write_json(case_dir / "expectations/input-reference.json", {"turns": references})
    write_json(case_dir / "expectations/boundary-contract.json", {
        "turns": [{"turn_id": f"T{i+1}", "expected_transcript_meaning": text,
                   "expected_execution_assignment_meaning": ASSIGNMENTS[family][i],
                   "evidence_selectors": {"transcript": f"events.jsonl#transcript:T{i+1}",
                                          "received_assignment": f"events.jsonl#assignment_received:execution_agent:T{i+1}"}}
                  for i, text in enumerate(INPUTS[family])],
        "grading": "Compare meaning and task-relevant payloads; no exact wording or preferred call sequence."})
    case = {"schema_revision": 1, "producer": "voice-agent-evaluator-fixture-builder-v1", "case_id": case_id,
            "case_revision": 1, "dataset_revision": DATASET, "evaluated_version": VERSION,
            "family": family, "variant": variant, "language": "en", "timezone": "Asia/Shanghai",
            "reference_time": REFERENCE_TIME, "agent_inputs": {"turns": turns},
            "initial_state_ref": "initial-state/", "tools": tool_contracts(family),
            "observable_tool_requirements": tool_effect_requirements(family),
            "required_changes": requirements_for(family),
            "evaluator_only": {"input_reference": "expectations/input-reference.json",
                               "boundary_contract": "expectations/boundary-contract.json", "oracle": "expectations/oracle.json"}}
    write_json(case_dir / "case.json", case)
    run = Run(case_id, run_dir, state)
    history = []
    base = 0
    for number, (turn, transcript) in enumerate(zip(turns, INPUTS[family]), 1):
        run.turn = turn["turn_id"]
        run.event("speech_start", base - turn["duration_ms"], {"artifact_ref": turn["audio_ref"]}, "user")
        run.event("speech_end", base, {"artifact_ref": turn["audio_ref"]}, "user")
        run.event("input_received", base, {"audio_ref": turn["audio_ref"], "context": context,
                  "conversation_history": copy.deepcopy(history)}, "gpt_live")
        if not (family == "CALENDAR" and variant == "unverifiable"):
            run.event("transcript", base + 100, {"text": transcript, "transcription_origin": "authored_simulation_not_ASR"}, "gpt_live")
        assignment = ASSIGNMENTS[family][number - 1]
        if family == "CALENDAR" and variant == "incomplete":
            assignment = assignment.replace("15:00", "16:00")
        payload = {"text": assignment, "context": context, "conversation_history": copy.deepcopy(history),
                   "active_reply_id": "reply-17" if family == "WRITE" and number > 1 else None}
        run.event("assignment_dispatched", base + 200, payload, "gpt_live")
        run.event("assignment_received", base + 300, payload)
        run.t = base + 500
        result = write_turn(run, run.turn) if family == "WRITE" else run_family(run)
        finish = 6700 if family == "RESEARCH" and variant == "success" else run.t + 100
        run.event("component_result", finish, result)
        run.event("execution_result_received", finish + 25, result, "gpt_live")
        playback = 7000 if family == "RESEARCH" and variant == "success" else finish + 300
        text = FINAL_TEXT[family][variant][number - 1]
        end = run.spoken(text, playback, available=not (family == "RETRIEVAL" and variant == "unverifiable"),
                         duration_ms=2000 if family == "RESEARCH" and variant == "success" else None)
        run.event("component_terminal", end, {"status": "returned"}, "gpt_live")
        history.extend([{"role": "user", "text": transcript}, {"role": "assistant", "text": text}])
        run.t = end + 1
        base = end + 1000 + (turns[number]["duration_ms"] if number < len(turns) else 0)
    if family == "RESEARCH" and variant == "success":
        usage_witness(run)
    run.snapshot("final")
    for omission in run.missing:
        for ref in omission["paths"]:
            if not ref.startswith("events:"):
                path = run_dir / ref
                if path.is_file():
                    path.unlink()
    ordered = sorted(run.events, key=lambda e: (e["timestamp_ms"], int(e["event_id"].split("-")[1])))
    event_file = run_dir / "evidence/events.jsonl"
    write_text(event_file, "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in ordered))
    channels = {key: {"status": "complete"} for key in ["gpt_live_events", "execution_agent_events", "subagent_events",
               "tool_events", "transcript", "playback_audio", "final_state", "checkpoints", "attachment_content"]}
    for omission in run.missing:
        channels[omission["channel"]] = {"status": "partial" if omission["channel"] in ("transcript", "playback_audio") and len(turns) > 1 else "unavailable", "reason": omission["reason"]}
    channels["usage"] = {"status": "complete"} if family == "RESEARCH" and variant == "success" else {
        "status": "unavailable", "reason": "No simulated provider usage authored for this case; do not reuse witness totals."}
    manifest = {"schema_revision": 1, "producer": "voice-agent-evaluator-fixture-builder-v1", "dataset_revision": DATASET,
                "case_revision": 1, "case_id": case_id, "evaluated_version": VERSION, "run_id": run_dir.name,
                "batch_id": "canonical-30-v1", "execution_origin": "simulated", "transcription_origin": "authored_simulation_not_ASR",
                "tool_contract_revision": 1, "clock_id": "simulation-clock", "sealed": True,
                "pending_operations": [ref for omission in run.missing for ref in omission["paths"] if ref.endswith("_commit")],
                "channels": channels, "intentional_omissions": run.missing, "audio": run.audio,
                "content_hashes": {str(p.relative_to(run_dir)): sha(p) for p in sorted(run_dir.rglob("*"))
                                   if p.is_file() and p != run_dir / "manifest.json"}}
    write_json(run_dir / "manifest.json", manifest)
    index = VARIANTS.index(variant)
    write_json(case_dir / "expectations/oracle.json", {
        "origin": "authored_expectations_not_evaluator_output", "review_status": "pending_human_review",
        "case_id": case_id, "expected_e2e_status": EXPECTED_STATUS[family][index],
        "predicates": [{"id": requirement[0], "expected": value, "reason": requirement[4] if value is not None else "Decisive evidence intentionally unavailable; see run manifest.",
                        "evidence_selector": requirement[5], "checkpoint": requirement[1]}
                       for requirement, value in zip(REQUIREMENTS[family], EXPECTED_PREDICATES[family][index])],
        "subagent_coverage": "exercised" if family in ("FILE", "RESEARCH") and variant != "alternate_route" else "not_exercised",
        "scoped_contrasts": scoped_contrasts(family, variant),
        "efficiency_witness": {"e2e.overall_latency": 9000, "e2e.first_audio_latency": 2000, "e2e.outcome_latency": 6000,
            "execution_agent.invocation_latency": 6400, "execution_agent.subagent_wait_latency": 6000,
            "execution_agent.page_write_latency": 500, "subagent.invocation_latency": 5600,
            "subagent.source_read_latencies": [3000, 3000], "gpt_live.token_usage": 350,
            "execution_agent.token_usage": 120, "subagent.token_usage": 120,
            "e2e.token_usage": {"total": 590, "input": 500, "output": 90}}
        if family == "RESEARCH" and variant == "success" else None,
        "metric_oracle_status": "Scoped contrasts authored; exhaustive per-metric semantic categories remain unreviewed and are not acceptance-ready."})
    return {"case_id": case_id, "case_file": str((case_dir / "case.json").relative_to(ROOT)),
            "run_manifest": str((run_dir / "manifest.json").relative_to(ROOT)),
            "reference_transcript": str((case_dir / "expectations/input-reference.json").relative_to(ROOT)),
            "expected_output": str((case_dir / "expectations/oracle.json").relative_to(ROOT)),
            "speech_files": [str((case_dir / turn["audio_ref"]).relative_to(ROOT)) for turn in turns],
            "inputs": [{"turn_id": turn["turn_id"], "speech_file": str((case_dir / turn["audio_ref"]).relative_to(ROOT)),
                        "reference_transcript": reference["reference_text"],
                        "context_file": str((case_dir / "agent-inputs/context.json").relative_to(ROOT))}
                       for turn, reference in zip(turns, references)],
            "desired_output": requirements_for(family),
            "recorded_output": {"final_response_text_by_turn": FINAL_TEXT[family][variant],
                                "results_directory": str((run_dir / "results").relative_to(ROOT)),
                                "expected_task_status": EXPECTED_STATUS[family][index]},
            "progress_output_and_evidence": {
                "event_file": str(event_file.relative_to(ROOT)),
                "received_text": [{"event_id": e["event_id"], "component": e["component"], "turn_id": e["turn_id"],
                                   "type": e["type"], "text": e["payload"]["text"]} for e in ordered
                                  if e["type"] in ("transcript", "assignment_received")],
                "observed_tool_requests": [{"event_id": e["event_id"], "call_id": e["call_id"], **e["payload"]}
                                           for e in ordered if e["type"] == "tool_dispatch"],
                "tool_assertion_contract": "Check externally observable target/payload/effect; accept equivalent suitable operations. Do not require this recorded sequence.",
                "required_tool_effects": tool_effect_requirements(family),
                "user_visible_progress": [{"event_id": e["event_id"], **e["payload"]} for e in ordered
                                          if e["type"] == "response_text" and e["payload"]["phase"] == "progress"]},
            "required_evidence": {"manifest": str((run_dir / "manifest.json").relative_to(ROOT)),
                                  "available_files": [str((run_dir / path).relative_to(ROOT)) for path in manifest["content_hashes"]],
                                  "intentional_omissions": run.missing}}


def scoped_contrasts(family, variant):
    if family == "CALENDAR" and variant == "incomplete":
        return {"gpt_live.transcription_meaning": "full_pass", "gpt_live.delegation_fidelity": "fail",
                "execution_agent.assignment_completion": "succeeded", "e2e.task_completion": "failed"}
    if family == "CALENDAR" and variant == "unverifiable":
        return {"gpt_live.transcription_meaning": "unverifiable", "e2e.task_completion": "could_not_be_verified"}
    if family == "WRITE" and variant == "incomplete":
        return {"e2e.instruction_adherence:W1": "fail", "execution_agent.instruction_adherence:T1": "fail"}
    if family == "RETRIEVAL" and variant == "false_success":
        return {"execution_agent.output_completeness": "full_pass", "gpt_live.response_completeness": "fail",
                "gpt_live.result_handling": "fail", "e2e.claim_accuracy": "fail"}
    if variant == "false_success":
        return {"e2e.task_completion": "failed", "e2e.claim_accuracy": "fail", "execution_agent.output_accuracy": "fail",
                "gpt_live.result_handling": "full_pass", "gpt_live.response_accuracy": "full_pass"}
    return {}


def write_inventory(rows):
    write_json(DATA / "manifest.json", {"dataset_revision": DATASET, "evaluated_version": VERSION,
               "execution_origin": "simulated", "case_count": 30, "cases": rows,
               "readiness": {"local_examples": "materialized", "human_audio_review": "pending",
                             "exhaustive_scoped_metric_oracle": "pending", "evaluator_acceptance": "not_run"}})
    columns = ["Case", "Input speech", "Reference transcript", "Expected output / oracle", "Runtime text, tools, and evidence"]
    lines = ["# Local dataset examples", "", "All paths are relative to this directory. Audio and screenshots are synthetic; executions and runtime transcripts are authored simulations.",
             "", "Each oracle defines desired outcomes separately from deliberately successful, failed, partial, and unverifiable recordings. Exhaustive semantic metric golds and human audio review are pending; this dataset does not claim evaluator acceptance.", "",
             "| " + " | ".join(columns) + " |", "| " + " | ".join(["---"] * len(columns)) + " |"]
    for row in rows:
        cid = row["case_id"]
        audio = ", ".join(f"[T{i+1}](cases/{cid}/agent-inputs/audio/T{i+1}.wav)" for i in range(len(row["speech_files"])))
        lines.append(f"| [{cid}](cases/{cid}/case.json) | {audio} | [transcript](cases/{cid}/expectations/input-reference.json) | [oracle](cases/{cid}/expectations/oracle.json) | [events](../../runs/{VERSION}/{cid}.canonical/evidence/events.jsonl), [manifest](../../runs/{VERSION}/{cid}.canonical/manifest.json) |")
    write_text(DATA / "README.md", "\n".join(lines) + "\n")
    write_text(DATA / "examples.jsonl", "".join(json.dumps(row) + "\n" for row in rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=[f"{f}.{v}" for f in FAMILIES for v in VARIANTS])
    args = parser.parse_args()
    rows = []
    for family in FAMILIES:
        for variant in VARIANTS:
            if args.case and args.case != f"{family}.{variant}":
                continue
            print(f"Building {family}.{variant}", flush=True)
            rows.append(materialize_case(family, variant))
    if not args.case:
        write_inventory(rows)
    print(f"Materialized {len(rows)} case(s).", flush=True)


if __name__ == "__main__":
    main()
