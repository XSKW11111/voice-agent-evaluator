from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path, PurePosixPath
import re
from types import MappingProxyType
from typing import Any, Mapping, Optional, Tuple
import wave

from .model import OWNERS, Evidence, EvidenceRef, Event, Requirement, freeze
from .predicate_spec import COLLECTION_PURPOSES, SOURCE_REFERENCE, parse_predicate, relative_path

COMPONENTS = ("gpt_live", "execution_agent", "subagent")
CHANNELS = (
    "gpt_live_events", "execution_agent_events", "subagent_events", "tool_events",
    "transcript", "playback_audio", "final_state", "checkpoints", "attachment_content",
    "usage",
)
IDENTITY_FIELDS = ("dataset_revision", "case_revision", "case_id")
RUN_FIELDS = IDENTITY_FIELDS + (
    "schema_revision", "collection_purpose", "evaluated_version", "run_id", "batch_id",
    "execution_origin", "target_system", "tool_contract_revision",
    "agent_configuration", "clock_id", "clock_mappings", "sealed", "pending_operations",
)
EVENT_CHANNELS = {
    "tool_dispatch": ("tool_events",), "tool_return": ("tool_events",),
    "transcript": ("transcript",), "usage": ("usage",),
    "playback_start": ("playback_audio",), "playback_end": ("playback_audio",),
    "snapshot": ("final_state", "checkpoints"),
}
CASE_ROOTS = {"agent-inputs", "initial-state", "expectations"}
RUN_ROOTS = {"results", "evidence"}
HASH_PATTERN = re.compile(r"[0-9a-f]{64}\Z")


def _unique_keys(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"duplicate JSON key {key}")
        value[key] = item
    return value


def _invalid_constant(value):
    raise ValueError(f"non-finite JSON number {value}")


def parse_json(data: bytes):
    return json.loads(data, object_pairs_hook=_unique_keys, parse_constant=_invalid_constant)


def is_text(value):
    return isinstance(value, str) and bool(value.strip())


def benchmark_run_exclusion(manifest, path="manifest.json", *, case=None):
    """Return the diagnostic for an attempt outside the live Codex benchmark."""
    manifest = _mapping(manifest)
    purpose = manifest.get("collection_purpose")
    if "collection_purpose" not in manifest and manifest.get("schema_revision") == 1:
        purpose = "evaluator_validation"
    checks = (
        (purpose == "voice_agent_evaluator_benchmark", "collection_purpose", "voice_agent_evaluator_benchmark"),
        (type(manifest.get("schema_revision")) is int and manifest["schema_revision"] == 2, "schema_revision", 2),
        (manifest.get("execution_origin") == "live", "execution_origin", "live"),
        (manifest.get("target_system") == "codex", "target_system", "codex"),
        (is_text(manifest.get("evaluated_version")), "evaluated_version", None),
    )
    if case is not None:
        checks += tuple(
            (type(manifest.get(field)) is type(case.get(field)) and manifest.get(field) == case.get(field),
             field, case.get(field))
            for field in IDENTITY_FIELDS
        )
    for accepted, field, required in checks:
        if not accepted:
            requirement = f"{field}={required}" if required is not None else "the actual evaluated_version"
            return {
                "code": f"run_excluded_{field}", "reason": f"live Codex benchmark attempts require {requirement}",
                "severity": "warning", "path": path,
                "run_id": manifest.get("run_id") if is_text(manifest.get("run_id")) else None,
                "case_id": manifest.get("case_id") if is_text(manifest.get("case_id")) else None,
            }
    return None


def is_number(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def confined(root: Path, relative: str) -> Path:
    if not is_text(relative) or "\\" in relative:
        raise ValueError("reference must be a relative POSIX path")
    path = PurePosixPath(relative)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("reference escapes its input root")
    resolved = (root / path).resolve()
    if resolved == root or not resolved.is_relative_to(root):
        raise ValueError("reference escapes its input root")
    return resolved


def _origin(value):
    return value if value in ("simulated", "measured", "authored", "synthesized") else "unavailable"


def _media(path):
    return {
        ".json": "application/json", ".jsonl": "application/x-ndjson",
        ".wav": "audio/wav", ".png": "image/png", ".md": "text/markdown",
        ".txt": "text/plain",
    }.get(PurePosixPath(path).suffix.lower(), "application/octet-stream")


@dataclass(frozen=True)
class Record:
    identity: Mapping[str, Any]
    family: Optional[str]
    requirements: Tuple[Requirement, ...]
    turns: Tuple[Mapping[str, Any], ...]
    references: Mapping[str, Mapping[str, Any]]
    boundary: Mapping[str, Mapping[str, Any]]
    tools: Mapping[str, Mapping[str, Any]]
    applicable_metrics: Mapping[str, Any]
    channels: Mapping[str, str]
    events: Tuple[Event, ...]
    artifacts: Mapping[Tuple[str, str], Evidence]
    manifest_ref: Optional[EvidenceRef]
    case_ref: Optional[EvidenceRef]
    audio: Mapping[str, Mapping[str, Any]]
    clock_id: Optional[str]
    clock_mappings: Mapping[str, float]
    eligible: bool
    sealed: bool
    pending_operations: Tuple[Any, ...]
    invalid_paths: frozenset
    issues: Tuple[Mapping[str, Any], ...]
    case_schema: Optional[int]
    run_directories: frozenset
    requirements_complete: bool

    @property
    def origin(self):
        execution_origin = self.identity.get("execution_origin")
        return "measured" if execution_origin == "live" else _origin(execution_origin)

    def select(self, *kinds, component=None, turn=None, invocation=None):
        return tuple(
            event for event in self.events
            if (not kinds or event.kind in kinds)
            and (component is None or event.component == component)
            and (turn is None or event.turn_id == turn)
            and (invocation is None or event.invocation_id == invocation)
        )

    def complete(self, channel):
        return self.eligible and self.sealed and self.channels.get(channel) == "complete"

    def artifact(self, source, path):
        if not is_text(path):
            return None
        return self.artifacts.get((source, path.rstrip("/")))

    def snapshot(self, checkpoint, file_name):
        return self.artifact("run", f"evidence/snapshots/{checkpoint}/{file_name}")

    def evidence_at(self, event, key="artifact_ref", source="run"):
        return self.artifact(source, event.payload.get(key)) if event else None

    def snapshot_event(self, checkpoint):
        matches = tuple(
            event for event in self.select("snapshot") if event.payload.get("checkpoint") == checkpoint
        )
        return matches[0] if len(matches) == 1 else None

    def time(self, event):
        if event is None or event.timestamp_ms is None:
            return None
        if event.clock_id == self.clock_id and self.clock_id is not None:
            return event.timestamp_ms
        if event.clock_id in self.clock_mappings:
            return event.timestamp_ms + self.clock_mappings[event.clock_id]
        return None

    def initial(self, file_name):
        return self.artifact("case", f"initial-state/{file_name}")


class _Loader:
    def __init__(self, case_dir, run_dir):
        self.roots = {
            "case": Path(case_dir).resolve(),
            "run": Path(run_dir).resolve() if run_dir is not None else None,
        }
        self.case_schema = None
        self.run_directories = set()
        self.requirements_complete = True
        self.issues = []
        self.artifacts = {}
        self.invalid_paths = set()
        self.channels = {channel: "unavailable" for channel in CHANNELS}
        self.case_valid = True
        self.run_valid = True
        self.run_origin = "unavailable"
        self.simulated_event_path = None
        self.oracle_target = None

    def issue(self, code, reason, path=None, severity="error"):
        self.issues.append(freeze({
            "code": code, "reason": reason, "path": path, "severity": severity,
        }))

    def scope_damage(self, path):
        if path.startswith("evidence/audio/"):
            self.degrade("playback_audio")
        elif self.case_schema == 2:
            return
        elif path.startswith("evidence/snapshots/final/") or path.startswith("results/"):
            self.degrade("final_state")
        elif path.startswith("evidence/snapshots/"):
            self.degrade("checkpoints")

    def degrade(self, channel):
        if self.channels.get(channel) == "complete":
            self.channels[channel] = "partial"

    def bytes(self, source, path, required=True):
        try:
            local = confined(self.roots[source], path)
            parts = local.relative_to(self.roots[source]).parts
            if source == "case" and (
                "oracle.json" in parts or local == self.oracle_target
                or (parts[0] == "expectations" and local.name not in (
                    "input-reference.json", "boundary-contract.json", "required-changes.json",
                    "source-reference.json",
                ))
            ):
                raise ValueError("reference targets an unsupported case expectation")
            return local.read_bytes()
        except (OSError, ValueError, RuntimeError) as exc:
            if required:
                self.issue("missing_or_invalid_reference", str(exc), path)
                self.invalid_paths.add((source, path))
            return None

    def artifact(self, source, path, data=None, origin=None):
        if (source, path) in self.artifacts:
            return self.artifacts[source, path]
        if data is None:
            data = self.bytes(source, path)
        if data is None:
            return None
        media_type = _media(path)
        try:
            if media_type == "application/json":
                value = freeze(parse_json(data))
            elif media_type.startswith("text/"):
                value = data.decode("utf-8")
            elif media_type == "audio/wav":
                with wave.open(BytesIO(data), "rb") as audio:
                    frames = audio.getnframes()
                    if frames < 1 or len(audio.readframes(frames)) != (
                        frames * audio.getnchannels() * audio.getsampwidth()
                    ):
                        raise ValueError("empty or truncated WAV audio")
                value = data
            else:
                value = data
        except (ValueError, TypeError, UnicodeError, wave.Error, EOFError) as exc:
            self.issue("malformed_artifact", str(exc), path)
            self.invalid_paths.add((source, path))
            if source == "run":
                self.scope_damage(path)
            return None
        evidence = Evidence(
            EvidenceRef(source, path, "", sha256(data).hexdigest(), origin or (
                "authored" if source == "case" else self.run_origin
            )),
            value,
            media_type,
        )
        self.artifacts[source, path] = evidence
        return evidence

    def object(self, source, path):
        evidence = self.artifact(source, path)
        if evidence is None:
            return {}
        if not isinstance(evidence.value, Mapping):
            self.issue("malformed_object", "expected a JSON object", path)
            return {}
        return evidence.value

    def case_inputs(self, case):
        source = self.artifacts.get(("case", "case.json"))
        turns, requirements, tools = [], [], {}
        expected = _mapping(case.get("evaluator_only"))
        if self.case_schema == 2:
            expected = {
                **{
                    "input_reference": "expectations/input-reference.json",
                    "boundary_contract": "expectations/boundary-contract.json",
                },
                **expected,
            }
        try:
            if is_text(expected.get("oracle")):
                self.oracle_target = confined(self.roots["case"], expected["oracle"])
        except (ValueError, OSError, RuntimeError):
            pass
        for row in _array(_mapping(case.get("agent_inputs")).get("turns")):
            row = _mapping(row)
            if not is_text(row.get("turn_id")) or (
                self.case_schema == 2 and not re.fullmatch(r"[A-Za-z0-9_-]+", row["turn_id"])
            ) or any(
                row["turn_id"] == prior["turn_id"] for prior in turns
            ):
                self.issue("invalid_turn", "missing or duplicate case turn", "case.json")
                self.case_valid = False
                continue
            turns.append(freeze({key: row[key] for key in (
                "turn_id", "audio_ref", "text_ref", "context_ref", "after_previous_response"
            ) if key in row}))
            if self.case_schema == 2 and "text_ref" in row:
                prompt = self.case_artifact(row["text_ref"], "agent-inputs")
                if "audio_ref" in row or prompt is None or prompt.media_type != "text/plain" or (
                    not is_text(prompt.value)
                ):
                    self.issue("invalid_text_prompt", "a text turn requires one nonempty plain-text prompt",
                               "case.json")
                    self.case_valid = False
            else:
                audio = self.case_artifact(row.get("audio_ref"), "agent-inputs", "synthesized")
                self.verify_audio_metadata(row, audio)
            context = self.case_artifact(row.get("context_ref"), "agent-inputs")
            if context is not None and isinstance(context.value, Mapping):
                visible = context.value.get("visible_screenshot_ref")
                if visible:
                    self.case_artifact(visible, "agent-inputs")
        initial_path = case.get("initial_state_ref", "initial-state/" if self.case_schema == 2 else None)
        if initial_path != "initial-state/":
            self.issue("invalid_initial_state", "expected the initial-state directory", "case.json")
        else:
            try:
                root = confined(self.roots["case"], initial_path)
                if not root.is_dir():
                    raise ValueError("initial-state directory is missing")
                for local in sorted(root.rglob("*")):
                    if local.is_file():
                        self.case_artifact(
                            local.relative_to(self.roots["case"]).as_posix(), "initial-state"
                        )
            except (OSError, RuntimeError, ValueError) as exc:
                self.issue("invalid_initial_state", str(exc), initial_path)
        if self.case_schema == 2:
            requirements = self.benchmark_requirements(turns)
            source_path = expected.get("source_reference", SOURCE_REFERENCE)
            if source_path != SOURCE_REFERENCE:
                self.issue("invalid_case_reference", "expected canonical source-reference.json", "case.json")
            elif "source_reference" in expected or (self.roots["case"] / source_path).is_file():
                self.case_artifact(source_path, "expectations")
        else:
            for row in _array(case.get("required_changes")):
                row = _mapping(row)
                keys = ("id", "checkpoint", "description", "evidence_selector")
                if not all(is_text(row.get(key)) for key in keys) or "completion_unit_id" not in row or (
                    row["completion_unit_id"] is not None and not is_text(row["completion_unit_id"])
                ) or (
                    type(row.get("essential_to_case")) is not bool
                ) or any(row["id"] == prior.id for prior in requirements):
                    self.issue("invalid_requirement", "missing or duplicate requirement fields", "case.json")
                    self.case_valid = False
                    continue
                ref = EvidenceRef(
                    "case", "case.json", "required_changes/" + row["id"], source.ref.sha256, "authored",
                )
                requirements.append(Requirement(
                    row["id"], row["checkpoint"], row["completion_unit_id"],
                    row["essential_to_case"], row["description"], row["evidence_selector"],
                    Evidence(ref, freeze({key: row[key] for key in keys}), "application/json"),
                ))
        if not turns or not requirements:
            self.issue("incomplete_case", "case must define turns and required changes", "case.json")
            if not turns or self.case_schema != 2:
                self.case_valid = False
        for raw_tool in _array(case.get("tools")):
            tool = _mapping(raw_tool)
            if is_text(tool.get("name")):
                tools[tool["name"]] = freeze({key: tool[key] for key in (
                    "name", "input_schema", "output_schema", "authority", "commit_semantics"
                ) if key in tool})
        references = self.reference(expected, "input_reference", "input-reference.json", (
            "reference_text", "meaning", "reference_origin", "human_audio_review",
        ))
        boundary = self.reference(expected, "boundary_contract", "boundary-contract.json", (
            "expected_transcript_meaning", "expected_execution_assignment_meaning",
        ))
        return tuple(turns), tuple(requirements), tools, references, boundary

    def benchmark_requirements(self, turns):
        path = "expectations/required-changes.json"
        source = self.case_artifact(path, "expectations")
        if source is None or not isinstance(source.value, Mapping) or (
            type(source.value.get("schema_revision")) is not int or source.value["schema_revision"] != 2
        ):
            self.issue("invalid_requirement_document", "expected schema-2 required changes", path)
            self.requirements_complete = False
            return []
        rows = _array(source.value.get("required_changes"))
        checkpoints = tuple("after-" + turn["turn_id"] for turn in turns) + ("final",)
        requirements = []
        for row in rows:
            row = _mapping(row)
            name = row.get("id")
            checkpoint = row.get("checkpoint")
            unit = row.get("completion_unit_id")
            essential = row.get("essential_to_case")
            integration = row.get("integration")
            if (
                not is_text(name) or any(name == requirement.id for requirement in requirements)
                or checkpoint not in checkpoints or not is_text(row.get("description"))
                or "completion_unit_id" not in row or (unit is not None and not is_text(unit))
                or (unit is None and essential is not True)
                or type(essential) is not bool or type(integration) is not bool
            ):
                self.issue("invalid_requirement", "invalid or duplicate schema-2 requirement metadata", path)
                self.requirements_complete = False
                continue
            ref = EvidenceRef("case", path, "required_changes/" + name, source.ref.sha256, "authored")
            predicate = None
            try:
                predicate = parse_predicate(row.get("predicate"), checkpoint, checkpoints)
            except ValueError as exc:
                self.issue("invalid_benchmark_predicate", f"{name}: {exc}", path)
            if predicate is not None:
                for selector in predicate.selectors():
                    if selector.checkpoint is None and ("case", selector.path) not in self.artifacts:
                        self.case_artifact(selector.path, selector.path.split("/")[0])
            evidence = Evidence(ref, freeze({
                "id": name, "checkpoint": checkpoint, "description": row["description"],
            }), "application/json")
            requirements.append(Requirement(
                name, checkpoint, unit, essential, row["description"], "", evidence, predicate, integration,
            ))
        if not any(item.unit_id is not None for item in requirements):
            self.requirements_complete = False
            self.issue("no_meaningful_completion_unit", "benchmark case has no meaningful completion unit", path)
        return requirements

    def applicability(self, case):
        data = case.get("applicable_metrics")
        if self.case_schema != 2:
            return _mapping(data)
        if not isinstance(data, Mapping):
            self.issue("missing_metric_applicability", "schema-2 cases declare metrics by owner", "case.json")
            return {}
        result = {}
        for owner, metrics in data.items():
            if owner not in OWNERS or not isinstance(metrics, tuple) or not all(
                is_text(metric) and metric.startswith(owner + ".") for metric in metrics
            ) or len(set(metrics)) != len(metrics):
                self.issue("invalid_metric_applicability", f"invalid metric declaration for {owner}", "case.json")
                continue
            result[owner] = metrics
        return result

    def case_artifact(self, path, prefix, origin=None):
        if not is_text(path) or not path.startswith(prefix + "/"):
            self.issue("invalid_case_reference", f"expected a {prefix} reference", path)
            return None
        try:
            local = confined(self.roots["case"], path)
            expected_root = self.roots["case"] / prefix
            if not local.is_relative_to(expected_root):
                raise ValueError("reference resolves outside its declared directory")
        except (ValueError, OSError, RuntimeError) as exc:
            self.issue("invalid_case_reference", str(exc), path)
            return None
        return self.artifact("case", path, origin=origin)

    def verify_audio_metadata(self, metadata, evidence):
        if evidence is None:
            return False
        path = evidence.ref.path
        invalid = evidence.media_type != "audio/wav"
        if not invalid:
            with wave.open(BytesIO(evidence.value), "rb") as audio:
                rate, channels, frames = audio.getframerate(), audio.getnchannels(), audio.getnframes()
                actual = {
                    "sample_rate": rate, "channels": channels, "frames": frames,
                    "duration_ms": 1000 * frames / rate, "sha256": evidence.ref.sha256,
                }
                invalid = any(key in metadata and metadata[key] != value for key, value in actual.items())
                if metadata.get("format") == "wav/pcm_s16le" and audio.getsampwidth() != 2:
                    invalid = True
        if invalid:
            self.issue("audio_metadata_mismatch", "declared audio metadata disagrees with WAV evidence", path)
            self.artifacts.pop((evidence.ref.source, path), None)
            self.invalid_paths.add((evidence.ref.source, path))
        return not invalid

    def reference(self, expected, key, name, fields):
        path = expected.get(key)
        if path != "expectations/" + name:
            self.issue("invalid_case_reference", f"expected canonical {key} reference", "case.json")
            return {}
        source = self.case_artifact(path, "expectations")
        if source is None or not isinstance(source.value, Mapping):
            return {}
        result = {}
        for row in _array(source.value.get("turns")):
            row = _mapping(row)
            turn = row.get("turn_id")
            if not is_text(turn) or turn in result:
                self.issue("invalid_reference_turn", "missing or duplicate turn identity", path)
                continue
            projected = {field: row[field] for field in fields if is_text(row.get(field))}
            if self.case_schema == 2 and key == "input_reference" and "meaning_items" in row:
                items = _array(row["meaning_items"])
                if items and all(
                    isinstance(item, Mapping) and is_text(item.get("item_id"))
                    and is_text(item.get("description")) and type(item.get("essential")) is bool
                    for item in items
                ) and len({item["item_id"] for item in items}) == len(items):
                    projected["meaning_items"] = [
                        {field: item[field] for field in ("item_id", "description", "essential")}
                        for item in items
                    ]
                else:
                    self.issue("invalid_meaning_items", "input reference meaning items are invalid", path)
            result[turn] = freeze(projected)
        return result

    def validate_identity(self, case, manifest):
        self.case_schema = case.get("schema_revision")
        if type(self.case_schema) is not int or self.case_schema not in (1, 2):
            self.case_schema = None
            self.issue("unsupported_case_revision", "supported case schema revisions are 1 and 2", "case.json")
            self.case_valid = False
        if self.case_schema == 2 and case.get("collection_purpose") not in COLLECTION_PURPOSES:
            self.issue("invalid_collection_purpose", "schema-2 case needs a declared collection purpose", "case.json")
            self.case_valid = False
        if self.roots["run"] is None:
            if self.case_schema == 2 and case.get("collection_purpose") == "voice_agent_evaluator_benchmark":
                self.issue("benchmark_run_not_available", "no observed run was supplied for this benchmark task",
                           severity="warning")
            else:
                self.issue("run_not_available", "no run directory was supplied")
            self.run_valid = False
            return
        if (
            type(manifest.get("schema_revision")) is not int or manifest["schema_revision"] != self.case_schema
            or type(manifest.get("tool_contract_revision")) is not int or manifest["tool_contract_revision"] != 1
        ):
            self.issue("unsupported_run_revision", "run schema must match case schema and tool contract revision 1",
                       "manifest.json")
            self.run_valid = False
        fields = IDENTITY_FIELDS + (("evaluated_version",) if self.case_schema != 2 else ("collection_purpose",))
        for key in fields:
            valid = (
                type(case.get(key)) is int and case[key] > 0 if key == "case_revision"
                else is_text(case.get(key))
            )
            if not valid or type(case.get(key)) is not type(manifest.get(key)) or case.get(key) != manifest.get(key):
                self.issue("identity_mismatch", f"case and run do not share a valid {key}", "manifest.json")
                self.run_valid = False
        if self.case_schema == 2 and not is_text(manifest.get("evaluated_version")):
            self.issue("missing_evaluated_version", "run manifest must identify the actual evaluated version",
                       "manifest.json")
            self.run_valid = False
        if not is_text(manifest.get("run_id")) or not is_text(manifest.get("batch_id")):
            self.issue("missing_run_identity", "run_id and batch_id must be nonempty strings", "manifest.json")
            self.run_valid = False
        if manifest.get("execution_origin") not in ("live", "simulated"):
            self.issue("invalid_execution_origin", "execution_origin must be live or simulated", "manifest.json")
            self.run_valid = False
        else:
            self.run_origin = "measured" if manifest["execution_origin"] == "live" else "simulated"
        if manifest.get("sealed") is not True:
            self.issue("unsealed_run", "execution window has not been sealed", "manifest.json")
            self.run_valid = False
        if not isinstance(manifest.get("pending_operations"), tuple):
            self.issue("invalid_pending_operations", "pending_operations must be an array", "manifest.json")
            self.run_valid = False
        elif manifest["pending_operations"]:
            self.issue("pending_operations", "declared pending operations affect completion evidence",
                       "manifest.json", "warning")

    def run_artifacts(self, manifest):
        declarations = _mapping(manifest.get("channels"))
        for name in dict.fromkeys(CHANNELS + tuple(declarations)):
            status = _mapping(declarations.get(name)).get("status")
            if status in ("complete", "partial", "unavailable"):
                self.channels[name] = status
            else:
                self.issue("invalid_channel_declaration", f"missing or invalid {name} status", "manifest.json")
        hashes = _mapping(manifest.get("content_hashes"))
        if not hashes:
            self.issue("missing_content_hashes", "run did not seal its evidence hashes", "manifest.json")
        for path, expected in hashes.items():
            if path == "manifest.json":
                actual = self.artifacts["run", path].ref.sha256
                if expected != actual:
                    self.issue(
                        "manifest_self_digest_mismatch",
                        f"sealed manifest self-entry {expected!r} differs from file SHA-256 {actual}",
                        path, "warning",
                    )
                continue
            parts = PurePosixPath(path).parts if is_text(path) else ()
            if not parts or parts[0] not in RUN_ROOTS:
                self.issue("invalid_sealed_path", "sealed file falls outside the run evidence/results directories", path)
                continue
            try:
                local = confined(self.roots["run"], path)
                if self.case_schema == 2 and local != self.roots["run"] / relative_path(path):
                    raise ValueError("schema-2 run evidence cannot traverse a symlink")
                if local.relative_to(self.roots["run"]).parts[0] not in RUN_ROOTS:
                    raise ValueError("sealed file resolves outside evidence/results")
            except (OSError, ValueError, RuntimeError) as exc:
                self.issue("invalid_sealed_path", str(exc), path)
                self.invalid_paths.add(("run", path))
                self.scope_damage(path)
                continue
            data = self.bytes("run", path)
            if data is None:
                self.scope_damage(path)
            elif not isinstance(expected, str) or not HASH_PATTERN.fullmatch(expected) or sha256(data).hexdigest() != expected:
                self.issue("artifact_digest_mismatch", "file does not match its sealed SHA-256", path)
                self.invalid_paths.add(("run", path))
                self.scope_damage(path)
            else:
                self.artifact("run", path, data)
        for (source, path), evidence in tuple(self.artifacts.items()):
            prefix = "evidence/snapshots/final/"
            if source != "run" or not path.startswith(prefix):
                continue
            result = self.artifacts.get(("run", "results/" + path[len(prefix):]))
            if result is not None and result.ref.sha256 != evidence.ref.sha256:
                self.issue("snapshot_result_mismatch", "final snapshot and sealed result bytes disagree", path)
                self.artifacts.pop((source, path))
                self.invalid_paths.add((source, path))

    def inventory_run(self, manifest):
        hashes = _mapping(manifest.get("content_hashes"))
        if not hashes:
            self.run_valid = False
            return
        root = self.roots["run"]
        for prefix in ("results", "evidence/snapshots"):
            try:
                base = confined(root, prefix)
                if base != root / prefix:
                    raise ValueError("run collection directory traverses a symlink")
                if not base.is_dir():
                    continue
                entries = (base, *base.rglob("*"))
                for local in entries:
                    path = local.relative_to(root).as_posix()
                    if local.is_symlink() or local.resolve() != local:
                        self.issue("invalid_sealed_path", "schema-2 evidence cannot traverse a symlink", path)
                        self.invalid_paths.add(("run", path))
                    elif local.is_dir():
                        self.run_directories.add(path)
                    elif local.is_file() and path not in hashes:
                        self.issue("unsealed_run_artifact", "record contains an unsealed result or snapshot file", path)
                        self.invalid_paths.add(("run", path))
            except (OSError, ValueError, RuntimeError) as exc:
                self.issue("invalid_run_collection", str(exc), prefix)
                self.invalid_paths.add(("run", prefix))

    def events(self, manifest, turn_ids):
        path = "evidence/events.jsonl"
        evidence = self.artifacts.get(("run", path))
        if evidence is None:
            self.issue("events_unavailable", "event log is missing or failed its integrity check", path)
            for channel in self.channels.keys() - {"final_state", "checkpoints", "attachment_content"}:
                self.channels[channel] = "unavailable"
            return ()
        result, seen, invalid_components = [], set(), set()
        for line_no, line in enumerate(evidence.value.splitlines(), 1):
            component = None
            try:
                row = parse_json(line)
                if isinstance(row, dict):
                    component = row.get("component")
                    if self.simulated_event_path is None and (
                        row.get("origin") == "simulated" or (
                            row.get("type") == "usage" and _mapping(row.get("payload")).get("origin") == "simulated"
                        )
                    ):
                        self.simulated_event_path = f"{path}:{line_no}"
                event = self.event(row, line, line_no, seen, manifest, turn_ids)
            except (ValueError, TypeError, UnicodeError) as exc:
                self.issue("malformed_event", str(exc), f"{path}:{line_no}")
                invalid_components.add(component if is_text(component) else None)
            else:
                result.append(event)
                seen.add(event.event_id)
        for component in invalid_components:
            relevant = (
                (component + "_events", "tool_events", "usage") if component in COMPONENTS
                else self.channels.keys() - {"final_state", "checkpoints", "attachment_content"}
            )
            for channel in relevant:
                self.degrade(channel)
            if component == "gpt_live":
                self.degrade("transcript")
        self.validate_event_references(result)
        return tuple(result)

    def event(self, row, line, line_no, seen, manifest, turn_ids):
        if not isinstance(row, dict):
            raise ValueError("event must be an object")
        if row.get("case_id") != manifest.get("case_id") or row.get("run_id") != manifest.get("run_id"):
            raise ValueError("event identity does not match its run manifest")
        required = ("event_id", "turn_id", "component", "invocation_id", "type", "origin")
        if not all(is_text(row.get(name)) for name in required) or not isinstance(row.get("payload"), dict):
            raise ValueError("event fields or payload are malformed")
        if row["event_id"] in seen or row["turn_id"] not in turn_ids:
            raise ValueError("event identifier is duplicate or references an unknown turn")
        for key in ("parent_invocation_id", "call_id", "clock_id"):
            if row.get(key) is not None and not is_text(row[key]):
                raise ValueError(f"{key} must be a string")
        if row["type"] in ("tool_dispatch", "tool_return", "state_commit") and not is_text(row.get("call_id")):
            raise ValueError("tool/commit event must have a call_id")
        if row["origin"] not in ("simulated", "measured") or row["origin"] != self.run_origin:
            raise ValueError("event origin disagrees with execution origin")
        timestamp = row.get("timestamp_ms")
        if timestamp is not None and not is_number(timestamp):
            self.issue("invalid_timestamp", "timestamp_ms is not finite", f"evidence/events.jsonl:{line_no}")
            timestamp = None
        if row["type"] == "usage" and "origin" in row["payload"] and (
            row["payload"]["origin"] != row["origin"]
        ):
            raise ValueError("usage origin disagrees with event origin")
        payload = freeze(row["payload"])
        ref = EvidenceRef(
            "run", "evidence/events.jsonl", f"line:{line_no}:{row['event_id']}",
            sha256(line).hexdigest(), row["origin"],
        )
        return Event(
            row["event_id"], row["turn_id"], row["component"], row["invocation_id"],
            row.get("parent_invocation_id"), row["type"], timestamp, row.get("clock_id"),
            row.get("call_id"), payload, Evidence(ref, payload, "application/json"),
        )

    def validate_event_references(self, events):
        invocations = {event.invocation_id for event in events}
        anchors = {}
        for event in events:
            kind = event.kind
            if kind in ("assignment_received", "input_received"):
                anchors.setdefault(event.invocation_id, []).append(event)
            if event.parent_invocation_id and event.parent_invocation_id not in invocations:
                self.issue("invalid_parent_invocation", "event parent is absent", event.evidence.ref.selector)
                self.degrade(event.component + "_events")
            for key in ("artifact_ref", "audio_ref"):
                path = event.payload.get(key)
                if path is None:
                    continue
                source = "case" if key == "audio_ref" or event.component == "user" else "run"
                if kind == "snapshot":
                    prefix = f"evidence/snapshots/{event.payload.get('checkpoint')}/"
                    if not is_text(path) or path.rstrip("/") + "/" != prefix:
                        self.issue("invalid_snapshot_reference", "snapshot path and checkpoint disagree", event.evidence.ref.selector)
                        self.degrade("final_state" if event.payload.get("checkpoint") == "final" else "checkpoints")
                    continue
                if not is_text(path) or (source, path) not in self.artifacts:
                    self.issue("invalid_event_reference", f"{key} does not name valid sealed evidence: {path!r}", event.evidence.ref.selector)
                    if kind == "response_audio":
                        self.degrade("playback_audio")
        for invocation, input_events in anchors.items():
            if len(input_events) > 1:
                self.issue("duplicate_invocation_input", f"multiple local inputs for {invocation}")
                for event in input_events:
                    self.degrade(event.component + "_events")

    def audio_index(self, manifest):
        entries = {}
        for entry in _array(manifest.get("audio")):
            entry = _mapping(entry)
            segment = entry.get("segment_id")
            path = entry.get("artifact_ref")
            if not is_text(segment) or segment in entries or not is_text(path):
                self.issue("invalid_audio_declaration", "audio segment ID or artifact reference is invalid", "manifest.json")
                self.degrade("playback_audio")
                continue
            evidence = self.artifacts.get(("run", path))
            if evidence is None or evidence.media_type != "audio/wav":
                self.issue("invalid_audio_reference", "audio declaration does not identify a valid WAV", path)
                self.degrade("playback_audio")
                continue
            if not self.verify_audio_metadata(entry, evidence):
                self.degrade("playback_audio")
                continue
            entries[segment] = entry
        return entries

    def evidence_contract(self, identity, requirements):
        case_parent = self.roots["case"].parent
        if case_parent.name != "cases":
            return {}
        dataset_root = case_parent.parent
        try:
            path = confined(dataset_root, "evidence-requirements.json")
            if path != dataset_root / "evidence-requirements.json":
                return {}
            data = path.read_bytes()
            contract = _mapping(parse_json(data))
        except (OSError, ValueError, RuntimeError):
            return {}
        revision = contract.get("contract_revision")
        if contract.get("dataset_revision") != identity.get("dataset_revision") or (
            type(revision) is not int or revision <= 0
        ):
            return {}
        rows = _mapping(contract.get("cases")).get(identity.get("case_id"))
        expected = {(req.id, req.checkpoint, req.description) for req in requirements}
        if not expected or not isinstance(rows, list) or len(rows) != len(expected):
            return {}
        declared = {
            tuple(row.get(key) for key in ("predicate_id", "checkpoint", "expected"))
            for row in rows if isinstance(row, dict)
            and all(is_text(row.get(key)) for key in ("predicate_id", "checkpoint", "expected"))
        }
        if declared != expected:
            return {}
        return {"evidence_contract_revision": revision, "evidence_contract_sha256": sha256(data).hexdigest()}

    def load(self, *, benchmark=False):
        case = self.object("case", "case.json")
        manifest = self.object("run", "manifest.json") if self.roots["run"] is not None else {}
        if benchmark and (
            type(case.get("schema_revision")) is not int or case["schema_revision"] != 2
            or case.get("collection_purpose") != "voice_agent_evaluator_benchmark"
        ):
            self.issue("case_excluded_collection_purpose",
                       "live Codex benchmarks require a schema-2 voice_agent_evaluator_benchmark case", "case.json", "warning")
            self.roots["run"], manifest = None, {}
        elif benchmark and self.roots["run"] is not None:
            exclusion = benchmark_run_exclusion(manifest, case=case)
            if exclusion is not None:
                exclusion["case_id"] = case.get("case_id") if is_text(case.get("case_id")) else None
                self.issues.append(freeze(exclusion))
                self.roots["run"], manifest = None, {}
        if self.roots["run"] is None:
            self.artifacts.pop(("run", "manifest.json"), None)
        self.validate_identity(case, manifest)
        turns, requirements, tools, references, boundary = self.case_inputs(case)
        if manifest:
            self.run_artifacts(manifest)
            if self.case_schema == 2:
                self.inventory_run(manifest)
        events = self.events(manifest, {turn["turn_id"] for turn in turns}) if manifest else ()
        if benchmark and self.simulated_event_path is not None:
            self.issues.append(freeze({
                "code": "run_excluded_simulated_execution_evidence",
                "reason": "sealed execution evidence declares a simulated origin",
                "severity": "warning", "path": self.simulated_event_path,
                "run_id": manifest.get("run_id") if is_text(manifest.get("run_id")) else None,
            }))
            self.roots["run"], manifest, events = None, {}, ()
            self.run_valid = False
            self.artifacts = {key: value for key, value in self.artifacts.items() if key[0] != "run"}
        audio = self.audio_index(manifest)
        if any(
            not isinstance(operation, str) or not re.fullmatch(r"events:T[0-9]+:draft_commit", operation)
            for operation in _array(manifest.get("pending_operations"))
        ):
            self.degrade("final_state")
        clocks = _mapping(manifest.get("clock_mappings"))
        mappings = {}
        for clock, mapping in clocks.items():
            mapping = _mapping(mapping)
            if mapping.get("target_clock_id") == manifest.get("clock_id") and is_number(mapping.get("offset_ms")):
                mappings[clock] = mapping["offset_ms"]
            else:
                self.issue("invalid_clock_mapping", f"invalid mapping for {clock}", "manifest.json")
        case_file = self.artifacts.get(("case", "case.json"))
        run_file = self.artifacts.get(("run", "manifest.json"))
        identity = {key: manifest[key] for key in RUN_FIELDS if key in manifest}
        case_fields = IDENTITY_FIELDS + ("family", "language")
        if self.case_schema == 1:
            case_fields += ("evaluated_version",)
        for key in case_fields:
            if type(case.get(key)) is int if key == "case_revision" else is_text(case.get(key)):
                identity[key] = case[key]
        for key in IDENTITY_FIELDS + ("run_id", "batch_id", "family", "language", "evaluated_version"):
            value = identity.get(key)
            valid = type(value) is int if key == "case_revision" else is_text(value)
            if not valid:
                identity.pop(key, None)
        identity["collection_purpose"] = (
            case.get("collection_purpose") if self.case_schema == 2 and case.get("collection_purpose") in COLLECTION_PURPOSES
            else "evaluator_validation" if self.case_schema == 1
            else manifest.get("collection_purpose") if manifest.get("collection_purpose") in COLLECTION_PURPOSES
            else "unknown"
        )
        identity["case_schema_revision"] = self.case_schema
        identity["attempted"] = self.roots["run"] is not None
        identity["run_available"] = self.case_valid and self.run_valid
        identity["case_sha256"] = case_file.ref.sha256 if case_file else None
        identity["run_manifest_sha256"] = run_file.ref.sha256 if run_file else None
        if benchmark:
            identity.update(self.evidence_contract(identity, requirements))
        return Record(
            freeze(identity), identity.get("family"), requirements, turns, freeze(references),
            freeze(boundary), freeze(tools), freeze(self.applicability(case)),
            freeze(self.channels), events, MappingProxyType(dict(self.artifacts)),
            run_file.ref if run_file else None, case_file.ref if case_file else None,
            freeze(audio), manifest.get("clock_id") if is_text(manifest.get("clock_id")) else None, freeze(mappings),
            self.case_valid and self.run_valid, manifest.get("sealed") is True,
            _array(manifest.get("pending_operations")), frozenset(self.invalid_paths),
            tuple(self.issues), self.case_schema, frozenset(self.run_directories), self.requirements_complete,
        )


def _mapping(value):
    return value if isinstance(value, Mapping) else {}


def _array(value):
    return value if isinstance(value, tuple) else ()


def load_record(case_dir, run_dir, *, benchmark=False) -> Record:
    return _Loader(case_dir, run_dir).load(benchmark=benchmark)
