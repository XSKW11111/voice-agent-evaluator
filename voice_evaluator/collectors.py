"""Run operator-selected observation plugins outside the evaluator process."""

from dataclasses import dataclass
import importlib.metadata
import json
import math
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time


ENTRY_POINTS = "voice_agent_evaluator.metric_collectors"
SETTING = "VOICE_AGENT_EVALUATOR_METRIC_COLLECTORS"
ARTIFACT = "evidence/metrics/collectors.json"
MAX_MESSAGE = 1024 * 1024


@dataclass(frozen=True)
class Selection:
    family: str
    mode: str
    kind: str = ""
    version: int = 1
    parameters: dict = None
    timeout: float = 1.0


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate metric collector configuration key {key!r}.")
        result[key] = value
    return result


def selections(system):
    raw = os.environ.get(SETTING)
    if raw is None:
        config = {"codex": {"token_usage": {"mode": "optional", "kind": "desktop_session"}}}
    else:
        config = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(config, dict):
        raise ValueError("Collector configuration must map tested systems to collector families.")
    families = config.get(system, {})
    if not isinstance(families, dict) or len(families) > 16:
        raise ValueError("Each system must map at most 16 metric families to collector bindings.")
    result = []
    for family, values in families.items():
        if not family or not isinstance(values, dict):
            raise ValueError("Each metric family requires one collector object.")
        mode = values.get("mode")
        if mode == "disabled":
            if set(values) != {"mode"}:
                raise ValueError(f"A disabled {family} collector accepts only its mode.")
            result.append(Selection(family, mode))
            continue
        kind = values.get("kind")
        version = values.get("version", 1)
        parameters = values.get("parameters", {})
        timeout = values.get("timeout_seconds", 1.0)
        if (mode not in ("optional", "required") or not isinstance(kind, str) or not kind
                or type(version) is not int or version != 1 or not isinstance(parameters, dict)
                or type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 5
                or set(values) - {"mode", "kind", "version", "parameters", "timeout_seconds"}):
            raise ValueError(f"Invalid collector binding for {family!r}.")
        json.dumps(parameters, allow_nan=False)
        result.append(Selection(family, mode, kind, version, parameters, timeout))
    return tuple(result)


def load(kind):
    matches = [(entry, distribution.version)
               for distribution in importlib.metadata.distributions()
               for entry in distribution.entry_points
               if entry.group == ENTRY_POINTS and entry.name == kind]
    if kind == "desktop_session":
        if matches:
            raise ValueError("An installed entry point duplicates the built-in collector name.")
        from .codex_token_collector import DesktopTokens
        return DesktopTokens(), DesktopTokens.revision
    if len(matches) != 1:
        raise ValueError("Collector name must match exactly one installed entry point.")
    entry, version = matches[0]
    return entry.load()(), version


def _encode(value):
    data = json.dumps(value, allow_nan=False, separators=(",", ":")).encode()
    if len(data) >= MAX_MESSAGE:
        raise ValueError("Collector message exceeds the size limit.")
    return data + b"\n"


def _response(stream, deadline):
    data = bytearray()
    while len(data) < MAX_MESSAGE:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        stream.settimeout(remaining)
        chunk = stream.recv(min(65536, MAX_MESSAGE - len(data)))
        if not chunk:
            raise EOFError
        data.extend(chunk)
        if data.endswith(b"\n"):
            value = json.loads(data)
            _encode(value)
            if not isinstance(value, dict):
                raise ValueError("Malformed collector response.")
            return value
    raise ValueError("Collector response exceeds the size limit.")


def usage_event(payload):
    if not isinstance(payload, dict):
        raise ValueError("Invalid usage observation.")
    plain = ("provider", "model", "unit", "request_id")
    if any(not isinstance(payload.get(key), str) or not payload[key].strip() for key in plain):
        raise ValueError("Usage observation has no provider request identity.")
    amounts = payload.get("amounts")
    if (not isinstance(amounts, dict) or not amounts or not all(
            key and type(value) is int and value >= 0 for key, value in amounts.items())
            or type(payload.get("is_final")) is not bool or payload["unit"] != "tokens"):
        raise ValueError("Usage observation has invalid amounts.")
    scope = payload.get("inclusion_scope")
    covered = payload.get("coverage_requests")
    if scope == "exclusive" and (covered is None or covered == [payload["request_id"]]):
        covered = [payload["request_id"]]
    elif not (scope == "inclusive" and isinstance(covered, list) and covered
              and all(isinstance(key, str) and key.strip() for key in covered)
              and len(set(covered)) == len(covered)):
        raise ValueError("Usage observation has an ambiguous inclusion scope.")
    return {**{key: payload[key] for key in plain}, "amounts": amounts,
            "is_final": payload["is_final"], "inclusion_scope": scope, "coverage_requests": covered}


def _usable_collection(value, family):
    if not isinstance(value, dict):
        raise ValueError("Malformed collection.")
    coverage = value.get("coverage")
    observations = value.get("observations", {})
    evidence = value.get("evidence", [])
    reason = value.get("reason")
    events = value.get("events", [])
    if (coverage not in ("complete", "partial", "unavailable") or not isinstance(observations, dict)
            or not isinstance(evidence, list) or not all(isinstance(row, dict) for row in evidence)
            or not isinstance(events, list) or (reason is not None and not isinstance(reason, str))
            or (coverage != "complete" and not reason)
            or (family != "token_usage" and events)):
        raise ValueError("Malformed collection data.")
    if family == "token_usage" and coverage == "complete" and not events:
        raise ValueError("Complete token coverage requires provider request observations.")
    return {"coverage": coverage, "observations": observations, "evidence": evidence, "reason": reason,
            "events": [usage_event(payload) for payload in events]}


class Collector:
    def __init__(self, selection, whole_run_deadline):
        self.selection = selection
        self.deadline = whole_run_deadline
        self.process = None
        self.stream = None
        self.begun = False
        self.record = {
            "mode": selection.mode, "kind": selection.kind or None, "version": selection.version,
            "package_version": None, "coverage": "unavailable", "reason": None,
            "observations": {}, "evidence": [], "diagnostics": [], "events": [],
        }

    def _failure(self, phase, error):
        reason = ("Collector exceeded its phase deadline." if isinstance(error, TimeoutError) else
                  "Collector worker exited without a response." if isinstance(error, (EOFError, BrokenPipeError)) else
                  "Collector returned an invalid result or could not run.")
        self.record["diagnostics"].append({"phase": phase, "reason": reason})
        if phase != "close":
            self.record["reason"] = reason

    def _exchange(self, phase, **kwargs):
        deadline = min(self.deadline, time.monotonic() + self.selection.timeout)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        self.stream.settimeout(remaining)
        self.stream.sendall(_encode({"phase": phase, **kwargs}))
        response = _response(self.stream, deadline)
        if response.get("ok") is not True:
            raise ValueError("The plugin failed during the requested phase.")
        return response

    def begin(self, context):
        if self.selection.mode == "disabled":
            return
        if time.monotonic() >= self.deadline:
            self._failure("begin", TimeoutError())
            return
        try:
            self.stream, child = socket.socketpair()
            try:
                self.process = subprocess.Popen(
                    [sys.executable, "-m", "voice_evaluator.collector_worker", str(child.fileno())],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    pass_fds=(child.fileno(),), start_new_session=True,
                    cwd=Path(__file__).resolve().parents[1],
                )
            finally:
                child.close()
            response = self._exchange("begin", kind=self.selection.kind, version=self.selection.version,
                                      context=context, parameters=self.selection.parameters)
            version = response.get("package_version")
            if version is not None and not isinstance(version, str):
                raise ValueError("Collector returned an invalid package version.")
            self.record["package_version"] = version
            self.begun = True
        except (OSError, ValueError, EOFError) as error:
            self._failure("begin", error)
            self.stop()

    def observe(self, checkpoint):
        if not self.begun:
            return None
        try:
            return self._exchange("observe", checkpoint=checkpoint).get("observation")
        except (OSError, ValueError, EOFError) as error:
            self._failure("observe", error)
            self.stop()
            self.begun = False
            return None

    def finish(self, binding):
        if not self.begun:
            return
        try:
            response = self._exchange("finish", binding=binding)
            self.record.update(_usable_collection(response.get("collection"), self.selection.family))
        except (OSError, ValueError, EOFError) as error:
            self._failure("finish", error)
            self.stop()

    def close(self):
        if self.begun and self.process is not None:
            try:
                self._exchange("close")
            except (OSError, ValueError, EOFError) as error:
                self._failure("close", error)
        self.stop()

    def stop(self):
        if self.stream is not None:
            self.stream.close()
            self.stream = None
        if self.process is None:
            return
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            self.process.wait(timeout=0.15)
        except subprocess.TimeoutExpired:
            self._failure("close", TimeoutError())
        self.process = None
