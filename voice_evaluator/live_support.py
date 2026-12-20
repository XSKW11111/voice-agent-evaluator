"""Shared live collection errors, clock and evidence file operations."""

from hashlib import sha256
import json
import time
from uuid import uuid4


class Blocked(Exception):
    pass


class Deadline(Blocked):
    def __init__(self, name, stage):
        super().__init__(f"{name} expired during {stage}.")
        self.name = name
        self.stage = stage


def now_ms():
    return time.time_ns() / 1_000_000


def write_json(path, record):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}-{uuid4().hex}")
    try:
        temporary.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()
