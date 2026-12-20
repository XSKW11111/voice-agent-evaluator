"""Drive the target through macOS. Read journal identity and timing only, never app outcomes."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import time
from urllib.parse import urlencode

from .browser_address_observations import CLOCK, recognized, stamp_ms, timestamp, waveform_comparison
from .desktop_selectors import BUTTONS, SelectionError, codex_selection, recording_toolbar
from .controls_app import click_dictate, native_click_available
from .live_support import Blocked, Deadline, digest, now_ms, read_json, write_json


# This desktop serializer appends one LF after the plain message body.
# Unknown versions retain strict comparison of the raw message.
FRAMED_BUILD = ("26.1215.41732", "45005", "2fefa0ac4849400844ca40d6101762c67dbaa0363fb48bad106526fbeb663306")


def desktop_build(app, desktop):
    version = desktop["CFBundleShortVersionString"], str(desktop.get("CFBundleVersion", ""))
    if version != FRAMED_BUILD[:2]:
        return (*version, None)
    checksum = sha256()
    try:
        with (app / "Contents/Resources/webview.asar").open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                checksum.update(chunk)
    except OSError:
        return (*version, None)
    return (*version, checksum.hexdigest())


def submission_evidence(composer, submitted, turn_id, build):
    raw = submitted["text"]
    framed = build == FRAMED_BUILD and submitted.get("plain_text") is True and raw.endswith("\n")
    body = raw[:-1] if framed else raw
    return {"unchanged": body == composer, "raw_equal": raw == composer,
            "transport_suffix": "LF" if framed else None, "message_id": submitted["id"],
            "desktop_turn_id": turn_id, "text": raw, "composer_bytes": len(composer.encode()),
            "submitted_bytes": len(raw.encode())}


COMPOSER_ACTIONS = frozenset(BUTTONS) | {"codex-state"}


def composer_control(native_helper, action, *args, timeout):
    pid, workspace, *expected = args
    deadline = time.monotonic() + timeout
    snapshot = native_helper("codex-snapshot", pid, timeout=timeout)
    state, press = codex_selection(snapshot, workspace, action, *expected)
    if press is None:
        return state
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise Blocked("Codex snapshot expired before button press.")
    return native_helper("codex-press", pid, *press, timeout=remaining)


class DesktopTurn:
    """Read the authoritative desktop journal for the new chat in the dedicated workspace."""

    def __init__(self, root, workspace, opened_ms):
        self.root = root
        self.workspace = str(workspace.resolve())
        self.opened_ms = opened_ms
        self.path = None
        self.offset = 0
        self.session = None
        self.turns = {}
        self.messages = {}
        self.completed = {}

    def refresh(self):
        if self.path is None:
            date = datetime.fromtimestamp(self.opened_ms / 1000, timezone.utc)
            end = date + timedelta(minutes=3)
            days = {day.strftime("%Y/%m/%d") for day in (date, date.astimezone(), end, end.astimezone())}
            for day in days:
                daily = self.root / day
                for path in daily.glob("rollout-*.jsonl"):
                    if path.stat().st_mtime * 1000 < self.opened_ms - 1000:
                        continue
                    with path.open("rb") as file:
                        try:
                            meta = json.loads(file.readline())
                            if meta.get("type") != "session_meta" or meta["payload"].get("cwd") != self.workspace:
                                continue
                            first = file.readline()
                        except ValueError:
                            continue
                    # An older chat in the persistent folder may have just been updated.
                    created = meta["payload"].get("timestamp") or meta.get("timestamp")
                    if not isinstance(created, str):
                        continue
                    if timestamp(created) < self.opened_ms:
                        # Codex may allocate an empty chat before the first persisted turn.
                        if not first.endswith(b"\n") or timestamp(meta["timestamp"]) < self.opened_ms:
                            continue
                        event = json.loads(first)
                        if (event.get("type") != "event_msg"
                                or event["payload"].get("type") != "task_started"
                                or timestamp(event["timestamp"]) < self.opened_ms):
                            continue
                    if self.path is not None and self.path != path:
                        raise ValueError("More than one desktop session started in the browser workspace.")
                    self.path = path
                    self.session = {key: meta["payload"].get(key) for key in ("id", "cli_version")}
        if self.path is None:
            return
        with self.path.open("rb") as file:
            file.seek(self.offset)
            while True:
                line = file.readline()
                if not line.endswith(b"\n"):
                    break
                self.offset = file.tell()
                self.observe(json.loads(line))

    def observe(self, row):
        data = row["payload"]
        turn = data.get("turn_id")
        if not turn:
            return
        if row["type"] == "turn_context" and data.get("cwd") == self.workspace:
            self.turns[turn] = data.get("model")
        if row["type"] != "event_msg":
            return
        if data.get("thread_id", self.session["id"]) != self.session["id"]:
            return
        if data.get("type") == "task_complete" and data.get("root_turn_id", turn) == turn:
            self.completed[turn] = {"id": f"{turn}:task_complete", "observed_event_ms": timestamp(row["timestamp"])}
        if data.get("type") != "item_completed" or data.get("thread_id") != self.session["id"]:
            return
        item = data.get("item", {})
        if item.get("type") == "UserMessage":
            parts = item.get("content", [])
            if parts and all(part.get("type") == "text" and isinstance(part.get("text"), str) for part in parts):
                self.messages[turn] = {"id": item["id"], "plain_text": len(parts) == 1 and not parts[0].get("text_elements"),
                                       "text": "\n".join(part["text"] for part in parts),
                                       "observed_event_ms": timestamp(row["timestamp"])}


@dataclass(frozen=True)
class DesktopSession:
    pid: int
    workspace: str
    journal: DesktopTurn
    build: tuple = ()


def require_click_access():
    if not native_click_available():
        raise Blocked("Voice Agent Evaluator Live Helper needs Accessibility and event posting access before dictation.")


def prepare_target(attempt, workspace, app, desktop):
    attempt.stage = "codex_setup"
    build = desktop_build(app, desktop)
    attempt.agent_configuration.update(desktop_build=build[1], webview_sha256=build[2])
    attempt.event("desktop_serializer", version=build[0], build=build[1], webview_sha256=build[2],
                  known_plain_text_lf=build == FRAMED_BUILD)
    opened = now_ms()
    link = "codex://new?" + urlencode({"path": workspace})
    subprocess.run(["/usr/bin/open", "-a", str(app), link], check=True, timeout=attempt.remaining(6))
    attempt.event("workspace_launch_requested", workspace=str(workspace), launcher="codex://new")
    journal = DesktopTurn(Path.home() / ".codex/sessions", workspace, opened)
    deadline = time.monotonic() + 14
    problem = "No unique desktop process was observed."
    pid = None
    probes = 0
    while time.monotonic() < deadline:
        listing = subprocess.run(["/bin/ps", "-axo", "pid=,comm="],
                                 capture_output=True, text=True, timeout=attempt.remaining(2))
        executable = str(app / "Contents/MacOS" / desktop["CFBundleExecutable"])
        pids = [pid for line in listing.stdout.splitlines()
                for pid, _, path in [line.strip().partition(" ")] if path.strip() == executable]
        if len(pids) == 1 and pids[0].isdigit():
            pid = int(pids[0])
            probes += 1
            try:
                state = attempt.call("codex-state", pid, str(workspace))
            except Blocked as error:
                problem = str(error)
            else:
                if state["composer_text"] == "" and state["dictation_ready"] and not state["dictation_recording"]:
                    attempt.event("prepared_codex_composer", workspace=workspace.name, desktop_version=attempt.version,
                                  workspace_match=state["workspace_match"])
                    return DesktopSession(pid, str(workspace), journal, build)
                if state["composer_text"]:
                    raise Blocked("The test composer contains a draft. Preserved it without starting dictation.")
                problem = "The named chat did not expose an idle, empty composer and Dictate control."
        time.sleep(min(0.2, attempt.remaining()))
    raise Blocked(f"Codex setup for {workspace.name} (PID {pid}, {probes} probes): {problem}")


def dictate(attempt, source, session):
    pid, workspace = session.pid, session.workspace
    attempt.stage = "dictation_setup"
    require_click_access()
    route = attempt.call("select-input")
    dictation_on = False
    try:
        attempt.event("virtual_input_selected", **route)
        snapshot = attempt.call("codex-snapshot", pid)
        try:
            _, refs = codex_selection(snapshot, workspace, "start-dictation")
        except SelectionError as error:
            raise Blocked(str(error)) from error
        bounds = next(n["bounds"] for n in snapshot["nodes"] if n["ref"] == refs[-1])
        anchor = dict(window=snapshot["window"], bounds=bounds)

        def click(name, rect):
            try:
                click_dictate(pid, rect, name.encode())
            except (ValueError, PermissionError) as error:
                raise Blocked(str(error)) from error

        def toolbar(state):
            try:
                return recording_toolbar(state, anchor)
            except SelectionError as error:
                raise Blocked(str(error)) from error

        click("Dictate", bounds)
        dictation_on = True
        attempt.event("dictate_pressed", method="verified native click", bounds=bounds)
        ready_at = time.monotonic() + 5

        def recording():
            state = attempt.call("codex-snapshot", pid, timeout=2)
            controls = toolbar(state)
            if controls:
                attempt.event("dictation_recording", at=stamp_ms(state["at"]),
                              controls=controls, same_window=True)
                return True
            if time.monotonic() >= ready_at:
                raise Blocked("Recording toolbar was not confirmed after Dictate.")
            return None

        attempt.wait(recording)
        attempt.stage = "dictation"
        attempt.measured = True
        monitor = attempt.file("audio/T1-input-monitor.wav")
        # Establish a conservative timer before handoff. Replace it with the observed sample time below.
        attempt.start("dictation", now_ms())
        delivery = attempt.call("deliver", source, monitor, timeout=22)
        if delivery["device_id"] != route["device_id"]:
            raise Blocked("The independent monitor did not record the selected virtual microphone.")
        first_buffer = delivery["recording_started"].get("first_buffer_sample_utc")
        request_ms = stamp_ms(delivery["playback_requested"]) - timestamp(first_buffer) if first_buffer else 0
        comparison = waveform_comparison(source, monitor, playback_request_ms=request_ms)
        start = (timestamp(first_buffer) + comparison["offset_ms"] if first_buffer
                 and comparison["matches_source"] else stamp_ms(delivery["playback_requested"]))
        if first_buffer and comparison["matches_source"]:
            attempt.start("dictation", start)
        write_json(attempt.file("audio/T1-delivery.json"), {
            **delivery, "start_at": start, "end_at": (start + comparison["source_duration_ms"]
                                                       if first_buffer and comparison["matches_source"] else None),
            "start_origin": "aligned microphone samples" if first_buffer and comparison["matches_source"]
            else "player request only", "clock_id": CLOCK, "source_wav_sha256": digest(source),
            "monitor_wav_sha256": digest(monitor), "comparison_result": comparison,
        })
        attempt.inputs["delivery"] = comparison
        attempt.event("virtual_microphone_observed", at=start, deadline="dictation", **comparison)
        controls = toolbar(attempt.call("codex-snapshot", pid))
        if not controls:
            raise Blocked("Recording toolbar disappeared before Stop.")
        click("Stop dictation", controls["Stop dictation"])
        attempt.event("stop_dictation_pressed")
        previous_text = None
        seen_at = None

        def composer():
            nonlocal previous_text, seen_at
            nonlocal dictation_on
            snapshot = attempt.call("codex-snapshot", pid)
            if toolbar(snapshot):
                return None
            try:
                state, _ = codex_selection(snapshot, workspace, "codex-state")
            except SelectionError:
                return None
            if dictation_on and state["dictation_ready"]:
                dictation_on = False
                attempt.event("dictation_idle", at=stamp_ms(state["at"]))
            text = state["composer_text"]
            # A re-enabled Dictate button can also appear while transcription is pending.
            if not (text.strip() and not state["dictation_recording"] and state["dictation_ready"] and state["send_ready"]):
                previous_text = None
                return None
            if text != previous_text:
                previous_text, seen_at = text, time.monotonic()
                return None
            return state if time.monotonic() - seen_at >= 0.5 else None

        state = attempt.wait(composer)
        attempt.remaining()
        text = state["composer_text"]
        attempt.timers.pop("dictation")
        attempt.file("inputs/T1-dictated.txt").write_bytes(text.encode("utf-8"))
        reference = read_json(attempt.case_dir / "expectations/input-reference.json")["turns"][0]["reference_text"]
        if comparison["matches_source"]:
            attempt.inputs["recognition"] = {"matches_reference": recognized(reference, text), "text": text}
        attempt.event("dictation_finished", at=stamp_ms(state["at"]), deadline="dictation", text=text,
                      recognition=attempt.inputs["recognition"])
        return text
    finally:
        if dictation_on:
            try:
                controls = toolbar(attempt.cleanup("codex-snapshot", pid, timeout=3))
                if controls:
                    click("Cancel dictation", controls["Cancel dictation"])
                    time.sleep(0.4)
                idle = attempt.cleanup("codex-state", pid, workspace, timeout=3)
                if not idle["dictation_ready"]:
                    raise Blocked("Idle composer unverified after cleanup.")
                attempt.event("dictation_cleanup_idle")
            except (Blocked, OSError) as error:
                attempt.event("dictation_stop_unverified", reason=str(error))
        try:
            restored = attempt.cleanup("restore-input", route["previous_device_id"], route["device_id"], timeout=4)
            attempt.event("virtual_input_restored", expected_device_id=route["previous_device_id"], **restored)
        except (Blocked, OSError) as error:
            attempt.event("virtual_input_restoration_unverified", reason=str(error))


def observe_turn(attempt, text, session):
    pid, workspace, journal = session.pid, session.workspace, session.journal
    attempt.stage = "browser_execution"
    submitting = now_ms()
    attempt.start("browser_execution", submitting)
    snapshot = attempt.call("codex-snapshot", pid)
    try:
        _, refs = codex_selection(snapshot, workspace, "submit", text)
        button = next(n for n in snapshot["nodes"] if n["ref"] == refs[-1])
        click_dictate(pid, button["bounds"], b"Send")
    except (ValueError, PermissionError) as error:
        raise Blocked(str(error)) from error
    attempt.event("send_pressed", method="verified native click")

    def message():
        journal.refresh()
        rows = [(turn, item) for turn, item in journal.messages.items()
                if turn in journal.turns and item["observed_event_ms"] >= submitting]
        if len(rows) > 1:
            raise Blocked("Multiple new prompts were observed in the designated desktop chat.")
        return rows[0] if rows else None

    turn_id, submitted = attempt.wait(message)
    attempt.agent_configuration.update(desktop_journal=journal.session,
                                       model=journal.turns.get(turn_id))
    attempt.start("browser_execution", submitted["observed_event_ms"])
    attempt.file("inputs/T1.txt").write_bytes(submitted["text"].encode("utf-8"))
    attempt.inputs["submission"] = submission_evidence(text, submitted, turn_id, session.build)
    attempt.event("dictated_prompt_submitted", at=submitted["observed_event_ms"], deadline="browser_execution",
                  **attempt.inputs["submission"])

    def completed():
        journal.refresh()
        return journal.completed.get(turn_id)

    done = attempt.wait(completed)
    if done["observed_event_ms"] < submitted["observed_event_ms"]:
        raise Blocked("Desktop completion predates the submitted message.")
    if done["observed_event_ms"] > submitted["observed_event_ms"] + 1000 * attempt.timing["browser_execution"]["maximum_seconds"]:
        raise Deadline("browser_execution", attempt.stage)
    attempt.timers.pop("browser_execution")
    attempt.event("codex_turn_completed", at=done["observed_event_ms"], completion_id=done["id"])
    return submitted["observed_event_ms"], {"id": done["id"], "observed_event_ms": done["observed_event_ms"]}
