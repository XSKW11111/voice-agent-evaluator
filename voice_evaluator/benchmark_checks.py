from dataclasses import dataclass, replace
from hashlib import sha256
from typing import Mapping, Optional

from .judge import canonical
from .model import Evidence, freeze
from .observations import event_evidence, evidence_pairs, out_transcripts
from .predicate_spec import aware_instant, relative_path
from .requirements import _check, _semantic, _state_boundary, _unknown
from .records import is_number, is_text


@dataclass(frozen=True)
class Selection:
    status: str
    reason: str
    evidence: Optional[Evidence] = None

    @property
    def value(self):
        return self.evidence.value if self.evidence is not None else None


def _equal(left, right):
    if isinstance(left, Mapping) and isinstance(right, Mapping):
        return left.keys() == right.keys() and all(_equal(left[key], right[key]) for key in left)
    if isinstance(left, tuple) and isinstance(right, tuple):
        return len(left) == len(right) and all(_equal(x, y) for x, y in zip(left, right))
    return (type(left) is type(right) or is_number(left) and is_number(right)) and left == right


def _manifest(record, **observation):
    if record.manifest_ref is not None:
        return Evidence(record.manifest_ref, freeze(observation), "application/json")
    return None


def state_file(record, checkpoint, filename):
    if checkpoint == "final":
        channel = "final_state"
        roots = ("evidence/snapshots/final", "results")
    else:
        channel = "checkpoints"
        roots = ("evidence/snapshots/" + checkpoint,)
        turn = checkpoint.removeprefix("after-")
        if record.channels.get("checkpoint_after_" + turn) in ("partial", "unavailable"):
            return Selection("unknown", f"checkpoint {checkpoint} is incomplete")
    if not record.complete(channel):
        return Selection("unknown", f"checkpoint {checkpoint} is incomplete")
    for root in roots:
        path = root + "/" + filename
        if any(
            source == "run" and (path == bad or path.startswith(bad + "/"))
            for source, bad in record.invalid_paths if isinstance(bad, str)
        ):
            return Selection("unknown", f"the sealed evidence for {filename} failed validation")
    for root in roots:
        evidence = record.artifact("run", root + "/" + filename)
        if evidence is not None:
            return Selection("present", "selected sealed checkpoint evidence", evidence)
    if any(root in record.run_directories for root in roots):
        return Selection(
            "absent", f"complete {checkpoint} collection lacks {filename}",
            _manifest(record, checkpoint=checkpoint, selected_resource=filename, known_absent=True),
        )
    return Selection("unknown", f"no verified {checkpoint} collection contains {filename}")


def _select(evidence, selector):
    value = evidence.value
    if selector.match:
        if isinstance(value, tuple) and all(isinstance(item, Mapping) for item in value):
            candidates = value
        elif isinstance(value, Mapping):
            candidates = (value,)
        else:
            return Selection("unknown", "record selector requires a JSON object or a collection of objects", evidence)
        matches = tuple(item for item in candidates if all(
            key in item and _equal(item[key], expected) for key, expected in selector.match.items()
        ))
        if not matches:
            return Selection("absent", "complete collection lacks the selected record", evidence)
        if len(matches) != 1:
            return Selection("unknown", "record selector matches multiple observations", evidence)
        value = matches[0]
    for segment in selector.json_path:
        if isinstance(value, Mapping) and isinstance(segment, str) and segment in value:
            value = value[segment]
        elif isinstance(value, tuple) and type(segment) is int and segment < len(value):
            value = value[segment]
        else:
            return Selection("absent", "complete selected record lacks the requested JSON value", evidence)
    if selector.match or selector.json_path:
        anchor = f"match fields={','.join(selector.match)}"
        if selector.json_path:
            anchor += ";json_path=" + "/".join(str(segment) for segment in selector.json_path)
        evidence = Evidence(replace(evidence.ref, selector=anchor), value, "application/json")
    return Selection("present", "selected evidence value", evidence)


def resolve_selector(record, selector):
    if selector.checkpoint is None:
        evidence = record.artifact("case", selector.path)
        if evidence is None:
            return Selection("unknown", f"case reference {selector.path} is unavailable")
    else:
        observation = state_file(record, selector.checkpoint, selector.path)
        if observation.status != "present":
            return observation
        evidence = observation.evidence
    selection = _select(evidence, selector)
    if selector.follow_artifact and selection.status == "present":
        try:
            path = relative_path(selection.value)
        except ValueError as exc:
            return Selection("unknown", f"selected artifact reference is invalid: {exc}", selection.evidence)
        artifact = state_file(record, selector.checkpoint, path)
        if artifact.status == "absent":
            return Selection("unknown", f"referenced artifact {path} is absent from its sealed checkpoint",
                             selection.evidence)
        return artifact
    return selection


def _evidence_failure(record, grader, requirement, selection, *, reference=False):
    if selection.status == "unknown" or reference:
        grader.issue(
            "benchmark_evidence_unavailable", f"{requirement.id}: {selection.reason}",
            "e2e.task_completion",
        )
        return _unknown(record, requirement, selection.reason, selection.evidence)
    return _check(
        requirement, False, selection.reason, selection.evidence,
        observed={"selected_value_present": False},
    )


def _successful_boundary(record, requirement, actual):
    value = actual.value
    if isinstance(value, Mapping) and isinstance(value.get("id"), str):
        turn = None if requirement.checkpoint == "final" else requirement.checkpoint.removeprefix("after-")
        return _state_boundary(record, requirement.checkpoint, value, turn=turn)
    return record.snapshot_event(requirement.checkpoint), True


def _report_fields(observed, expected, contains, dates):
    values = {}
    for field in (*expected, *contains):
        if field not in observed:
            values[field] = {"availability": "absent"}
            continue
        value = observed[field]
        if value is None or type(value) is bool or is_number(value):
            values[field] = value
        elif field in dates:
            try:
                values[field] = aware_instant(value).isoformat()
            except ValueError:
                values[field] = {"availability": "unavailable"}
        elif isinstance(value, str) and field != "body" and value == expected.get(field) and len(value) <= 160:
            values[field] = value
        elif isinstance(value, tuple) and not value:
            values[field] = []
        else:
            # Preserve comparison witnesses without copying email bodies, provider IDs or whole objects.
            projection = {"count": len(value)} if isinstance(value, tuple) else {}
            try:
                projection["sha256"] = sha256(canonical(value)).hexdigest()
            except (ValueError, TypeError, UnicodeError):
                if not projection:
                    projection["availability"] = "unavailable"
            values[field] = projection
    return values


def _compare_fields(record, grader, requirement, actual, expected, contains, references):
    if not isinstance(actual.value, Mapping):
        defect = Selection("unknown", "declared field comparison did not select an object", actual.evidence)
        return _evidence_failure(record, grader, requirement, defect)
    observed = actual.value
    mismatches, malformed = [], []
    dates = set(requirement.predicate.datetime_fields)
    for field, value in expected.items():
        if field not in observed:
            mismatches.append(field)
            continue
        try:
            equal = (
                aware_instant(observed[field]) == aware_instant(value)
                if field in dates else _equal(observed[field], value)
            )
            if not equal:
                mismatches.append(field)
        except ValueError:
            malformed.append(field)
    for field, members in contains.items():
        array = observed.get(field)
        if not isinstance(array, tuple) or not all(
            any(_equal(item, expected) for item in array) for expected in members
        ):
            mismatches.append(field)
    refs = (actual.evidence,) + references
    if malformed:
        reason = "invalid timezone-aware datetime in fields " + ", ".join(malformed)
        grader.issue("invalid_benchmark_comparison", f"{requirement.id}: {reason}", "e2e.task_completion")
    if mismatches:
        return _check(
            requirement, False, "observed values differ for " + ", ".join(mismatches), *refs,
            observed=_report_fields(observed, expected, contains, dates),
        )
    if malformed:
        return _unknown(record, requirement, reason, *refs)
    event, bound = _successful_boundary(record, requirement, actual)
    return _check(
        requirement, True, "selected fields match the required values", *refs,
        event=event, bound=bound, observed=_report_fields(observed, expected, contains, dates),
    )


def _snapshot_fields(record, grader, requirement):
    predicate = requirement.predicate
    actual = resolve_selector(record, predicate.actual)
    if actual.status != "present":
        return _evidence_failure(record, grader, requirement, actual)
    return _compare_fields(record, grader, requirement, actual, predicate.fields, predicate.contains, ())


def _snapshot_preserves_fields(record, grader, requirement):
    predicate = requirement.predicate
    actual = resolve_selector(record, predicate.actual)
    if actual.status != "present":
        return _evidence_failure(record, grader, requirement, actual)
    source = resolve_selector(record, predicate.reference)
    if source.status != "present":
        return _evidence_failure(record, grader, requirement, source, reference=True)
    if not isinstance(source.value, Mapping) or any(field not in source.value for field in predicate.fields):
        defect = Selection("unknown", "preservation reference is missing a required field", source.evidence)
        return _evidence_failure(record, grader, requirement, defect, reference=True)
    expected = {field: source.value[field] for field in predicate.fields}
    return _compare_fields(record, grader, requirement, actual, expected, {}, (source.evidence,))


def _bytes_equal(record, grader, requirement):
    predicate = requirement.predicate
    actual = resolve_selector(record, predicate.actual)
    if actual.status != "present":
        return _evidence_failure(record, grader, requirement, actual)
    source = resolve_selector(record, predicate.reference)
    if source.status != "present":
        return _evidence_failure(record, grader, requirement, source, reference=True)
    matches = actual.evidence.ref.sha256 == source.evidence.ref.sha256
    event, bound = _successful_boundary(record, requirement, actual)
    return _check(
        requirement, matches,
        "selected artifact matches the reference bytes" if matches else "selected bytes differ from reference",
        actual.evidence, source.evidence, event=event if matches else None, bound=bound,
        observed={"artifact_sha256": actual.evidence.ref.sha256},
    )


def _grounded_sources(record, grader, requirement):
    evidence = []
    for selector in requirement.predicate.sources:
        selected = resolve_selector(record, selector)
        if selected.status != "present" or isinstance(selected.value, bytes):
            if selected.status == "present":
                selected = Selection("unknown", "content comparison needs readable source material", selected.evidence)
            return (), _evidence_failure(record, grader, requirement, selected, reference=True)
        evidence.append(("reference_source", selected.evidence))
    return tuple(evidence), None


def _artifact_content(record, grader, requirement):
    actual = resolve_selector(record, requirement.predicate.actual)
    if actual.status != "present":
        return _evidence_failure(record, grader, requirement, actual)
    if isinstance(actual.value, bytes):
        defect = Selection("unknown", "selected artifact does not contain supported text or structured content",
                           actual.evidence)
        return _evidence_failure(record, grader, requirement, defect)
    sources, unknown = _grounded_sources(record, grader, requirement)
    if unknown is not None:
        return unknown
    event, bound = _successful_boundary(record, requirement, actual)
    return _semantic(
        record, grader, requirement, sources + evidence_pairs("actual_selected_artifact", actual.evidence),
        "Decide whether the selected content satisfies the required outcome against the supplied evidence. "
        "Allow equivalent wording. Check only the facts and constraints declared in the requirement.",
        event, bound,
    )


def _spoken_content(record, grader, requirement):
    predicate = requirement.predicate
    observed = record.select("playback_start", "playback_end", component="playback", turn=predicate.turn_id)
    selected = tuple(event for event in observed if event.payload.get("phase") == predicate.phase)
    malformed = any(event.payload.get("phase") not in ("final", "progress") for event in observed)
    complete = record.complete("playback_audio") and not malformed
    if complete and not selected:
        return _check(requirement, False, "complete playback trace has no requested spoken output",
                      _manifest(record))
    audio = out_transcripts(record, grader, predicate.turn_id, "e2e", phase=predicate.phase)
    verified_segments = {segment.segment_id for segment, _ in audio}
    if (
        not complete or not audio or len(selected) != 2 * len(verified_segments)
        or any(
            not is_text(event.payload.get("segment_id")) or event.payload["segment_id"] not in verified_segments
            for event in selected
        )
    ):
        return _evidence_failure(record, grader, requirement, Selection(
            "unknown", "the selected actual playback audio is unavailable or its boundaries do not agree",
        ))
    if any(transcript is None for _, transcript in audio):
        return _unknown(
            record, requirement, "an audio-bound transcript is unavailable",
            *(segment.audio for segment, _ in audio),
        )
    sources, unknown = _grounded_sources(record, grader, requirement)
    if unknown is not None:
        return unknown
    observed = tuple(
        ("actual_played_transcript", transcript.evidence) for _, transcript in audio
    ) + event_evidence(
        (event for segment, _ in audio for event in segment.timeline), "actual_playback_boundary",
    )
    end = max((segment.end for segment, _ in audio), key=record.time)
    return _semantic(
        record, grader, requirement, sources + observed,
        "Check whether the heard answer satisfies this required outcome using the audio-derived text "
        "and supplied sources. Distinguish a completion claim from the required spoken information.",
        end,
    )


_HANDLERS = {
    "snapshot_fields": _snapshot_fields,
    "snapshot_preserves_fields": _snapshot_preserves_fields,
    "artifact_bytes_equal": _bytes_equal,
    "grounded_artifact_content": _artifact_content,
    "grounded_spoken_content": _spoken_content,
}


def evaluate_benchmark_requirement(record, grader, requirement):
    if not record.eligible or requirement.predicate is None:
        return _unknown(record, requirement, "invalid record or unavailable schema-2 predicate")
    return _HANDLERS[requirement.predicate.kind](record, grader, requirement)
