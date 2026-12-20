"""Local client for the single Mac Live Helper app."""

import json
from pathlib import Path
import subprocess
import tempfile
import time

from .live_support import Blocked, now_ms, read_json


ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache/browser-address-live"
NAME = "Voice Agent Evaluator Live Helper"
APP = ROOT / NAME / (NAME + ".app")


def bundled_controls():
    from .desktop_selectors import CHROME_LABELS
    scripts = ROOT / "scripts"
    sensor = (ROOT / "voice_evaluator/native_actions.py").read_text()
    sensor = sensor.replace("from .desktop_selectors import CHROME_LABELS", f"CHROME_LABELS = {sorted(CHROME_LABELS)!r}")
    sensor = sensor.replace("from .live_support import now_ms", "def now_ms(): return time.time_ns() / 1_000_000")
    body = "\n".join((sensor, (ROOT / "voice_evaluator/dictation_click.py").read_text(),
                     (scripts / "evaluator-controls.py").read_text()))
    compile(body, "controls.py", "exec")
    return body.encode()


def native_helper(action, *args, timeout=8):
    with tempfile.TemporaryDirectory(prefix="helper-call-", dir=CACHE) as directory:
        result = Path(directory) / "result.json"
        command = ["/usr/bin/open", "-g", "-n", "-W", "-a", str(APP), "--args", action, str(result)]
        try:
            launched = subprocess.run(command + [str(arg) for arg in args], capture_output=True,
                                      text=True, timeout=timeout)
        except subprocess.TimeoutExpired as error:
            raise Blocked(f"The Mac helper did not finish {action} within its deadline.") from error
        if not result.is_file():
            detail = launched.stderr.strip() or f"open exit {launched.returncode}"
            raise Blocked(f"The Mac helper returned no result for {action}. {detail}")
        reply = read_json(result)
        if not reply["ok"]:
            raise Blocked(reply["error"])
        return reply["observation"]


def command(mode, directory, *args):
    if not APP.is_dir():
        raise Blocked("Run voice-agent-evaluator setup codex-desktop to install Voice Agent Evaluator Live Helper.")
    return ["/usr/bin/open", "-g", "-n", "-W", "-a", str(APP), "--args", mode, str(directory), *map(str, args)]


def result(directory):
    file = directory / "result.json"
    if not file.is_file():
        raise Blocked("Voice Agent Evaluator Live Helper returned no result.")
    data = json.loads(file.read_text())
    if "error" in data:
        raise Blocked(data["error"])
    return data


def control(mode, *args):
    with tempfile.TemporaryDirectory(prefix="controls-", dir=CACHE) as temp:
        directory = Path(temp)
        try:
            subprocess.run(command(mode, directory, *args), check=True, timeout=5, capture_output=True)
        except subprocess.SubprocessError as error:
            raise Blocked(f"Voice Agent Evaluator Live Helper could not complete {mode}.") from error
        return result(directory)


def native_click_available():
    permissions = native_helper("permissions")
    return permissions["accessibility"] and permissions["posting"]


def click_dictate(pid, bounds, label):
    control("click", pid, label.decode(), bounds["x"], bounds["y"], bounds["width"], bounds["height"], now_ms() + 2500)


class NativeActions:
    def __init__(self, pid, window_id):
        self.target = pid, window_id
        self.ready = False
        self.temp = self.process = self.report = None

    def start(self):
        self.temp = tempfile.TemporaryDirectory(prefix="controls-", dir=CACHE)
        self.directory = Path(self.temp.name)
        self.process = subprocess.Popen(command("monitor", self.directory, *self.target))
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and self.process.poll() is None:
            path = self.directory / "ready.json"
            if path.is_file():
                try:
                    self.ready = json.loads(path.read_text())["ready"]
                    return
                except json.JSONDecodeError:
                    pass
            time.sleep(.025)

    def finish(self):
        if self.report is None:
            try:
                if self.process is None:
                    raise Blocked("Native monitor did not start.")
                (self.directory / "stop").touch()
                self.process.wait(timeout=2)
                self.report = result(self.directory)
            except (Blocked, OSError, ValueError, subprocess.TimeoutExpired) as error:
                self.report = dict(start_ms=None, end_ms=None, events=[], complete=False, reason=str(error))
            finally:
                if self.temp:
                    self.temp.cleanup()
        return self.report
