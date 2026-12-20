from collections import Counter
from collections.abc import Mapping
from pathlib import Path

from .judge import Grader, RecordingJudge
from .metrics import METRICS, applicability, component_quality, e2e_quality, participation, reduce_occurrences
from .model import Judgment, Measurement, OWNERS, REVISION, RUBRIC_REVISION, UNKNOWN, origins, plain
from .records import load_record
from .report import section, task_evidence_content
from .requirements import classify, evaluate_requirements
from .telemetry import component_timings, e2e_timings, optional_cost, usage

SUITES = ("all",) + OWNERS
NAMES = {"gpt_live": "gpt_live", "execution_agent": "execution_agent", "subagent": "subagents"}
EFFICIENCY = {
    "gpt_live": ("invocation_latency", "token_usage"),
    "execution_agent": ("invocation_latency", "tool_latency", "subagent_wait_latency", "token_usage"),
    "subagent": ("invocation_latency", "tool_latency", "token_usage"),
}


def _quality_group(items):
    return {
        "case_grade": reduce_occurrences(items).report(),
        "occurrences": [item.report() for item in items],
    }


def _input_modality(record):
    config = record.identity.get("agent_configuration", {})
    if isinstance(config, Mapping) and isinstance(config.get("input_modality"), str):
        return config["input_modality"]
    modalities = {"text" if "text_ref" in turn else "voice" for turn in record.turns}
    return next(iter(modalities)) if len(modalities) == 1 else "mixed" if modalities else None


def _collector_result(record):
    artifact = record.artifact("run", "evidence/metrics/collectors.json")
    if artifact is None:
        return None
    raw = plain(artifact.value)
    if not isinstance(raw, dict) or type(raw.get("version")) is not int or raw["version"] != 1 or (
        raw.get("run_id") != record.identity.get("run_id")
    ) or not isinstance(raw.get("collectors"), dict):
        return None
    entries = {
        name: item for name, item in raw["collectors"].items()
        if isinstance(item, dict) and isinstance(item.get("observations", {}), dict)
    }
    return {
        **{key: record.identity.get(key) for key in ("case_id", "dataset_revision", "case_revision", "run_id")},
        "evidence": artifact.ref.report(), "collectors": entries,
    }


def timeline_record(record):
    return {
        **{key: record.identity.get(key) for key in ("case_id", "dataset_revision", "run_id")},
        "events": [
            {"event_id": event.event_id, "turn_id": event.turn_id, "type": event.kind,
             "component": event.component, "clock_id": event.clock_id, "at_ms": event.timestamp_ms,
             "invocation_id": event.invocation_id, "call_id": event.call_id}
            for event in record.events
        ],
    }


def _record(record, owners, judge, *, include_evidence_content):
    identity = {**plain(record.identity), "input_modality": _input_modality(record)}
    results = {}
    if not identity["attempted"]:
        return identity, results, (), ()
    grader = Grader(record, judge)
    for owner in owners:
        covered, invocations = participation(record, owner)
        limits = {}
        for metric in METRICS[owner]:
            applicable, reason = applicability(record, owner, metric)
            if not applicable:
                limits[f"{owner}.{metric.name}"] = reason
        completion = []
        if owner == "e2e":
            checks = evaluate_requirements(record, grader)
            findings = tuple(check.finding for check in checks)
            status, reason, units = classify(findings)
            if not record.requirements_complete and not any(
                finding.value is False and finding.requirement.essential for finding in findings
            ):
                status, reason = UNKNOWN, "the case requirement contract is incomplete"
            refs = tuple(dict.fromkeys(ref for outcome in findings for ref in outcome.evidence))
            task = Judgment(
                owner, "e2e.task_completion", "completion", {"case_id": identity.get("case_id")},
                status, reason, refs, method="requirement_classification",
                origin=origins(ref for ref in refs if ref.source != "case"),
            )
            counts = Counter(outcome.value for outcome in findings)
            completion.append({
                "case_id": identity.get("case_id"),
                "dataset_revision": identity.get("dataset_revision"),
                "case_grade": task.report(),
                "run_id": identity.get("run_id"),
                "requirements_complete": record.requirements_complete,
                "required_changes": [check.report() for check in checks],
                "completion_units": units,
                "requirement_counts": {"true": counts[True], "false": counts[False], "unknown": counts[None]},
            })
            if include_evidence_content and record.eligible:
                completion[-1]["evidence_content"] = task_evidence_content(
                    record, completion[-1]["required_changes"],
                )
            quality = e2e_quality(record, grader, checks)
            measure = usage(record, owner)
            efficiency = e2e_timings(record, checks) + [measure, optional_cost(measure)]
        else:
            quality = component_quality(record, grader, owner, covered, invocations)
            assignment = quality.pop(f"{owner}.assignment_completion", ())
            if assignment:
                completion.append({"case_id": identity.get("case_id"), **_quality_group(assignment)})
            efficiency = []
            for invocation in invocations:
                efficiency += component_timings(record, owner, invocation)
                if owner == "subagent":
                    efficiency.append(usage(record, owner, invocation))
            if owner != "subagent":
                efficiency.append(usage(record, owner))
            if covered == "unknown":
                present = {item.metric_id for item in efficiency}
                efficiency += [
                    Measurement(owner, f"{owner}.{name}", {}, "unavailable", "component boundary is unavailable")
                    for name in EFFICIENCY[owner] if f"{owner}.{name}" not in present
                ]
        results[owner] = {
            "participation": covered, "invocations": invocations, "limits": limits,
            "completion": completion,
            "quality": {key: _quality_group(items) for key, items in quality.items() if items},
            "efficiency": [{**item.report(), "run_id": identity.get("run_id"),
                            "dataset_revision": identity.get("dataset_revision")} for item in efficiency],
            "transcriptions": [item.report() for (entry_owner, _), item in grader.transcriptions.items()
                               if entry_owner == owner],
        }
    issues = [
        {"case_id": identity.get("case_id"), "run_id": identity.get("run_id"), **plain(issue)}
        for issue in grader.issues
    ]
    return identity, results, issues, tuple(grader.usage)


def _benchmark_records(records):
    candidates = [
        record for record in records
        if record.case_schema == 2 and record.identity["collection_purpose"] == "voice_agent_evaluator_benchmark"
    ]

    def case_key(record):
        return tuple(record.identity.get(field) for field in ("dataset_revision", "case_id", "case_revision"))

    available = {case_key(record) for record in candidates if record.eligible}
    attempted = {case_key(record) for record in candidates if record.identity["attempted"]}
    requested = set()
    for record in candidates:
        key = case_key(record)
        if key in available and not record.eligible:
            continue
        if not record.identity["attempted"]:
            if key in attempted or key in requested:
                continue
            requested.add(key)
        yield record


def _evaluate_many(pairs, suite, judge, *, benchmark, catalog=False, include_evidence_content=False, allow_empty=False):
    if suite not in SUITES:
        raise ValueError(f"invalid evaluation suite {suite!r}")
    records = [load_record(Path(case), Path(run) if run is not None else None, benchmark=benchmark)
               for case, run in pairs]
    if not records and not allow_empty:
        raise ValueError("provide at least one case/run pair")
    candidates = records
    if benchmark:
        records = list(_benchmark_records(candidates))
    selected = {id(record) for record in records}
    record_issues = [
        {"case_id": record.identity.get("case_id"), "run_id": record.identity.get("run_id"), **plain(issue)}
        for record in candidates for issue in record.issues
        if issue["code"] != "benchmark_run_not_available" or id(record) in selected
    ]
    seen = set()
    version_fields = () if catalog else ("evaluated_version", "batch_id")
    for record in records:
        identity = record.identity
        if not identity["attempted"]:
            continue
        key = tuple(identity.get(field) for field in (
            "collection_purpose", "dataset_revision", "case_id", *version_fields,
        ))
        if all(item is not None for item in key) and key in seen:
            reason = "in the benchmark inventory" if catalog else "in the same evaluation batch and version"
            raise ValueError(f"duplicate case {key[2]!r} {reason}")
        if all(item is not None for item in key):
            seen.add(key)
    owners = OWNERS if suite == "all" else (suite,)
    results = [
        _record(record, owners, judge, include_evidence_content=include_evidence_content)
        for record in records
    ]
    identities = [identity for identity, _, _, _ in results]
    report = {}
    if "e2e" in owners:
        report["end_to_end"] = section(
            "e2e", [(identity, data["e2e"]) for identity, data, _, _ in results if "e2e" in data],
        )
    if any(owner != "e2e" for owner in owners):
        report["components"] = {
            NAMES[owner]: section(
                owner, [(identity, data[owner]) for identity, data, _, _ in results if owner in data],
            )
            for owner in owners if owner != "e2e"
        }
    default_config = {
        "adapter_id": getattr(judge, "adapter_id", None),
        "origin": getattr(judge, "origin", "unavailable"),
        "capabilities": sorted(getattr(judge, "capabilities", ())),
    }
    report["identity"] = {
        "report_schema_revision": 1, "suite": suite, "grader_revision": REVISION,
        "rubric_revision": RUBRIC_REVISION, "records": identities,
        "evaluation_scope": "codex_live_benchmark" if benchmark else "evaluator_validation",
        "judge_configuration": plain(getattr(judge, "configuration", default_config)),
    }
    report["collection_coverage"] = _collection_coverage(report["identity"]["records"])
    report["evaluation_issues"] = record_issues + [issue for _, _, issues, _ in results for issue in issues]
    judge_records = [dict(item, case_id=identity.get("case_id"))
                     for identity, _, _, items in results for item in items]
    report["judge_usage"] = {
        "availability": "known" if judge_records else "unavailable",
        "records": judge_records,
        "cost": {
            "availability": "unavailable", "reason": "no complete evaluator-judge billing total is supplied",
        },
    }
    if "e2e" in owners:
        report["timeline"] = [timeline_record(record) for record in records if record.eligible]
        report["collector_results"] = [
            collected for record in records if record.eligible and record.sealed
            if (collected := _collector_result(record)) is not None
        ]
    return report


def _collection_coverage(records):
    collections = {}
    for index, identity in enumerate(records):
        key = identity.get("collection_purpose"), identity.get("dataset_revision")
        sets = collections.setdefault(key, {"requested": set(), "attempted": set(), "available": set(),
                                            "attempted_runs": 0, "available_runs": 0})
        case_id = identity.get("case_id", index)
        sets["requested"].add(case_id)
        if identity["attempted"]:
            sets["attempted"].add(case_id)
            sets["attempted_runs"] += 1
        if identity["run_available"]:
            sets["available"].add(case_id)
            sets["available_runs"] += 1
    return [{
        "collection_purpose": purpose, "dataset_revision": revision,
        "requested_case_count": len(counts["requested"]), "attempted_case_count": len(counts["attempted"]),
        "available_case_count": len(counts["available"]), "attempted_run_count": counts["attempted_runs"],
        "available_run_count": counts["available_runs"],
    } for (purpose, revision), counts in collections.items()]


def _evaluate_benchmark(pairs, suite, judge, *, catalog=False, include_evidence_content=False, allow_empty=False):
    recording_only = isinstance(judge, RecordingJudge) and judge.delegate is None
    if judge is not None and not recording_only and getattr(judge, "origin", None) != "measured":
        raise ValueError("live Codex benchmark judging requires a measured adapter")
    return _evaluate_many(
        pairs, suite, judge, benchmark=True, catalog=catalog,
        include_evidence_content=include_evidence_content, allow_empty=allow_empty,
    )


def evaluate_many(pairs, suite="all", judge=None):
    """Evaluate only attempts in the live Codex benchmark."""
    return _evaluate_benchmark(pairs, suite, judge)


def _evaluate_fixtures(pairs, suite="all", judge=None, *, include_evidence_content=False):
    """Exercise grading mechanics with engineering fixtures and replay adapters."""
    return _evaluate_many(pairs, suite, judge, benchmark=False, include_evidence_content=include_evidence_content)


def _evaluate_fixture(case_dir, run_dir, suite="all", judge=None):
    return _evaluate_fixtures(((case_dir, run_dir),), suite, judge)


def evaluate(case_dir, run_dir, suite="all", judge=None):
    """Return a report for one case and one sealed execution directory without writing files."""
    return evaluate_many(((case_dir, run_dir),), suite, judge)
