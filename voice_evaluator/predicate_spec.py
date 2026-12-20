from dataclasses import dataclass, field
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any, Mapping, Optional, Tuple

from .model import freeze


COLLECTION_PURPOSES = ("voice_agent_evaluator_benchmark", "evaluator_validation")
SOURCE_REFERENCE = "expectations/source-reference.json"


def relative_path(value):
    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
        raise ValueError("expected a relative POSIX evidence path")
    path = PurePosixPath(value)
    if path.is_absolute() or not path.parts or ".." in path.parts or path.as_posix() != value:
        raise ValueError("evidence path must be normalized and stay inside its declared root")
    return value


@dataclass(frozen=True)
class Selector:
    path: str
    checkpoint: Optional[str] = None
    match: Mapping[str, Any] = field(default_factory=dict)
    json_path: Tuple[Any, ...] = ()
    follow_artifact: bool = False


@dataclass(frozen=True)
class Predicate:
    kind: str
    actual: Optional[Selector] = None
    reference: Optional[Selector] = None
    fields: Any = None
    contains: Mapping[str, Any] = field(default_factory=dict)
    datetime_fields: Tuple[str, ...] = ()
    sources: Tuple[Selector, ...] = ()
    turn_id: Optional[str] = None
    phase: Optional[str] = None

    def selectors(self):
        return tuple(selector for selector in (self.actual, self.reference) if selector is not None) + self.sources


def _object(value, name):
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be an object")
    return value


def _keys(value, allowed, name):
    unexpected = set(value) - allowed
    if unexpected:
        raise ValueError(f"unsupported {name} field {sorted(unexpected)[0]!r}")


def _names(value, name, *, empty=False):
    if not isinstance(value, tuple) or (not value and not empty) or (
        not all(isinstance(item, str) and item for item in value)
    ) or len(set(value)) != len(value):
        raise ValueError(f"{name} must contain distinct nonempty field names")
    return value


def aware_instant(value):
    if not isinstance(value, str):
        raise ValueError("expected a timezone-aware ISO-8601 datetime")
    instant = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    if instant.utcoffset() is None:
        raise ValueError("expected a timezone-aware ISO-8601 datetime")
    return instant


def _selector(value, checkpoint, checkpoints, *, follow=False):
    value = _object(value, "selector")
    _keys(value, {"path", "checkpoint", "match", "json_path", "follow_artifact"}, "selector")
    path = relative_path(value.get("path"))
    if "checkpoint" in value:
        if checkpoint is not None or value["checkpoint"] not in checkpoints:
            raise ValueError("reference declares an invalid or unexpected checkpoint")
        checkpoint = value["checkpoint"]
    if checkpoint is None and not (
        path == SOURCE_REFERENCE or path.startswith(("initial-state/", "agent-inputs/"))
    ):
        raise ValueError("case evidence selector must name supplied input, initial state or source-reference.json")
    match = _object(value.get("match", {}), "record match")
    json_path = value.get("json_path", ())
    if not isinstance(json_path, tuple) or not all(
        (type(segment) is int and segment >= 0) or (isinstance(segment, str) and segment)
        for segment in json_path
    ):
        raise ValueError("json_path entries must be object keys or nonnegative array indexes")
    artifact = value.get("follow_artifact", False)
    if type(artifact) is not bool or (artifact and (not follow or checkpoint is None or not json_path)):
        raise ValueError("follow_artifact requires a run selector and a JSON path to the artifact reference")
    return Selector(path, checkpoint, freeze(dict(match)), json_path, artifact)


def _actual(row, checkpoint, checkpoints, **kwargs):
    return _selector(row.get("actual"), checkpoint, checkpoints, **kwargs)


def _structured_fields(row, checkpoint, checkpoints):
    _keys(row, {"kind", "actual", "fields", "contains", "datetime_fields"}, "snapshot_fields")
    fields = _object(row.get("fields", {}), "fields")
    contains = _object(row.get("contains", {}), "contains")
    if not fields and not contains:
        raise ValueError("snapshot_fields must check at least one value")
    if not all(isinstance(items, tuple) and items for items in contains.values()):
        raise ValueError("contains values must be nonempty JSON arrays")
    dates = _names(row.get("datetime_fields", ()), "datetime_fields", empty=True)
    for field_name in dates:
        if field_name not in fields:
            raise ValueError("datetime_fields must name a field with an expected value")
        aware_instant(fields[field_name])
    return Predicate(
        "snapshot_fields", _actual(row, checkpoint, checkpoints),
        fields=freeze(dict(fields)), contains=freeze(dict(contains)), datetime_fields=dates,
    )


def _preserved_fields(row, checkpoint, checkpoints):
    _keys(row, {"kind", "actual", "reference", "fields", "datetime_fields"}, "snapshot_preserves_fields")
    fields = _names(row.get("fields"), "fields")
    dates = _names(row.get("datetime_fields", ()), "datetime_fields", empty=True)
    if not set(dates).issubset(fields):
        raise ValueError("datetime_fields must be a subset of preserved fields")
    reference = _selector(row.get("reference"), None, checkpoints)
    _prior_reference(reference, checkpoint, checkpoints)
    return Predicate(
        "snapshot_preserves_fields", _actual(row, checkpoint, checkpoints), reference,
        fields, datetime_fields=dates,
    )


def _prior_reference(reference, checkpoint, checkpoints):
    if reference.checkpoint is not None and checkpoints.index(reference.checkpoint) >= checkpoints.index(checkpoint):
        raise ValueError("a run reference must select an earlier checkpoint")


def _byte_identity(row, checkpoint, checkpoints):
    _keys(row, {"kind", "actual", "reference"}, "artifact_bytes_equal")
    actual = _actual(row, checkpoint, checkpoints, follow=True)
    reference = _selector(row.get("reference"), None, checkpoints, follow=True)
    _prior_reference(reference, checkpoint, checkpoints)
    if any((selector.match or selector.json_path) and not selector.follow_artifact for selector in (actual, reference)):
        raise ValueError("byte comparison needs whole files or a selected artifact reference")
    return Predicate("artifact_bytes_equal", actual, reference)


def _sources(row, checkpoint, checkpoints):
    entries = row.get("sources")
    if not isinstance(entries, tuple) or not entries:
        raise ValueError("grounded content predicates need at least one source selector")
    sources = tuple(_selector(entry, None, checkpoints, follow=True) for entry in entries)
    for source in sources:
        _prior_reference(source, checkpoint, checkpoints)
    return sources


def _artifact_content(row, checkpoint, checkpoints):
    _keys(row, {"kind", "actual", "sources"}, "grounded_artifact_content")
    return Predicate(
        "grounded_artifact_content", _actual(row, checkpoint, checkpoints, follow=True),
        sources=_sources(row, checkpoint, checkpoints),
    )


def _spoken_content(row, checkpoint, checkpoints):
    _keys(row, {"kind", "turn_id", "phase", "sources"}, "grounded_spoken_content")
    turn, phase = row.get("turn_id"), row.get("phase", "final")
    if not isinstance(turn, str) or "after-" + turn not in checkpoints or phase not in ("final", "progress"):
        raise ValueError("spoken predicate needs a known turn and final or progress phase")
    if checkpoint != "final" and checkpoints.index("after-" + turn) > checkpoints.index(checkpoint):
        raise ValueError("spoken predicate cannot observe a turn after its checkpoint")
    return Predicate(
        "grounded_spoken_content", sources=_sources(row, checkpoint, checkpoints),
        turn_id=turn, phase=phase,
    )


_PARSERS = {
    "snapshot_fields": _structured_fields,
    "snapshot_preserves_fields": _preserved_fields,
    "artifact_bytes_equal": _byte_identity,
    "grounded_artifact_content": _artifact_content,
    "grounded_spoken_content": _spoken_content,
}


def parse_predicate(row, checkpoint, checkpoints):
    row = _object(row, "predicate")
    kind = row.get("kind")
    if not isinstance(kind, str) or kind not in _PARSERS:
        raise ValueError("unsupported schema-2 predicate kind")
    return _PARSERS[kind](row, checkpoint, checkpoints)
