from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Mapping, Optional, Tuple

if TYPE_CHECKING:
    from .predicate_spec import Predicate

REVISION = "voice-evaluator-2"
RUBRIC_REVISION = "voice-agent-evaluator-rubric-1"
UNKNOWN = "could_not_be_verified"
OWNERS = ("e2e", "gpt_live", "execution_agent", "subagent")
SCALES = {
    "binary": {"fail": 0, "pass": 1, UNKNOWN: None},
    "ternary": {"fail": 0, "partial_pass": 1, "full_pass": 2, UNKNOWN: None},
    "completion": dict.fromkeys(("failed", "partially_succeeded", "succeeded", UNKNOWN)),
}


def freeze(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType({key: freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(freeze(item) for item in value)
    return value


def plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [plain(item) for item in value]
    return value


def dimension(owner: str) -> str:
    return "end_to_end" if owner == "e2e" else "component"


def origins(evidence) -> str:
    labels = {ref.origin for ref in evidence if ref.origin != "unavailable"}
    if len(labels) == 1:
        return labels.pop()
    return "mixed" if labels else "unavailable"


@dataclass(frozen=True)
class EvidenceRef:
    source: str
    path: str
    selector: str
    sha256: str
    origin: str

    def report(self) -> dict:
        return vars(self).copy()


@dataclass(frozen=True)
class Evidence:
    ref: EvidenceRef
    value: Any
    media_type: str


@dataclass(frozen=True)
class Event:
    event_id: str
    turn_id: str
    component: str
    invocation_id: str
    parent_invocation_id: Optional[str]
    kind: str
    timestamp_ms: Optional[float]
    clock_id: Optional[str]
    call_id: Optional[str]
    payload: Mapping[str, Any]
    evidence: Evidence


@dataclass(frozen=True)
class Requirement:
    id: str
    checkpoint: str
    unit_id: Optional[str]
    essential: bool
    description: str
    selector: str
    evidence: Evidence
    predicate: Optional["Predicate"] = None
    integration: bool = False


@dataclass(frozen=True)
class RequirementFinding:
    requirement: Requirement
    value: Optional[bool]
    reason: str
    evidence: Tuple[EvidenceRef, ...] = ()
    method: str = "structured"
    origin: str = "unavailable"
    items: Tuple[Mapping[str, Any], ...] = ()

    def report(self) -> dict:
        return {
            "requirement_id": self.requirement.id,
            "checkpoint": self.requirement.checkpoint,
            "completion_unit_id": self.requirement.unit_id,
            "essential_to_case": self.requirement.essential,
            "description": self.requirement.description,
            "value": self.value,
            "reason": self.reason,
            "evidence": [ref.report() for ref in self.evidence],
            "items": plain(self.items),
            "method": self.method,
            "origin": self.origin,
            "grader_revision": REVISION,
            "rubric_revision": RUBRIC_REVISION,
        }


@dataclass(frozen=True)
class Judgment:
    owner: str
    metric_id: str
    scale: str
    scope: Mapping[str, Any]
    category: str
    reason: str
    evidence: Tuple[EvidenceRef, ...] = ()
    items: Tuple[Mapping[str, Any], ...] = ()
    method: str = "unavailable"
    origin: str = "unavailable"
    grader_revision: str = REVISION
    rubric_revision: str = RUBRIC_REVISION
    adapter_id: Optional[str] = None
    request_id: Optional[str] = None

    def __post_init__(self):
        if self.owner not in OWNERS or not self.metric_id.startswith(self.owner + "."):
            raise ValueError("metric namespace does not match its owner")
        if self.category not in SCALES[self.scale]:
            raise ValueError("category does not match its scale")

    def report(self) -> dict:
        return {
            "dimension": dimension(self.owner),
            "owner": self.owner,
            "metric_id": self.metric_id,
            "scale": self.scale,
            "scope": plain(self.scope),
            "category": self.category,
            "score": SCALES[self.scale][self.category],
            "reason": self.reason,
            "evidence": [ref.report() for ref in self.evidence],
            "items": plain(self.items),
            "method": self.method,
            "origin": self.origin,
            "grader_revision": self.grader_revision,
            "rubric_revision": self.rubric_revision,
            "adapter_id": self.adapter_id,
            "request_id": self.request_id,
        }


@dataclass(frozen=True)
class Measurement:
    owner: str
    metric_id: str
    scope: Mapping[str, Any]
    availability: str
    reason: str
    value: Optional[Any] = None
    unit: Optional[str] = None
    origin: str = "unavailable"
    evidence: Tuple[EvidenceRef, ...] = ()
    endpoints: Tuple[Mapping[str, Any], ...] = ()
    details: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if self.owner not in OWNERS or not self.metric_id.startswith(self.owner + "."):
            raise ValueError("measurement namespace does not match its owner")
        if self.availability not in {"known", "bounded", "incomplete", "unavailable"}:
            raise ValueError("invalid measurement availability")
        if self.availability in {"known", "bounded"} and self.value is None:
            raise ValueError("known or bounded measurement requires a value")

    def report(self) -> dict:
        return {
            "dimension": dimension(self.owner),
            "owner": self.owner,
            "metric_id": self.metric_id,
            "scope": plain(self.scope),
            "availability": self.availability,
            "reason": self.reason,
            "value": plain(self.value),
            "unit": self.unit,
            "origin": self.origin,
            "evidence": [ref.report() for ref in self.evidence],
            "endpoints": plain(self.endpoints),
            "details": plain(self.details),
        }
