from base64 import b64encode
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Any, Mapping, Optional, Protocol, Tuple

from .model import Evidence, EvidenceRef, Judgment, Requirement, RUBRIC_REVISION, SCALES, UNKNOWN, freeze, plain
from .records import is_number, is_text, parse_json

CAPABILITIES = frozenset(("text", "audio", "transcription"))
FINDINGS = frozenset(("satisfied", "unsatisfied", "unknown"))
PRIVATE_KEYS = {
    "case_id", "run_id", "variant", "oracle", "oracle_ref", "expected_status", "expected_grade",
    "expected_category", "scoped_contrasts", "scoped_checks", "expected_output", "artifact_ref",
    "audio_ref", "context_ref", "context_refs", "content_ref", "initial_state_refs",
    "visible_screenshot_ref", "reference_path", "path", "expected_evaluator_results", "actual_run_status",
    "collection_purpose", "evaluated_version",
}
LABEL_PATH = re.compile(r"\b(?:dataset|runs)/[^\s\x22\x27]+")


def canonical(value) -> bytes:
    return json.dumps(
        plain(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")


def _project(value, private_values):
    if isinstance(value, Mapping):
        return {
            key: _project(item, private_values)
            for key, item in value.items() if key not in PRIVATE_KEYS
        }
    if isinstance(value, (list, tuple)):
        return [_project(item, private_values) for item in value]
    if isinstance(value, str):
        for identity in private_values:
            value = value.replace(identity, "[record identity]")
        return LABEL_PATH.sub("[record path]", value)
    return value


@dataclass(frozen=True)
class JudgeItem:
    item_id: str
    essential: bool
    reference: Any

    def report(self):
        return {"item_id": self.item_id, "essential": self.essential, "reference": self.reference}


class Judge(Protocol):
    adapter_id: str
    origin: str
    capabilities: frozenset

    def judge(self, request: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
        ...

    def transcribe(self, request: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
        ...

    def checklist(self, request: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
        ...


class ReplayJudge:
    """Replay saved responses that exactly match a request digest."""

    origin = "simulated"

    def __init__(self, source):
        value = parse_json(Path(source).read_bytes()) if isinstance(source, (str, Path)) else source
        if not isinstance(value, Mapping) or type(value.get("schema_revision")) is not int or value["schema_revision"] != 1:
            raise ValueError("judge replay schema_revision must be 1")
        if not is_text(value.get("adapter_id")):
            raise ValueError("judge replay adapter_id must be a nonempty string")
        capabilities = value.get("capabilities")
        if not isinstance(capabilities, (list, tuple)) or not all(
            isinstance(item, str) and item in CAPABILITIES for item in capabilities
        ) or len(set(capabilities)) != len(capabilities):
            raise ValueError("judge replay capabilities must be unique text, audio, or transcription entries")
        for field in ("responses", "transcriptions", "checklists"):
            if not isinstance(value.get(field, {}), Mapping):
                raise ValueError(f"judge replay {field} must be an object")
        self.adapter_id = value["adapter_id"]
        self.capabilities = frozenset(capabilities)
        self._responses = freeze(dict(value.get("responses", {})))
        self._transcripts = freeze(dict(value.get("transcriptions", {})))
        self._checklists = freeze(dict(value.get("checklists", {})))
        self.configuration = {
            "adapter_id": self.adapter_id,
            "origin": self.origin,
            "capabilities": sorted(self.capabilities),
            "configuration_sha256": sha256(canonical(value)).hexdigest(),
        }

    def judge(self, request):
        return self._responses.get(request["request_id"])

    def transcribe(self, request):
        return self._transcripts.get(request["request_id"])

    def checklist(self, request):
        return self._checklists.get(request["request_id"])


class RecordingJudge:
    """Capture the projected requests issued by an evaluation, including cache misses."""

    def __init__(self, delegate=None):
        self.delegate = delegate
        self.requests = {}
        self.adapter_id = delegate.adapter_id if delegate else "unconfigured"
        self.origin = delegate.origin if delegate else "unavailable"
        self.capabilities = delegate.capabilities if delegate else frozenset()
        self.configuration = getattr(delegate, "configuration", {
            "adapter_id": self.adapter_id,
            "origin": self.origin,
            "capabilities": sorted(self.capabilities),
        })

    def record(self, request):
        self.requests[request["request_id"]] = plain(request)

    def judge(self, request):
        return self.delegate.judge(request)

    def transcribe(self, request):
        return self.delegate.transcribe(request)

    def checklist(self, request):
        return self.delegate.checklist(request)

    def report(self):
        return {"schema_revision": 1, "requests": list(self.requests.values())}


@dataclass(frozen=True)
class Transcription:
    evidence: Evidence
    audio: EvidenceRef
    request_id: str
    adapter_id: str
    reason: str

    def report(self):
        return {
            "request_id": self.request_id,
            "adapter_id": self.adapter_id,
            "reason": self.reason,
            "origin": self.evidence.ref.origin,
            "method": "speech_to_text",
            "transcript": self.evidence.value["text"],
            "audio": self.audio.report(),
            "evidence": self.evidence.ref.report(),
        }


class Grader:
    def __init__(self, record, adapter):
        self.record = record
        self.adapter = adapter
        self.issues = []
        self.usage = []
        self.transcriptions = {}
        self._transcripts = {}
        self._private_values = sorted(
            (record.identity[key] for key in ("case_id", "run_id") if is_text(record.identity.get(key))),
            key=len, reverse=True,
        )

    def issue(self, code, reason, metric_id=None, request_id=None):
        self.issues.append({
            "code": code, "reason": reason, "metric_id": metric_id, "request_id": request_id,
        })

    def _request(self, owner, metric_id, scale, procedure, capability, items, evidence):
        references = {}
        content = []
        for index, (role, item) in enumerate(evidence, 1):
            evidence_id = f"E{index}"
            if isinstance(item.value, bytes):
                value = b64encode(item.value).decode("ascii")
                digest = sha256(item.value).hexdigest()
            else:
                value = _project(item.value, self._private_values)
                digest = sha256(canonical(value)).hexdigest()
            content.append({
                "id": evidence_id, "role": role, "media_type": item.media_type,
                "sha256": digest, "content": value,
            })
            references[evidence_id] = item.ref
        body = {
            "owner": owner, "metric_id": metric_id, "scale": scale,
            "rubric_revision": RUBRIC_REVISION,
            "procedure": _project(procedure, self._private_values),
            "capability": capability,
            "items": [_project(item.report(), self._private_values) for item in items],
            "evidence": content,
        }
        request_id = sha256(canonical(body)).hexdigest()
        return freeze(dict(body, request_id=request_id)), references

    def _response(self, request, method):
        metric_id, request_id = request["metric_id"], request["request_id"]
        adapter = self.adapter
        if isinstance(adapter, RecordingJudge):
            adapter.record(request)
        if adapter is None or request["capability"] not in adapter.capabilities:
            reason = f"judge capability {request['capability']} is unavailable"
            self.issue("judge_capability_unavailable", reason, metric_id, request_id)
            return None, reason
        try:
            response = getattr(adapter, method)(request)
        except Exception as exc:
            reason = f"judge adapter failed: {type(exc).__name__}: {exc}"
            self.issue("judge_adapter_error", reason, metric_id, request_id)
            return None, reason
        if response is None:
            reason = "no adapter response matched the evidence-bound request"
            self.issue("judge_response_unavailable", reason, metric_id, request_id)
            return None, reason
        if not isinstance(response, Mapping):
            reason = "adapter response must be an object"
            self.issue("invalid_judge_response", reason, metric_id, request_id)
            return None, reason
        try:
            self._usage(request, response)
        except ValueError as exc:
            self.issue("invalid_judge_response", str(exc), metric_id, request_id)
            return None, str(exc)
        return response, None

    def _usage(self, request, response):
        usage = response.get("usage")
        provider_metrics = response.get("provider_metrics")
        if usage is None and provider_metrics is None:
            return
        if usage is not None and (
            not isinstance(usage, Mapping) or not usage
            or any(not is_text(key) or type(value) is not int or value < 0 for key, value in usage.items())
        ):
            raise ValueError("judge usage must contain nonnegative counts")
        if provider_metrics is not None and (
            not isinstance(provider_metrics, Mapping) or not provider_metrics
            or any(not is_text(key) or not is_number(value) or value < 0
                   for key, value in provider_metrics.items())
        ):
            raise ValueError("provider metrics must contain nonnegative finite amounts")
        record = {
            "request_id": request["request_id"], "adapter_id": self.adapter.adapter_id,
            "metric_id": request["metric_id"], "origin": self.adapter.origin,
            "amounts": plain(usage), "provider_metrics": plain(provider_metrics),
        }
        for field in ("provider", "response_model", "serving_provider"):
            if is_text(response.get(field)):
                record[field] = response[field]
        self.usage.append(record)

    def transcribe(self, owner, audio):
        if audio.media_type != "audio/wav":
            raise ValueError("transcription requires WAV evidence")
        key = (owner, audio.ref.sha256)
        if key in self._transcripts:
            return self._transcripts[key]
        metric_id = f"{owner}.output_transcription"
        request, refs = self._request(
            owner, metric_id, "transcription",
            "Transcribe the supplied output audio as spoken. Preserve omissions and uncertainty.",
            "transcription", (), (("output_audio", audio),),
        )
        response, _ = self._response(request, "transcribe")
        result = None
        if response is not None:
            try:
                if not isinstance(response.get("text"), str) or not is_text(response.get("reason")) or (
                    plain(response.get("evidence_ids")) != ["E1"]
                ):
                    raise ValueError("transcription needs observed text, a reason, and the WAV citation E1")
                content = freeze({"text": response["text"], "source_audio_sha256": audio.ref.sha256})
                ref = EvidenceRef(
                    "derived", "speech_to_text", request["request_id"],
                    sha256(canonical(content)).hexdigest(), self.adapter.origin,
                )
                result = Transcription(
                    Evidence(ref, content, "application/json"), refs["E1"], request["request_id"],
                    self.adapter.adapter_id, response["reason"],
                )
                self.transcriptions[key] = result
            except ValueError as exc:
                self.issue("invalid_transcription_response", str(exc), metric_id, request["request_id"])
        self._transcripts[key] = result
        return result

    def assignment_checklist(self, owner, assignment):
        declarations = assignment.payload.get("requirements")
        if declarations is not None:
            try:
                return _requirements(declarations, assignment.evidence), None
            except ValueError as exc:
                self.issue("invalid_local_requirements", str(exc), f"{owner}.assignment_checklist")
                return (), str(exc)
        metric_id = f"{owner}.assignment_checklist"
        body = (
            "Extract the explicit deliverables and guards actually received by this component. "
            "Use one meaningful completion unit per independently useful deliverable. Give conjunctive "
            "conditions that jointly fulfill one deliverable its same unit ID. Use a null unit for a "
            "whole-assignment guard that adds no deliverable. Mark essential only for a guard whose "
            "violation defeats the assignment as a whole. Preserve IDs, times, and constraints exactly. "
            "Provide a verbatim quote from the received assignment for every predicate. Ignore state "
            "and outcome assumptions."
        )
        request, _ = self._request(
            owner, metric_id, "checklist", body, "text", (),
            (("actual_received_assignment", assignment.evidence),),
        )
        response, unavailable = self._response(request, "checklist")
        if response is None:
            return (), unavailable
        try:
            if not is_text(response.get("reason")):
                raise ValueError("local checklist needs a reason")
            text = request["evidence"][0]["content"].get("text")
            requirements = _requirements(response.get("requirements"), assignment.evidence, text)
        except ValueError as exc:
            self.issue("invalid_assignment_checklist", str(exc), metric_id, request["request_id"])
            return (), str(exc)
        return requirements, None

    def grade(self, owner, metric_id, scale, scope, procedure, items, evidence, capability="text"):
        request, refs = self._request(owner, metric_id, scale, procedure, capability, items, evidence)
        response, unavailable = self._response(request, "judge")
        if response is None:
            return Judgment(
                owner, metric_id, scale, scope, UNKNOWN, unavailable, tuple(refs.values()),
                request_id=request["request_id"],
            )
        try:
            category, findings, citations = _validate_response(request, response, refs)
        except ValueError as exc:
            self.issue("invalid_judge_response", str(exc), metric_id, request["request_id"])
            return Judgment(
                owner, metric_id, scale, scope, UNKNOWN, str(exc), tuple(refs.values()),
                request_id=request["request_id"],
            )
        return Judgment(
            owner, metric_id, scale, scope, category, response["reason"], citations, findings,
            "evidence_bound_judge", self.adapter.origin, adapter_id=self.adapter.adapter_id,
            request_id=request["request_id"],
        )


def _requirements(rows, source, received_text=None):
    if not isinstance(rows, (list, tuple)) or not rows:
        raise ValueError("local checklist needs at least one requirement")
    items, seen = [], set()
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError("local requirement is not an object")
        identity = row.get("requirement_id")
        essential = row.get("essential_to_assignment")
        unit = row.get("completion_unit_id")
        quote = row.get("source_quote")
        description = row.get("description")
        checkpoint = row.get("checkpoint", "local_return")
        if (
            not is_text(identity) or identity in seen or not is_text(description)
            or type(essential) is not bool or "completion_unit_id" not in row
            or (unit is None and not essential) or (unit is not None and not is_text(unit))
            or not is_text(checkpoint)
        ):
            raise ValueError("local requirement has invalid ID, description, checkpoint, essential flag, or unit")
        if received_text is not None and (
            not isinstance(received_text, str) or not is_text(quote) or quote not in received_text
            or plain(row.get("evidence_ids")) != ["E1"]
        ):
            raise ValueError("local requirement must cite a verbatim quote from the received assignment")
        seen.add(identity)
        items.append(Requirement(identity, checkpoint, unit, essential, description, quote or "", source))
    if not any(item.unit_id is not None for item in items):
        raise ValueError("local checklist needs a meaningful completion unit")
    return tuple(items)


def _validate_response(request, response, refs):
    category, score = response.get("category"), response.get("score")
    scale = request["scale"]
    if not isinstance(category, str) or category not in SCALES[scale] or (
        SCALES[scale][category] != score or (score is not None and type(score) is not int)
    ) or "score" not in response:
        raise ValueError("judge category and score do not match the metric scale")
    if not is_text(response.get("reason")):
        raise ValueError("judge response needs a reason")
    items = {item["item_id"]: item for item in request["items"]}
    findings = response.get("findings")
    if not isinstance(findings, (tuple, list)) or len(findings) != len(items):
        raise ValueError("judge response needs one finding per rubric item")
    seen, references, results, outcomes = set(), {}, [], set()
    for row in findings:
        if not isinstance(row, Mapping):
            raise ValueError("judge item finding must be an object")
        item, status, ids = row.get("item_id"), row.get("finding"), row.get("evidence_ids")
        if not isinstance(item, str) or item not in items or item in seen or (
            not isinstance(status, str) or status not in FINDINGS or not is_text(row.get("reason"))
        ):
            raise ValueError("judge item finding has invalid identity, decision, or reason")
        if not isinstance(ids, (tuple, list)) or not all(
            isinstance(evidence_id, str) and evidence_id in refs for evidence_id in ids
        ) or len(set(ids)) != len(ids) or (status != "unknown" and not ids):
            raise ValueError("judge item findings must cite observed request-local evidence")
        if status != "unknown" and not any(
            evidence["id"] in ids and not evidence["role"].startswith("reference")
            for evidence in request["evidence"]
        ):
            raise ValueError("a conclusive finding cannot cite reference material alone")
        seen.add(item)
        outcomes.add((status, items[item]["essential"]))
        references.update((evidence_id, refs[evidence_id]) for evidence_id in ids)
        results.append(freeze({
            "item_id": item, "finding": status, "reason": row["reason"],
            "evidence_ids": tuple(ids), "evidence": [refs[evidence_id].report() for evidence_id in ids],
        }))
    if ("unsatisfied", True) in outcomes or (scale == "binary" and ("unsatisfied", False) in outcomes):
        expected = "fail"
    elif any(status == "unknown" for status, _ in outcomes):
        expected = UNKNOWN
    elif ("unsatisfied", False) in outcomes:
        expected = "partial_pass"
    else:
        expected = "pass" if scale == "binary" else "full_pass"
    if category != expected:
        raise ValueError("judge category contradicts anchored item findings")
    return category, tuple(results), tuple(references.values())
