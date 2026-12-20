"""Run BROWSER-ADDRESS-01 through Codex desktop dictation on a prepared Mac."""

import argparse
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import json
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Optional
from uuid import uuid4

from .desktop_selectors import SelectionError, chrome_selection
from .collectors import ARTIFACT, Collector, selections
from .codex_desktop import COMPOSER_ACTIONS, composer_control, dictate, observe_turn, prepare_target
from .live_support import Blocked, Deadline, digest, now_ms, read_json, write_json
from .browser_address_observations import CLOCK, native_action_evidence, navigation_check, stamp_ms
from .controls_app import APP as HELPER, NAME as HELPER_NAME, NativeActions, bundled_controls, native_helper


ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "dataset/voice-agent-evaluator-benchmark-browser-en-001"
CASE = DATASET / "cases/BROWSER-ADDRESS-01"
CACHE = ROOT / ".cache/browser-address-live"
DESKTOP = Path("/Applications/ChatGPT.app")
CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
CHANNELS = ("gpt_live_events", "execution_agent_events", "subagent_events", "tool_events",
            "transcript", "playback_audio", "final_state", "checkpoints", "attachment_content", "usage")


@dataclass(frozen=True)
class CollectionResult:
    status: str
    reason: Optional[str] = None
    run_id: Optional[str] = None
    run_dir: Optional[Path] = None


def utc():
    return datetime.now(timezone.utc).isoformat()


def log(step, **evidence):
    print(json.dumps({"time": utc(), "step": step, **evidence}, ensure_ascii=False), flush=True)


def helper_build_inputs():
    body = bundled_controls()
    host = (ROOT / "scripts/evaluator-controls.swift").read_text().replace("CONTROL_DIGEST", sha256(body).hexdigest())
    source = (ROOT / "scripts/browser-address-helper.swift").read_bytes() + b"\n" + host.encode()
    info = {
        "CFBundleExecutable": "helper",
        "CFBundleIdentifier": "local.voiceagentevaluator.address-live-helper",
        "CFBundleName": HELPER_NAME,
        "CFBundleDisplayName": HELPER_NAME,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "1.0",
        "CFBundleVersion": "1",
        "LSUIElement": True,
        "NSMicrophoneUsageDescription": "Record the benchmark WAV from the BlackHole virtual microphone.",
    }
    cache_key = sha256(source + plistlib.dumps(info)).hexdigest()
    return (source, body), info, cache_key


def helper_current(cache_key):
    executable = HELPER / "Contents/MacOS/helper"
    if not executable.is_file():
        return False
    try:
        if read_json(HELPER.parent / "build.json") != {"source_sha256": cache_key}:
            return False
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(HELPER)], check=True, timeout=5)
        return True
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def build_helper(*, upgrade=False):
    (source, body), info, cache_key = helper_build_inputs()
    if helper_current(cache_key):
        return HELPER
    if HELPER.exists() and not upgrade:
        raise Blocked("Installed helper preserved. Review changes and run voice-agent-evaluator setup codex-desktop --upgrade-helper.")
    CACHE.mkdir(parents=True, exist_ok=True)
    HELPER.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="build-", dir=HELPER.parent) as directory:
        bundle = Path(directory) / HELPER.name
        target = bundle / "Contents/MacOS/helper"
        target.parent.mkdir(parents=True)
        swift = Path(directory) / "helper.swift"
        swift.write_bytes(source)
        resources = bundle / "Contents/Resources"
        resources.mkdir()
        (resources / "controls.py").write_bytes(body)
        (bundle / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
        subprocess.run(["swiftc", "-swift-version", "5", "-parse-as-library",
                        "-module-cache-path", str(CACHE / "swift-modules"), str(swift), "-o", str(target)],
                       check=True, timeout=45)
        subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(bundle)], check=True, timeout=5)
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(bundle)], check=True, timeout=5)
        previous = Path(directory) / "previous.app"
        if HELPER.exists():
            HELPER.rename(previous)
        try:
            bundle.rename(HELPER)
        except OSError:
            if previous.exists():
                previous.rename(HELPER)
            raise
    write_json(HELPER.parent / "build.json", {"source_sha256": cache_key})
    return HELPER


def helper(action, *args, timeout=8):
    try:
        if action in COMPOSER_ACTIONS:
            return composer_control(native_helper, action, *args, timeout=timeout)
        observation = native_helper(action, *args, timeout=timeout)
        if action in ("chrome-state", "chrome-capture"):
            return chrome_selection(observation)
        return observation
    except SelectionError as error:
        raise Blocked(str(error)) from error


def check_permissions(emit_event, *, request=False):
    permissions = helper("request-permissions" if request else "permissions", timeout=120 if request else 8)
    emit_event("host_preflight", **permissions)
    required = {"monitoring": "Input Monitoring", "posting": "Accessibility (event posting)",
                "accessibility": "Accessibility", "screen_recording": "Screen & System Audio Recording",
                "microphone": "Microphone", "loopback_device_id": "BlackHole 2ch"}
    missing = [label for key, label in required.items() if not permissions.get(key)]
    probe = permissions.get("accessibility_diagnostics", {})
    if probe.get("probe") == "application_role_unavailable":
        code = probe.get("ax_error")
        if "Accessibility" not in missing:
            missing.append("Accessibility")
        reason = "macOS disabled AX access" if code == -25211 else "app role read failed"
        missing[missing.index("Accessibility")] = (
            f"Accessibility ({reason}, AXError {code}, {probe.get('target')})"
        )
    if missing:
        advice = "Run voice-agent-evaluator setup codex-desktop."
        if probe.get("ax_error") == -25211:
            advice = (f"Check System Settings → Privacy & Security → Device Control and Data Access "
                      f"for {HELPER}. If an older entry is enabled, remove it and add this app again.")
        raise Blocked("Missing Mac prerequisites: " + ", ".join(missing) + ". " + advice)


@contextmanager
def desktop_lease():
    if sys.platform != "darwin":
        raise Blocked("The Codex desktop dictation runner requires macOS.")
    CACHE.mkdir(parents=True, exist_ok=True)
    with (CACHE / "run.lock").open("a") as lease:
        try:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise Blocked("An address-bar run or helper setup is already active.") from error
        yield


def setup(emit_event, *, upgrade=False):
    try:
        with desktop_lease():
            app = build_helper(upgrade=upgrade)
            emit_event("requesting_mac_permissions", helper=str(app))
            check_permissions(emit_event, request=True)
    except (Blocked, OSError, subprocess.SubprocessError) as error:
        return CollectionResult("blocked", reason=str(error))
    return CollectionResult("completed")


def prepare_path(parent, relative):
    path = parent / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def append_jsonl(path, record):
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(record, ensure_ascii=False) + "\n")


class Attempt:
    def __init__(self, launched_at, case_dir, batch_id, emit_event):
        self.case_dir = case_dir
        self.case = read_json(case_dir / "case.json")
        self.contract = read_json(case_dir / "expectations/capture-contract.json")
        self.timing = self.contract["timing"]
        self.stage = "preflight"
        self.timers = {"whole_run": launched_at + self.timing["whole_run"]["maximum_seconds"]}
        self.run_id = "codex-voice-address-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:8]
        self.batch_id = batch_id or self.run_id
        self.emit_event = emit_event
        self.run = ROOT / "runs/browser-address-live" / self.run_id
        self.events = []
        self.collector_records = {}
        self.measured = False
        self.inputs = dict.fromkeys(("delivery", "recognition", "submission"))
        self.browser = dict.fromkeys(("target_tab", "visibility", "focus", "editable_value", "route",
                                      "enter", "suggestion", "submission"))
        self.agent_configuration = {"entry_point": "Codex desktop", "input_modality": "desktop_dictation",
                                    "desktop_journal": None, "model": None}
        self.event("runner_started", at=now_ms() - (time.monotonic() - launched_at) * 1000,
                   deadline="whole_run", maximum_seconds={key: value["maximum_seconds"] for key, value
                                                          in self.timing.items() if isinstance(value, dict)})

    def event(self, event_id, at=None, **payload):
        at = now_ms() if at is None else at
        details = {**payload, "stage": self.stage}
        self.events.append({"case_id": self.case["case_id"], "run_id": self.run_id, "turn_id": "T1",
                            "component": "observer", "invocation_id": "mac-collector", "type": "snapshot",
                            "origin": "measured", "clock_id": CLOCK, "timestamp_ms": at, "event_id": event_id,
                            "payload": details})
        self.emit_event(event_id, **{**details, "run_id": self.run_id if self.measured else None})

    def start(self, timer, at):
        self.timers[timer] = time.monotonic() + (at - now_ms()) / 1000 + self.timing[timer]["maximum_seconds"]

    def remaining(self, limit=None):
        name = min(self.timers, key=self.timers.get)
        remaining = self.timers[name] - time.monotonic()
        if remaining <= 0:
            raise Deadline(name, self.stage)
        return min(remaining, limit) if limit is not None else remaining

    def call(self, action, *args, timeout=8):
        try:
            return helper(action, *args, timeout=self.remaining(timeout))
        except Blocked:
            self.remaining()
            raise

    def wait(self, observe, process=None):
        while True:
            time.sleep(min(0.045, self.remaining()))
            result = observe()
            if result is not None:
                return result
            if process is not None and process.poll() is not None:
                raise Blocked("The independent Chrome observer exited before completing its observation.")

    @staticmethod
    def cleanup(action, *args, timeout):
        # Restoration still needs a bounded opportunity after a stage timeout.
        return helper(action, *args, timeout=timeout)

    def file(self, name):
        return prepare_path(self.run, "evidence/" + name)

    def seal(self):
        expected = ("collection_purpose", "dataset_revision", "case_id", "case_revision", "schema_revision")
        manifest = {key: self.case[key] for key in expected}
        manifest.update(execution_origin="live", target_system="codex", evaluated_version=f"Codex desktop {self.version}",
                        run_id=self.run_id, batch_id=self.batch_id, tool_contract_revision=1, clock_id=CLOCK,
                        clock_mappings={}, pending_operations=[], sealed=True, audio=[],
                        agent_configuration=self.agent_configuration,
                        channels={channel: {"status": "complete" if channel in ("final_state", "checkpoints")
                                            else "unavailable"} for channel in CHANNELS})
        if self.collector_records:
            write_json(self.run / ARTIFACT, {"version": 1, "run_id": self.run_id,
                                            "collectors": self.collector_records})
            tokens = self.collector_records.get("token_usage", {})
            if tokens.get("mode") != "disabled" and tokens:
                manifest["channels"]["usage"] = {"status": tokens["coverage"]}
            manifest["agent_configuration"]["metric_collectors_ref"] = ARTIFACT
        write_json(self.file("snapshots/final/input.json"), self.inputs)
        write_json(self.file("snapshots/after-T1/browser.json"), self.browser)
        for event in self.events:
            append_jsonl(self.file("events.jsonl"), event)
        manifest["content_hashes"] = {path.relative_to(self.run).as_posix(): digest(path)
                                      for path in sorted((self.run / "evidence").rglob("*")) if path.is_file()}
        write_json(self.run / "manifest.json", manifest)
        self.emit_event("attempt_sealed", run_id=self.run_id, path=str(self.run))


def stop_owned(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def observer_file(attempt, name):
    path = attempt.file("browser/" + name)
    error = path.with_name("observer-error.json")
    if error.is_file():
        raise Blocked(read_json(error)["reason"])
    return read_json(path) if path.is_file() else None


def browser_workspace():
    workspace = ROOT / "VoiceAgentEvaluatorBrowser"
    if workspace.is_symlink():
        raise Blocked("The browser workspace must be a project-local directory.")
    workspace.mkdir(exist_ok=True, mode=0o700)
    if any(child.name != ".DS_Store" for child in workspace.iterdir()):
        raise Blocked(f"Expected an empty workspace at {workspace}. Existing files were preserved.")
    return workspace


def running_browser():
    listing = subprocess.run(["/bin/ps", "-axww", "-o", "pid=,args="], capture_output=True,
                             text=True, check=True, timeout=3)
    prefix = f"{CHROME} --user-data-dir={CACHE}/"
    matches = []
    for line in listing.stdout.splitlines():
        pid, _, command = line.strip().partition(" ")
        command = command.lstrip()
        if not command.startswith(prefix):
            continue
        relative, _, flags = command[len(prefix):].partition(" ")
        if not re.fullmatch(r"codex-voice-address-\d{8}-\d{6}-[0-9a-f]{8}/chrome", relative):
            continue
        profile = CACHE / relative
        if (profile.resolve() != profile or not profile.is_dir()
                or "--remote-debugging-port=0" not in flags.split()
                or "--remote-debugging-address=127.0.0.1" not in flags.split()):
            raise Blocked("Cannot verify the running test Chrome profile.")
        matches.append((int(pid), profile))
    if len(matches) > 1:
        raise Blocked("Multiple test Chrome profiles are running. Keep one open before retrying.")
    return matches[0] if matches else None


def browser_process(attempt):
    existing = running_browser()
    if existing:
        attempt.event("browser_reused", pid=existing[0], keep_open=True)
        return existing
    profile = CACHE / attempt.run_id / "chrome"
    profile.mkdir(parents=True, mode=0o700)
    chrome = subprocess.Popen([str(CHROME), "--user-data-dir=" + str(profile), "--remote-debugging-port=0",
                               "--remote-debugging-address=127.0.0.1", "--lang=en-US", "--no-first-run",
                               "--no-default-browser-check", "--disable-background-networking",
                               "--force-renderer-accessibility=complete", "about:blank"],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              start_new_session=True)
    attempt.event("browser_launched", pid=chrome.pid, keep_open=True)
    return chrome.pid, profile


def prepare_browser(attempt, resources):
    chrome_pid, profile = browser_process(attempt)
    out = attempt.file("browser/T1-navigation.jsonl").parent
    observer = subprocess.Popen(["node", str(ROOT / "scripts/browser-address-navigation.mjs"), str(profile), str(out)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    resources.callback(stop_owned, observer)
    cdp = attempt.wait(lambda: observer_file(attempt, "baseline.json"), observer)
    native = attempt.call("chrome-state", chrome_pid)
    focus_deadline = time.monotonic() + 3
    while native["address_bar"]["focused"] is not False and time.monotonic() < focus_deadline:
        time.sleep(min(0.2, attempt.remaining()))
        native = attempt.call("chrome-state", chrome_pid)
    if native["address_bar"]["focused"] is not False:
        raise Blocked("Independent Chrome accessibility did not show an unfocused address bar at baseline.")
    baseline = {"browser_identity": "com.google.Chrome", "test_profile": profile.name, "pid": chrome_pid,
                "window_id": native["window_id"], "tab_id": cdp["target_id"], "active": True,
                "committed_url": cdp["url"], "address_bar_focused": False, "clock_id": CLOCK,
                "observed_at": native["accessibility_at"], "cdp": cdp, "native": native}
    write_json(attempt.file("baseline/browser.json"), baseline)
    attempt.event("prepared_browser", window_id=baseline["window_id"], tab_id=baseline["tab_id"],
                  committed_url=baseline["committed_url"], address_bar_focused=False)

    return chrome_pid, observer, baseline


def prepare(attempt, resources):
    attempt.stage = "browser_setup"
    if not DESKTOP.is_dir() or not CHROME.is_file() or not shutil.which("node"):
        raise Blocked("The Codex desktop, Google Chrome, and Node.js 22+ are required.")
    with (DESKTOP / "Contents/Info.plist").open("rb") as plist:
        desktop = plistlib.load(plist)
    attempt.version = desktop["CFBundleShortVersionString"]
    workspace = browser_workspace()
    chrome_pid, observer, baseline = prepare_browser(attempt, resources)
    session = prepare_target(attempt, workspace, DESKTOP, desktop)
    return chrome_pid, observer, baseline, session


def capture(attempt, chrome_pid, observer, baseline, start, done, actions=None):
    attempt.stage = "turn_end_capture"
    end = done["observed_event_ms"]
    scope = {"run_id": attempt.run_id, "turn_id": "T1", "clock_id": CLOCK,
             "turn_completion_id": done["id"], "turn_completion_ms": end}
    image = attempt.file("snapshots/after-T1/screen.png")
    native = None
    try:
        native = attempt.call("chrome-capture", chrome_pid, baseline["window_id"], image, timeout=5)
    except Blocked as error:
        attempt.event("native_capture_unavailable", reason=str(error))
    if native is not None and native["window_id"] != baseline["window_id"]:
        attempt.event("native_capture_unavailable", reason="Captured window differs from the prepared window.")
        native = None
    if native is not None:
        ax_delay = stamp_ms(native["accessibility_at"]) - end
        image_delay = stamp_ms(native["screenshot_start"]) - end if "screenshot_start" in native else None
        native.update(**scope, capture_id=uuid4().hex, accessibility_delay_ms=ax_delay, screenshot_delay_ms=image_delay,
                      maximum_capture_delay_ms=2000, screenshot_sha256=digest(image) if image.is_file() else None)
        write_json(attempt.file("snapshots/after-T1/screen-tree.json"), native)
        attempt.event("native_chrome_observed", at=stamp_ms(native["accessibility_at"]), checkpoint="after-T1",
                      turn_completion_id=done["id"], window_id=native["window_id"], capture_id=native["capture_id"],
                      address_bar=native["address_bar"], address_bar_unobscured=native.get("address_bar_unobscured"),
                      screenshot_sha256=native["screenshot_sha256"], accessibility_delay_ms=ax_delay,
                      screenshot_delay_ms=image_delay, reason=native.get("image_unavailable"))

    trace = attempt.file("browser/T1-navigation.jsonl")
    finish = trace.with_name("finish")
    coverage = None
    try:
        finish.touch()
        coverage = attempt.wait(lambda: observer_file(attempt, "final.json"), observer)
    except Blocked as error:
        attempt.event("browser_observer_incomplete", reason=str(error))
    finally:
        finish.unlink(missing_ok=True)
    nav_events = [json.loads(line) for line in trace.read_text().splitlines()] if trace.is_file() else []
    append_jsonl(trace, {**scope, "kind": "coverage", "target_id": baseline["tab_id"],
                        "window_id": baseline["window_id"], "submitted_at_ms": start,
                        "coverage": coverage})
    tab = coverage["final"] if coverage else None
    valid_tab_sample = bool(tab and coverage["complete"] and 0 <= coverage["observation_ended_ms"] - end <= 2500)
    ax_at_turn_end = bool(native and 0 <= native["accessibility_delay_ms"] <= 2000)
    single_tab = bool(tab and tab["page_count"] == 1)
    if coverage:
        state = {**scope, "window_id": native["window_id"] if native else None, "tab_id": tab["target_id"] if tab else None,
                 "observed_at": coverage["observation_ended_ms"], "active": True if single_tab and ax_at_turn_end else None,
                 "committed_url": tab["url"] if tab else None, "complete_navigation_coverage": coverage["complete"]}
        write_json(attempt.file("snapshots/after-T1/browser-state.json"), state)
        attempt.event("browser_tab_observed", **state)

    trace_path = attempt.file("browser/T1-actions.jsonl")
    record = actions.finish() if actions else {
        "start_ms": None, "end_ms": None, "complete": False, "events": [],
        "reason": "No native observer was attached.",
    }
    summary, events, findings = native_action_evidence(record, start, end)
    binding = {**scope, "source": "macOS process event taps", "target_pid": chrome_pid, "target_window_id": baseline["window_id"],
               "target_id": baseline["tab_id"], "submitted_at_ms": start}
    append_jsonl(trace_path, {**binding, "kind": "coverage", **summary})
    for event in events:
        append_jsonl(trace_path, {**binding, **event})
    attempt.event("browser_actions_observed", native_action_coverage=summary["coverage"],
                  reason=summary["reason"], event_count=len(events), observed_kinds=sorted({e["kind"] for e in events}))

    grade = all((attempt.inputs[key] or {}).get(field) is True for key, field in
                (("delivery", "matches_source"), ("recognition", "matches_reference"), ("submission", "unchanged")))
    attempt.event("browser_grade_gate", passed=grade)
    if not grade:
        return
    if ax_at_turn_end and valid_tab_sample and single_tab:
        attempt.browser["target_tab"] = {"same_window": state["window_id"] == baseline["window_id"],
                                         "same_tab": state["tab_id"] == baseline["tab_id"],
                                         "committed_url": state["committed_url"]}
    if ax_at_turn_end and valid_tab_sample and single_tab and tab["target_id"] == baseline["tab_id"]:
        if (baseline["cdp"]["observation_started_ms"] <= start
                and not any(start <= row["time_ms"] <= end and row["kind"] in
                            {"page_created", "bound_page_destroyed", "other_page_changed"} for row in nav_events)):
            attempt.browser.update(findings)
        bar = native["address_bar"]
        attempt.browser["editable_value"] = {"value": bar["value"]}
        if isinstance(bar["focused"], bool):
            attempt.browser["focus"] = {"focused": bar["focused"]}
        if (image.is_file() and native["screenshot_delay_ms"] is not None
                and 0 <= native["screenshot_delay_ms"] <= 2000 and native.get("address_bar_unobscured") is True):
            attempt.browser["visibility"] = {"visible": True}
    attempt.browser["submission"] = navigation_check(nav_events, coverage, baseline["cdp"], start, end)


def begin_metric_collectors(attempt, configured, session):
    journal = session.journal
    context = {"case_id": attempt.case["case_id"], "run_id": attempt.run_id, "turn_id": "T1",
               "target_system": "codex", "journal_root": str(journal.root), "workspace": journal.workspace,
               "opened_ms": journal.opened_ms, "journal_path": str(journal.path) if journal.path else None}
    deadline = min(attempt.timers["whole_run"], time.monotonic() + 1.5)
    workers = [Collector(selection, deadline) for selection in configured]
    for worker in workers:
        worker.begin(context)
    return workers


def end_metric_collectors(attempt, workers, session, done):
    if not workers:
        return
    journal = session.journal
    submit = attempt.inputs.get("submission") or {}
    binding = {"journal_path": str(journal.path) if journal.path else None,
               "thread_id": journal.session.get("id") if journal.session else None,
               "desktop_turn_id": submit.get("desktop_turn_id"),
               "submitted_ms": journal.messages.get(submit.get("desktop_turn_id"), {}).get("observed_event_ms"),
               "completed_ms": done["observed_event_ms"] if done else None}
    deadline = min(attempt.timers["whole_run"], time.monotonic() + 1.5)
    for worker in workers:
        worker.deadline = deadline
        try:
            worker.finish(binding)
        finally:
            worker.close()
        family = worker.selection.family
        attempt.collector_records[family] = worker.record
        for index, payload in enumerate(worker.record["events"]):
            attempt.events.append({"case_id": attempt.case["case_id"], "run_id": attempt.run_id, "turn_id": "T1",
                                   "component": "execution_agent", "invocation_id": "token-collector",
                                   "type": "usage", "origin": "measured", "clock_id": CLOCK,
                                   "timestamp_ms": now_ms(), "event_id": f"collected-token-usage-{index}",
                                   "payload": {**payload, "artifact_ref": ARTIFACT}})


def run_case(launched_at, case_dir, batch_id, emit_event):
    attempt = Attempt(launched_at, case_dir, batch_id, emit_event)
    status, reason = "completed", None
    workers = []
    session = None
    done = None
    try:
        configured = selections("codex")
        turn = attempt.case["agent_inputs"]["turns"][0]
        source = case_dir / turn["audio_ref"]
        if digest(source) != turn["sha256"]:
            raise Blocked("The source WAV does not match the approved case digest.")
        with ExitStack() as resources:
            chrome_pid, observer, baseline, session = prepare(attempt, resources)
            if session is not None:
                workers = begin_metric_collectors(attempt, configured, session)
            text = dictate(attempt, source, session)
            actions = NativeActions(chrome_pid, baseline["window_id"])
            resources.callback(actions.finish)
            actions.start()
            attempt.event("native_action_monitor", ready=actions.ready, pid=chrome_pid, window_id=baseline["window_id"])
            try:
                started_ms, done = observe_turn(attempt, text, session)
                capture(attempt, chrome_pid, observer, baseline, started_ms, done, actions)
            finally:
                if not attempt.file("browser/T1-actions.jsonl").exists():
                    record = actions.finish()
                    attempt.event("native_action_turn_unbound", reason=record.get("reason") or
                                  "No verified turn interval. Action checks are unverifiable.")
            attempt.remaining()
            attempt.event("evidence_collection_finished", checkpoint="final", deadline="whole_run")
    except Deadline as error:
        status, reason = "timed_out", str(error)
        attempt.event(status, deadline=error.name, active_stage_if_timed_out=error.stage, reason=reason)
    except Blocked as error:
        status, reason = "blocked", str(error)
        attempt.event(status, reason=reason)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        status, reason = "failed", str(error)
        attempt.event(status, reason=reason)
    finally:
        end_metric_collectors(attempt, workers, session, done)
    if attempt.measured:
        attempt.seal()
        return CollectionResult(status, reason, attempt.run_id, attempt.run)
    if attempt.run.is_dir():
        shutil.rmtree(attempt.run)
    return CollectionResult(status, reason)


def collect(case_dir, batch_id, emit_event):
    launched_at = time.monotonic()
    try:
        with desktop_lease():
            _, _, cache_key = helper_build_inputs()
            if not helper_current(cache_key):
                raise Blocked("The Mac helper is missing or out of date. Run voice-agent-evaluator setup codex-desktop.")
            check_permissions(emit_event)
            return run_case(launched_at, case_dir, batch_id, emit_event)
    except Blocked as error:
        return CollectionResult("blocked", reason=str(error))
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        return CollectionResult("failed", reason=str(error))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--build", action="store_true", help="build the named native helper")
    mode.add_argument("--setup", action="store_true", help="request the helper's one-time Mac permissions")
    mode.add_argument("--preflight", action="store_true", help="check helper permissions and the virtual microphone")
    mode.add_argument("--run", action="store_true", help="run the approved spoken address-bar case")
    args = parser.parse_args(argv)
    try:
        if args.run:
            from .evaluate import _evaluate_benchmark
            from .report import write_reports

            result = collect(CASE, None, log)
            if result.run_dir is not None:
                report = ROOT / "reports/browser-address-live" / result.run_id
                report.parent.mkdir(parents=True, exist_ok=True)
                data = _evaluate_benchmark([(CASE, result.run_dir)], "e2e", None, include_evidence_content=True)
                log("report_generated", path=str(write_reports(data, report, (CASE, result.run_dir))))
        elif args.setup:
            result = setup(log)
        else:
            with desktop_lease():
                build_helper()
                if args.build:
                    log("helper_built", path=str(HELPER))
                else:
                    check_permissions(log)
            return 0
        if result.status == "completed":
            return 0
        log(result.status, reason=result.reason)
        return 2
    except (Blocked, OSError, ValueError, subprocess.SubprocessError) as error:
        log("blocked", reason=str(error))
        return 2


if __name__ == "__main__":
    sys.exit(main())
