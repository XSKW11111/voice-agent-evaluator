"""Read minimal token counter evidence from one bound Codex Desktop journal."""

from datetime import datetime
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import stat


MAX_JOURNAL_BYTES = 32 * 1024 * 1024
COUNTERS = {
    "input_tokens": "input",
    "cached_input_tokens": "cached_input",
    "cache_write_input_tokens": "cache_write_input",
    "output_tokens": "output",
    "reasoning_output_tokens": "reasoning_output",
    "total_tokens": "total",
}


def _milliseconds(value):
    date = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if date.tzinfo is None:
        raise ValueError("Missing journal timestamp timezone.")
    return round(date.timestamp() * 1000)


def _counter(payload):
    info = payload.get("info")
    raw = info.get("total_token_usage") if isinstance(info, dict) else None
    if raw is None:
        return None
    if not isinstance(raw, dict) or any(type(raw[key]) is not int or raw[key] < 0 for key in COUNTERS if key in raw):
        raise ValueError("Malformed journal token counters.")
    values = {name: raw[key] for key, name in COUNTERS.items() if key in raw}
    if (not {"input", "output", "total"} <= values.keys()
            or values["total"] != values["input"] + values["output"]
            or values.get("cached_input", 0) > values["input"]
            or values.get("reasoning_output", 0) > values["output"]):
        raise ValueError("Journal token counters have incompatible categories.")
    return values


def _read(root, value):
    root = Path(root).resolve(strict=True)
    path = Path(value)
    relative = path.relative_to(root)
    if (len(relative.parts) != 4 or ".." in relative.parts or path.resolve(strict=True) != path
            or not path.name.startswith("rollout-") or path.suffix != ".jsonl"):
        raise ValueError("The journal falls outside the designated session directory.")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_JOURNAL_BYTES:
            raise ValueError("Journal is not a bounded regular file.")
        data = stream.read(info.st_size)
    return data, (info.st_dev, info.st_ino)


def _unavailable(reason, evidence=()):
    return {"coverage": "unavailable", "reason": reason, "evidence": list(evidence)}


class DesktopTokens:
    interface_version = 1
    revision = "1"

    def begin(self, context, parameters):
        if parameters:
            raise ValueError("The built-in collector accepts no operator-supplied paths.")
        handle = {"context": context, "baseline_prefix": None}
        if context.get("journal_path"):
            data, identity = _read(context["journal_root"], context["journal_path"])
            handle["baseline_prefix"] = (len(data), sha256(data).hexdigest(), identity)
        return handle

    def finish(self, handle, binding):
        context = handle["context"]
        if not all(binding.get(key) for key in ("journal_path", "thread_id", "desktop_turn_id",
                                                "submitted_ms", "completed_ms")):
            return _unavailable("The runner did not bind a completed Codex turn.")
        try:
            data, identity = _read(context["journal_root"], binding["journal_path"])
            if handle["baseline_prefix"] is not None:
                size, digest, observed_identity = handle["baseline_prefix"]
                if (context["journal_path"] != binding["journal_path"] or identity != observed_identity
                        or size > len(data) or sha256(data[:size]).hexdigest() != digest):
                    return _unavailable("Journal changed identity or lost its pre-input prefix.")
            return _replay(data, context, binding)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return _unavailable("The bound journal could not be read or its records were invalid.")

    def close(self, handle):
        pass


def _replay(data, context, binding):
    stream = BytesIO(data)
    header = stream.readline()
    if not header.endswith(b"\n"):
        return _unavailable("The bound journal has no complete session header.")
    meta = json.loads(header)
    thread = binding["thread_id"]
    turn = binding["desktop_turn_id"]
    payload = meta["payload"]
    if (meta["type"] != "session_meta" or payload.get("id") != thread
            or payload.get("cwd") != context["workspace"]):
        return _unavailable("Journal identity differs from the run binding.")

    baseline = None
    final = None
    active = None
    started = completed = prior_turn = False
    journal_time = _milliseconds(meta["timestamp"])
    created_at = _milliseconds(payload.get("timestamp") or meta["timestamp"])
    fresh = min(created_at, journal_time) >= context["opened_ms"]
    forked = bool(payload.get("forked_from_id"))
    for number, line in enumerate(stream, 2):
        if not line.endswith(b"\n"):
            break
        row = json.loads(line)
        if row.get("type") != "event_msg":
            continue
        payload = row["payload"]
        if payload.get("thread_id", thread) != thread:
            continue
        kind = payload.get("type")
        row_turn = payload.get("turn_id")
        if kind == "task_started":
            if not row_turn or active is not None or (row_turn == turn and started):
                return _unavailable("Overlapping or repeated journal turns make attribution ambiguous.")
            active = row_turn
            if row_turn == turn:
                started_at = _milliseconds(row["timestamp"])
                if not context["opened_ms"] <= started_at <= binding["submitted_ms"]:
                    return _unavailable("Journal start falls outside the input binding.")
                # An empty chat can be allocated before the journal records its first turn.
                fresh = fresh or (number == 2 and journal_time >= context["opened_ms"])
                started = True
            else:
                prior_turn = True
        elif kind in ("task_complete", "turn_aborted") and active is not None and row_turn == active:
            if kind == "task_complete" and payload.get("root_turn_id", row_turn) != row_turn:
                continue
            active = None
            if row_turn == turn:
                completed = (kind == "task_complete"
                             and abs(_milliseconds(row["timestamp"]) - binding["completed_ms"]) < 2)
                break
        elif kind == "token_count":
            values = _counter(payload)
            if values is None:
                continue
            stamp = _milliseconds(row["timestamp"])
            sample = {"line": number, "at_ms": stamp, "counters": values}
            if not started:
                baseline = sample
            elif (active != turn or row_turn not in (None, turn)
                  or not started_at <= stamp <= binding["completed_ms"]):
                return _unavailable("Journal token sample does not belong to the bound turn.")
            else:
                previous = final or baseline
                if previous is not None and any(values.get(key, -1) < count for key, count in previous["counters"].items()):
                    return _unavailable("A cumulative journal counter reset in the bound turn.", [previous, sample])
                final = sample

    if not (started and completed and final):
        return _unavailable("The journal has no final token sample within the bound turn.")
    if baseline is None:
        if not fresh or forked or prior_turn:
            return _unavailable("A prior thread counter is needed to establish the turn delta.", [final])
        baseline = {"at_ms": journal_time, "counters": dict.fromkeys(final["counters"], 0), "basis": "fresh_session"}
    if baseline["counters"].keys() != final["counters"].keys():
        return _unavailable("The journal changed counter categories during the turn.", [baseline, final])
    delta = {key: amount - baseline["counters"][key] for key, amount in final["counters"].items()}
    if delta.get("cached_input", 0) > delta["input"] or delta.get("reasoning_output", 0) > delta["output"]:
        return _unavailable("The turn delta has inconsistent token subsets.", [baseline, final])
    return {"coverage": "partial",
            "reason": "Desktop thread counters do not establish complete per-request or child coverage.",
            "observations": {"turn_delta": delta},
            "evidence": [{"thread_id": thread, "desktop_turn_id": turn,
                          "submitted_ms": binding["submitted_ms"], "completed_ms": binding["completed_ms"],
                          "baseline": baseline, "final": final}]}
