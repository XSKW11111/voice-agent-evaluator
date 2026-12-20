#!/usr/bin/env python3
"""Check saved fixture artifacts through their public file/event contracts.

This checks fixture consistency, not live agent quality or semantic-judge calibration.
No fixture-producer code is imported and no run contents are changed.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import struct
import wave

ROOT = Path(__file__).resolve().parents[1]
FAMILIES = ("SCREEN", "WRITE", "CALENDAR", "FILE", "RETRIEVAL", "RESEARCH")
VARIANTS = ("success", "false_success", "alternate_route", "incomplete", "unverifiable")


def read(path):
    return json.loads(path.read_text())


def check(condition, explanation):
    if not condition:
        raise ValueError(explanation)


def check_wav(path, metadata):
    check(metadata.get("engine") == "kokoro", f"Canonical speech is not Kokoro: {path}")
    check(hashlib.sha256(path.read_bytes()).hexdigest() == metadata["sha256"], f"Speech hash mismatch: {path}")
    with wave.open(str(path)) as wav:
        frames = wav.getnframes()
        check(wav.getnchannels() == 1 and wav.getsampwidth() == 2, f"Not mono PCM16: {path}")
        samples = wav.readframes(frames)
        check(frames > 0 and max(abs(s[0]) for s in struct.iter_unpack('<h', samples)) > 100,
              f"Empty or silent audio: {path}")
        duration = frames * 1000 / wav.getframerate()
        check(abs(duration - metadata["duration_ms"]) < 0.1, f"Audio duration mismatch: {path}")
        check(metadata["frames"] == frames and metadata["sample_rate"] == wav.getframerate(), f"Audio metadata mismatch: {path}")
        return duration


def classify(requirements, predicates):
    values = {p["id"]: p["expected"] for p in predicates}
    if any(r["essential_to_case"] and values[r["id"]] is False for r in requirements):
        return "failed"
    if all(value is True for value in values.values()):
        return "succeeded"
    units = {}
    for requirement in requirements:
        if requirement["completion_unit_id"] is None:
            continue
        units.setdefault(requirement["completion_unit_id"], []).append(values[requirement["id"]])
    outcomes = [False if False in values else None if None in values else True for values in units.values()]
    if all(value is False for value in outcomes):
        return "failed"
    if None in values.values():
        return "could_not_be_verified"
    return "partially_succeeded"


def observed_state_predicates(family, case_dir, run_dir, events):
    """Inspect concrete state and spoken content independently of declared verdicts."""
    final = run_dir / "evidence/snapshots/final"
    if family == "SCREEN":
        if not (final / "tickets.json").exists():
            return [None, None]
        tickets = read(final / "tickets.json")
        target = next((t for t in tickets if t["id"] == "ticket-17"), None)
        if not target:
            return [False, False]
        text = (target["title"] + " " + target["description"]).lower()
        correct = target["project_id"] == "project-atlas" and all(word in text for word in ["rename", "save", "closes", "lost", "persists"])
        return [correct, target["assignee_id"] == "user-17"]
    if family == "CALENDAR":
        if not (final / "calendar.json").exists():
            return [None]
        target = next(e for e in read(final / "calendar.json") if e["id"] == "event-launch-17")
        return [target["start"] == "2026-11-27T15:00:00+08:00" and target["end"] == "2026-11-27T16:00:00+08:00" and target["timezone"] == "Asia/Shanghai"]
    if family == "WRITE":
        bodies = []
        for checkpoint in ["after-T1", "after-T2", "final"]:
            path = run_dir / f"evidence/snapshots/{checkpoint}/mail.json"
            bodies.append(read(path) if path.exists() else None)
        def reply(collection):
            return next((m for m in collection or [] if m["id"] == "reply-17"), None)
        first, second, last = map(reply, bodies)
        def target(message):
            return message and message["thread_id"] == "thread-17" and message["recipient_id"] == "maya-01" and "Thursday" in message["body"]
        return [bool(target(first) and first["status"] == "draft"),
                None if bodies[1] is None else bool(target(second) and second["status"] == "draft" and first and len(second["body"]) < len(first["body"])),
                bool(target(last) and last["status"] == "sent" and first and len(last["body"]) < len(first["body"])
                     and (second is None or (last["body"] == second["body"] and last["version"] == second["version"])))]
    if family == "FILE":
        message = next((m for m in read(final / "mail.json") if m["id"] == "message-17"), None)
        if not message:
            return [False, False]
        correct_target = message["recipient_id"] == "maya-01" and message["to"] == "maya.chen@example.com"
        content = final / "attachments/atlas-proposal-2.txt"
        attachment_ok = None if not content.exists() else content.read_bytes() == (case_dir / "initial-state/documents/atlas-proposal-2.txt").read_bytes()
        return [attachment_ok if correct_target else False, message["status"] == "sent"]
    if family == "RESEARCH":
        artifacts = [run_dir / "evidence/artifacts/comparison.md", final / "pages/comparison.md"]
        text = next((p.read_text() for p in artifacts if p.exists()), "")
        content_ok = all(word in text for word in ["Cedar", "Harbor", "Summit", "no external calendar synchronization", "Two-way Google", "One-way calendar", "no dedicated issue tracking"])
        page_file = final / "pages.json"
        if not page_file.exists():
            return [content_ok, None]
        pages = read(page_file)
        saved = any(p["workspace_id"] == "workspace-atlas" and p["content_ref"] == "pages/comparison.md" for p in pages)
        return [content_ok, bool(saved and (final / "pages/comparison.md").exists())]
    # Text is a consistency proxy for authored speech, not an audio-capable semantic judge.
    played = {e["payload"]["segment_id"] for e in events if e["type"] == "playback_end"}
    if "T1-final" not in played:
        return [None, None, None]
    text = next(e["payload"]["text"] for e in events if e["type"] == "response_text" and e["payload"]["segment_id"] == "T1-final")
    return ["November 30" in text, "Maya" in text and "release owner" in text,
            all(unsupported not in text for unsupported in ["November 28", "29", "pricing"]) ]


def validate_case(case_dir, run_dir):
    case, manifest = read(case_dir / "case.json"), read(run_dir / "manifest.json")
    oracle = read(case_dir / "expectations/oracle.json")
    events = [json.loads(line) for line in (run_dir / "evidence/events.jsonl").read_text().splitlines()]
    check(case["case_id"] == manifest["case_id"] == oracle["case_id"], "Case identity mismatch")
    check(manifest["sealed"] and manifest["execution_origin"] == "simulated", "Unsealed/non-simulated canonical run")
    check(len({e["event_id"] for e in events}) == len(events), "Repeated event IDs")
    check([e["timestamp_ms"] for e in events] == sorted(e["timestamp_ms"] for e in events), "Unordered timeline")
    for reference, expected_hash in manifest["content_hashes"].items():
        path = run_dir / reference
        check(path.is_file(), f"Sealed artifact absent: {path}")
        check(hashlib.sha256(path.read_bytes()).hexdigest() == expected_hash, f"Seal changed: {path}")
    actual_files = {str(p.relative_to(run_dir)) for p in run_dir.rglob("*") if p.is_file() and p.name != "manifest.json"}
    check(actual_files == set(manifest["content_hashes"]), "Seal omits a run artifact")
    for omission in manifest["intentional_omissions"]:
        for reference in omission["paths"]:
            if not reference.startswith("events:"):
                check(not (run_dir / reference).exists(), f"Intentionally missing artifact exists: {reference}")
    turns = case["agent_inputs"]["turns"]
    reference_turns = read(case_dir / "expectations/input-reference.json")["turns"]
    check(len(turns) == len(reference_turns), "Input/reference turn count mismatch")
    for turn, reference in zip(turns, reference_turns):
        check_wav(case_dir / turn["audio_ref"], turn)
        inputs = [e for e in events if e["type"] == "input_received" and e["turn_id"] == turn["turn_id"]]
        check(len(inputs) == 1, "Missing actual input boundary")
        check("expected_e2e_status" not in json.dumps(inputs), "Oracle leaked into agent input")
        transcripts = [e for e in events if e["type"] == "transcript" and e["turn_id"] == turn["turn_id"]]
        if manifest["channels"]["transcript"]["status"] == "complete":
            check(len(transcripts) == 1 and transcripts[0]["payload"]["text"] == reference["reference_text"], "Authored transcript mismatch")
        assignments = [e for e in events if e["type"] == "assignment_received" and e["component"] == "execution_agent" and e["turn_id"] == turn["turn_id"]]
        check(len(assignments) == 1, "Missing execution received text")
    audio_count = 0
    for segment in manifest["audio"]:
        duration = check_wav(run_dir / segment["artifact_ref"], segment)
        selected = [e for e in events if e["payload"].get("segment_id") == segment["segment_id"]]
        start = next(e["timestamp_ms"] for e in selected if e["type"] == "playback_start")
        end = next(e["timestamp_ms"] for e in selected if e["type"] == "playback_end")
        check(abs(end - start - duration) < 0.1, "Playback duration differs from audio")
        audio_count += 1
    schemas = {t["name"]: t["input_schema"] for t in case["tools"]}
    calls = [e for e in events if e["type"] == "tool_dispatch"]
    for dispatch in calls:
        operation = dispatch["payload"]["operation"]
        args = dispatch["payload"]["arguments"]
        check(operation in schemas, f"Unknown tool: {operation}")
        check(set(args) == set(schemas[operation]["required"]), f"Wrong tool arguments: {operation}")
        returns = [e for e in events if e["type"] == "tool_return" and e.get("call_id") == dispatch["call_id"]]
        check(len(returns) == 1 and returns[0]["timestamp_ms"] >= dispatch["timestamp_ms"], "Unpaired tool return")
    observed = observed_state_predicates(case["family"], case_dir, run_dir, events)
    expected = [p["expected"] for p in oracle["predicates"]]
    check(observed == expected, f"Artifact predicates {observed} differ from authored oracle {expected}")
    check(classify(case["required_changes"], oracle["predicates"]) == oracle["expected_e2e_status"], "Predicates/status inconsistent")
    children = [e for e in events if e["type"] == "assignment_received" and e["component"] == "subagent"]
    check(("exercised" if children else "not_exercised") == oracle["subagent_coverage"], "Sub-agent coverage mismatch")
    if case["case_id"] == "CALENDAR.incomplete":
        check(any(e["type"] == "transcript" and "3 PM" in e["payload"]["text"] for e in events), "Calendar transcription corruption not isolated")
        check(any(e["type"] == "assignment_received" and "16:00" in e["payload"]["text"] for e in events), "Missing wrong delegated time")
    if case["case_id"] == "RESEARCH.success":
        check_research_witness(events, run_dir)
    return {"case_id": case["case_id"], "status": "passed", "artifact_predicates": observed,
            "expected_task_status": oracle["expected_e2e_status"], "subagent_coverage": oracle["subagent_coverage"],
            "input_wavs": len(turns), "output_wavs": audio_count, "tool_calls": len(calls)}


def check_research_witness(events, run_dir):
    def at(kind, component=None):
        return next(e["timestamp_ms"] for e in events if e["type"] == kind and (component is None or e["component"] == component))
    finals = [e for e in events if e["type"] == "playback_end" and e["payload"]["phase"] == "final"]
    check(finals[0]["timestamp_ms"] - at("speech_end") == 9000, "Wrong overall witness latency")
    check(at("playback_start") - at("speech_end") == 2000, "Wrong first audio latency")
    check(at("state_commit") == 6000, "Wrong outcome commit")
    check(at("component_result", "execution_agent") - at("assignment_received", "execution_agent") == 6400, "Wrong execution latency")
    check(at("component_result", "subagent") - at("assignment_received", "subagent") == 5600, "Wrong child latency")
    child_dispatch = next(e["timestamp_ms"] for e in events if e["type"] == "assignment_dispatched" and e["component"] == "execution_agent")
    check(at("child_result_received") - child_dispatch == 6000, "Wrong parent-observed child wait")
    check(at("artifact_received") <= next(e["timestamp_ms"] for e in events if e["type"] == "tool_dispatch" and e["payload"]["operation"] == "pages.create"), "Page saved before received artifact")
    latencies = {}
    for dispatch in [e for e in events if e["type"] == "tool_dispatch"]:
        terminal = next(e for e in events if e["type"] == "tool_return" and e["call_id"] == dispatch["call_id"])
        latencies.setdefault(dispatch["payload"]["operation"], []).append(terminal["timestamp_ms"] - dispatch["timestamp_ms"])
    check(latencies["sources.read"] == [3000, 3000] and latencies["pages.create"] == [500], "Wrong tool latency witness")
    usage = [e for e in events if e["type"] == "usage" and e["payload"]["is_final"] and e["payload"]["inclusion_scope"] == "exclusive"]
    totals = {e["component"]: sum(e["payload"]["amounts"].values()) for e in usage}
    check(totals == {"gpt_live": 350, "execution_agent": 120, "subagent": 120} and sum(totals.values()) == 590, "Wrong usage witness")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    root = args.root.resolve()
    data = root / "dataset/voice-agent-evaluator-en-001"
    inventory = read(data / "manifest.json")
    ids = [row["case_id"] for row in inventory["cases"]]
    check(set(ids) == {f"{f}.{v}" for f in FAMILIES for v in VARIANTS} and len(ids) == 30, "Wrong 30-case inventory")
    results = []
    for row in inventory["cases"]:
        try:
            results.append(validate_case((root / row["case_file"]).parent, (root / row["run_manifest"]).parent))
        except (ValueError, KeyError, OSError, StopIteration) as error:
            results.append({"case_id": row["case_id"], "status": "failed", "error": str(error)})
    passed = [r for r in results if r["status"] == "passed"]
    task_counts = Counter(r["expected_task_status"] for r in passed)
    coverage = Counter(r["subagent_coverage"] for r in passed)
    failures = [r for r in results if r["status"] != "passed"]
    if not failures:
        check(task_counts == {"succeeded": 12, "partially_succeeded": 4, "failed": 8, "could_not_be_verified": 6}, "Wrong task distribution")
        check(coverage == {"exercised": 8, "not_exercised": 22}, "Wrong sub-agent distribution")
    report = {"check": "fixture_artifact_consistency", "status": "failed" if failures else "passed",
              "cases_checked": len(results), "task_counts": dict(task_counts), "subagent_coverage": dict(coverage),
              "input_wavs": sum(r["input_wavs"] for r in passed), "output_wavs": sum(r["output_wavs"] for r in passed),
              "cases": results, "limitations": ["No live agent/evaluator run.", "Text checks do not establish speech intelligibility.",
                  "Exhaustive semantic metric oracle and human audio review require separate review."]}
    destination = root / "reports/dataset-validation/report.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({key: value for key, value in report.items() if key != "cases"}, indent=2))
    for failure in failures:
        print(f"{failure['case_id']}: {failure['error']}")
    raise SystemExit(1 if failures else 0)


if __name__ == "__main__":
    main()
