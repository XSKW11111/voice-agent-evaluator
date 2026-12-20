"""Compare the end-to-end findings in two saved live benchmark reports."""

from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path

from .comparison_html import render_comparison_html
from .judge import canonical
from .model import SCALES, UNKNOWN
from .predicate_spec import relative_path
from .records import HASH_PATTERN, is_number, is_text, parse_json
from .report import permitted_destination
from .report_contract import validate_report

TASK_ORDER = {status: index for index, status in enumerate(SCALES["completion"]) if status != UNKNOWN}
CHECK_STATUS = {True: "verified", False: "unmet", None: UNKNOWN}
CHECK_ORDER = {"unmet": 0, "verified": 1}
REVISIONS = ("grader_revision", "rubric_revision")
RUN_FIELDS = (
    "case_revision", "case_sha256", "run_id", "run_manifest_sha256", "evaluated_version", "batch_id",
    "target_system", "execution_origin", "tool_contract_revision", "evidence_contract_revision", "evidence_contract_sha256",
)


def _object(value):
    return value if isinstance(value, dict) else {}


def _objects(value, field):
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise ValueError(f"{field} must be an array of objects")
    return value


def _digest(value):
    return isinstance(value, str) and HASH_PATTERN.fullmatch(value) is not None


def _judge_digest(config):
    if not isinstance(config, dict) or not is_text(config.get("origin")) or (
        not isinstance(config.get("capabilities"), list)
        or not all(is_text(item) for item in config["capabilities"])
    ):
        return None
    if config["origin"] not in ("measured", "unavailable"):
        return None
    config = {**config, "capabilities": sorted(config["capabilities"])}
    if config == {"origin": "unavailable", "adapter_id": "unconfigured", "capabilities": []}:
        config["adapter_id"] = None
    if config["origin"] == "measured" and not is_text(config.get("adapter_id")):
        return None
    return sha256(canonical(config)).hexdigest()


def _side(path):
    data = path.read_bytes()
    report = _object(parse_json(data))
    identity = _object(report.get("identity"))
    if type(identity.get("report_schema_revision")) is not int or identity["report_schema_revision"] not in {1, 2}:
        raise ValueError("expected a saved evaluator report with report_schema_revision 1 or 2")
    validate_report(report)
    if identity.get("evaluation_scope") != "codex_live_benchmark":
        raise ValueError("comparison inputs must be live Codex benchmark reports")
    source = {
        "report_sha256": sha256(data).hexdigest(),
        "report_schema_revision": identity["report_schema_revision"],
        "evaluation_scope": identity["evaluation_scope"],
        "suite": identity.get("suite") if is_text(identity.get("suite")) else None,
        **{key: identity[key] if is_text(identity.get(key)) else None for key in REVISIONS},
        "judge_configuration_sha256": _judge_digest(identity.get("judge_configuration")),
    }
    records = defaultdict(list)
    for row in _objects(identity.get("records"), "identity.records"):
        key = (row.get("dataset_revision"), row.get("case_id"))
        if not all(is_text(item) for item in key):
            raise ValueError("benchmark record is missing its dataset_revision or case_id")
        records[key].append(row)
    end_to_end = report.get("end_to_end")
    completions, unlinked = defaultdict(list), set()
    missing_dataset = set()
    if end_to_end is not None:
        for row in _objects(_object(end_to_end).get("task_completion"), "end_to_end.task_completion"):
            case_id, run_id = row.get("case_id"), row.get("run_id")
            dataset = row.get("dataset_revision")
            if not is_text(case_id):
                raise ValueError("task completion is missing its case_id")
            if not is_text(run_id):
                unlinked.add(case_id)
            elif not is_text(dataset):
                missing_dataset.add((case_id, run_id))
            else:
                completions[dataset, case_id, run_id].append(row)
    source["evaluated_versions"] = sorted({
        row["evaluated_version"] for group in records.values() for row in group
        if row.get("attempted") is True and is_text(row.get("evaluated_version"))
    })
    return {
        "source": source, "records": records, "completions": completions, "unlinked": unlinked,
        "missing_dataset": missing_dataset,
    }


def _record_identity(row):
    return {
        key: row[key] for key in RUN_FIELDS
        if is_text(row.get(key)) or type(row.get(key)) is int
    } | {"attempted": row.get("attempted") is True, "run_available": row.get("run_available") is True}


def _attempt(side, key):
    records = side["records"].get(key, [])
    attempted = [row for row in records if row.get("attempted") is True]
    if not records:
        return None, "case_missing"
    if not attempted:
        return None, "case_unattempted"
    if len(attempted) != 1:
        return None, "multiple_attempts"
    row = attempted[0]
    eligible = (
        row.get("collection_purpose") == "voice_agent_evaluator_benchmark"
        and type(row.get("schema_revision")) is int and row["schema_revision"] == 2
        and type(row.get("case_schema_revision")) is int and row["case_schema_revision"] == 2
        and row.get("execution_origin") == "live" and row.get("target_system") == "codex"
        and row.get("run_available") is True and row.get("sealed") is True
        and all(is_text(row.get(field)) for field in ("run_id", "evaluated_version"))
    )
    return (row, None) if eligible else (None, "attempt_ineligible")


def _completion(side, key, record):
    dataset, case_id = key
    run_id = record["run_id"]
    linked = side["completions"].get((dataset, case_id, run_id), [])
    if len(linked) > 1:
        return None, "multiple_task_completions"
    if not linked:
        if (case_id, run_id) in side["missing_dataset"]:
            return None, "task_completion_missing_dataset_revision"
        reason = "task_completion_missing_run_id" if case_id in side["unlinked"] else "task_completion_missing"
        return None, reason
    return linked[0], None


def _incompatible(baseline, candidate, sources):
    mismatches = []
    for field in ("case_revision", "tool_contract_revision", "evidence_contract_revision"):
        values = baseline.get(field), candidate.get(field)
        if not all(type(value) is int and value > 0 for value in values):
            mismatches.append(field + "_unavailable")
        elif values[0] != values[1]:
            mismatches.append(field + "_mismatch")
    for field in ("case_sha256", "evidence_contract_sha256"):
        values = baseline.get(field), candidate.get(field)
        if not all(_digest(value) for value in values):
            mismatches.append(field + "_unavailable")
        elif values[0] != values[1]:
            mismatches.append(field + "_mismatch")
    for field in (*REVISIONS, "judge_configuration_sha256"):
        values = sources["baseline"][field], sources["candidate"][field]
        if not all(is_text(value) for value in values):
            mismatches.append(field + "_unavailable")
        elif values[0] != values[1]:
            mismatches.append(field + "_mismatch")
    return mismatches


def _revisions_match(row, source):
    return all(row.get(key) == source[key] for key in REVISIONS)


def _evidence_refs(value):
    refs = []
    for ref in value if isinstance(value, list) else ():
        row = _object(ref)
        if not all(isinstance(row.get(field), str) for field in ("source", "path", "selector", "origin")):
            continue
        try:
            relative_path(row["path"])
        except ValueError:
            continue
        if not _digest(row.get("sha256")):
            continue
        refs.append({field: row[field] for field in ("source", "path", "selector", "sha256", "origin")})
    return refs


def _bounded_value(value):
    if value is None or type(value) is bool or is_number(value) or value == []:
        return True
    if isinstance(value, str):
        return len(value) <= 160
    if not isinstance(value, dict):
        return False
    if set(value) == {"availability"}:
        return value["availability"] in ("absent", "unavailable")
    return bool(value) and set(value) <= {"count", "sha256"} and (
        "count" not in value or type(value["count"]) is int and value["count"] >= 0
    ) and ("sha256" not in value or _digest(value["sha256"]))


def _observation(row, status):
    observation = _object(row.get("observation"))
    values = _object(observation.get("values"))
    if status != UNKNOWN and observation.get("availability") == "known" and values and all(
        len(key) <= 160 and _bounded_value(value) for key, value in values.items()
    ):
        return {"availability": "known", "values": values}
    return {
        "availability": "unavailable",
        "reason": row["reason"] if status == UNKNOWN else "Source report has no bounded observation for this finding.",
    }


def _finding(row, status):
    return {"status": status, "reason": row["reason"], "evidence": _evidence_refs(row.get("evidence"))}


def _transition(baseline, candidate, order):
    if baseline == candidate:
        return "unchanged"
    if UNKNOWN in (baseline, candidate):
        return "evidence_transition"
    return "improvement" if order[candidate] > order[baseline] else "regression"


def _check_index(completion):
    index = defaultdict(list)
    for check in _objects(completion.get("required_changes"), "task_completion.required_changes"):
        key = check.get("requirement_id"), check.get("checkpoint")
        if not all(is_text(item) for item in key):
            raise ValueError("required change is missing its requirement_id or checkpoint")
        index[key].append(check)
    return index


def _check_conflict(checks, source):
    if not checks:
        return "requirement_missing"
    if len(checks) != 1:
        return "multiple_requirement_findings"
    row = checks[0]
    if not _revisions_match(row, source):
        return "requirement_grading_revision_mismatch"
    if "value" not in row or type(row["value"]) not in (bool, type(None)) or not all(
        is_text(row.get(key)) for key in ("description", "reason")
    ):
        return "requirement_finding_invalid"
    return None


def _requirement_digest(row):
    return next((
        ref["sha256"] for ref in _evidence_refs(row.get("evidence"))
        if ref["source"] == "case" and ref["path"] == "expectations/required-changes.json"
        and ref["selector"] == "required_changes/" + row["requirement_id"]
    ), None)


def _compare_checks(baseline, candidate, sources):
    left, right = _check_index(baseline), _check_index(candidate)
    pairs, excluded = [], []
    for key in sorted(left.keys() | right.keys()):
        identifier = dict(zip(("requirement_id", "checkpoint"), key))
        reasons = {
            name: reason for name, index in (("baseline", left), ("candidate", right))
            if (reason := _check_conflict(index.get(key), sources[name])) is not None
        }
        if reasons:
            excluded.append({**identifier, "reasons": reasons})
            continue
        before, after = left[key][0], right[key][0]
        if any(before.get(field) != after.get(field) for field in (
            "description", "completion_unit_id", "essential_to_case",
        )):
            excluded.append({**identifier, "reasons": {"pair": "requirement_expectation_mismatch"}})
            continue
        before_digest, after_digest = _requirement_digest(before), _requirement_digest(after)
        if before_digest is None or after_digest is None or before_digest != after_digest:
            excluded.append({**identifier, "reasons": {"pair": "requirement_definition_unavailable_or_changed"}})
            continue
        pair = {**identifier, "expected": before["description"]}
        for side, row in (("baseline", before), ("candidate", after)):
            status = CHECK_STATUS[row["value"]]
            pair[side] = {**_finding(row, status), "observation": _observation(row, status)}
        pair["transition"] = _transition(pair["baseline"]["status"], pair["candidate"]["status"], CHECK_ORDER)
        pairs.append(pair)
    return pairs, excluded


def _task_finding(completion, case_id, source):
    row = _object(completion.get("case_grade"))
    status = row.get("category")
    if not is_text(status) or status not in SCALES["completion"] or not is_text(row.get("reason")) or (
        row.get("metric_id") != "e2e.task_completion" or row.get("owner") != "e2e"
        or row.get("dimension") != "end_to_end" or row.get("scale") != "completion"
        or _object(row.get("scope")).get("case_id") != case_id or not _revisions_match(row, source)
    ):
        return None
    return _finding(row, status)


def _distributions(pairs):
    cohorts = defaultdict(list)
    for pair in pairs:
        if pair["task"]["transition"] is not None:
            key = (pair["dataset_revision"], pair["baseline"]["evaluated_version"], pair["candidate"]["evaluated_version"])
            cohorts[key].append(pair)
    result = []
    for (dataset, baseline, candidate), cohort in sorted(cohorts.items()):
        counts = {name: Counter(pair["task"][name]["status"] for pair in cohort) for name in ("baseline", "candidate")}
        result.append({
            "dataset_revision": dataset, "baseline_version": baseline, "candidate_version": candidate,
            "denominator": len(cohort),
            "categories": {
                status: {
                    "baseline_count": counts["baseline"][status], "candidate_count": counts["candidate"][status],
                    "delta_percentage_points": round(100 * (counts["candidate"][status] - counts["baseline"][status]) / len(cohort), 4),
                }
                for status in SCALES["completion"]
            },
            "transitions": dict(Counter(pair["task"]["transition"] for pair in cohort)),
        })
    return result


def compare_reports(baseline_report, candidate_report):
    """Read source reports without opening any referenced run or evidence artifacts."""
    sides = {"baseline": _side(Path(baseline_report)), "candidate": _side(Path(candidate_report))}
    sources = {name: side["source"] for name, side in sides.items()}
    cases, coverage = [], []
    for key in sorted(sides["baseline"]["records"].keys() | sides["candidate"]["records"].keys()):
        dataset_revision, case_id = key
        identifier = {"dataset_revision": dataset_revision, "case_id": case_id}
        entry = {**identifier, **{
            name: [_record_identity(row) for row in side["records"].get(key, [])] for name, side in sides.items()
        }, "reasons": {}}
        coverage.append(entry)
        attempts = {}
        for name, side in sides.items():
            attempts[name], reason = _attempt(side, key)
            if reason is not None:
                entry["reasons"][name] = reason
        if entry["reasons"]:
            continue
        mismatches = _incompatible(attempts["baseline"], attempts["candidate"], sources)
        if mismatches:
            entry["reasons"]["pair"] = mismatches
            continue
        completions = {}
        for name, side in sides.items():
            completions[name], reason = _completion(side, key, attempts[name])
            if reason is not None:
                entry["reasons"][name] = reason
        if entry["reasons"]:
            continue
        checks, excluded = _compare_checks(completions["baseline"], completions["candidate"], sources)
        task = {name: _task_finding(row, case_id, sources[name]) for name, row in completions.items()}
        if not all(task.values()):
            entry["reasons"]["pair"] = ["task_completion_finding_invalid"]
        elif excluded or not checks or any(row.get("requirements_complete") is False for row in completions.values()):
            entry["reasons"]["pair"] = ["requirements_not_fully_paired"]
        task["transition"] = (
            None if entry["reasons"] else _transition(task["baseline"]["status"], task["candidate"]["status"], TASK_ORDER)
        )
        cases.append({
            **identifier, **{name: _record_identity(attempt) for name, attempt in attempts.items()},
            "task": task, "requirements": checks, "requirement_coverage": excluded,
        })
    distributions = _distributions(cases)
    return {
        "comparison_schema_revision": 1, "sources": sources, "cases": cases,
        "coverage": {
            "requested_cases": {name: len(side["records"]) for name, side in sides.items()},
            "attempted_cases": {
                name: sum(any(row.get("attempted") is True for row in rows) for rows in side["records"].values())
                for name, side in sides.items()
            },
            "comparable_cases": sum(row["denominator"] for row in distributions),
            "comparable_requirements": sum(len(pair["requirements"]) for pair in cases),
            "cases": coverage,
        },
        "task_category_deltas": distributions,
    }


def write_comparison(baseline_report, candidate_report, directory):
    destination = permitted_destination(directory, (baseline_report, candidate_report))
    comparison = compare_reports(baseline_report, candidate_report)
    outputs = {
        "comparison.json": json.dumps(comparison, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
        "comparison.html": render_comparison_html(comparison),
    }
    destination.mkdir()
    for name, content in outputs.items():
        with (destination / name).open("x", encoding="utf-8") as file:
            file.write(content)
    return destination
