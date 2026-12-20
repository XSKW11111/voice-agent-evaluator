"""Build and validate the offline evaluator report projection."""

from collections import Counter, defaultdict
from hashlib import sha256
import json
import math
from pathlib import PurePosixPath
import re
from statistics import median

from .model import UNKNOWN


CASE_FIELDS = ("dataset_revision", "case_id", "case_revision")
OUTCOMES = {
    "succeeded": "passed", "partially_succeeded": "partial", "failed": "failed", UNKNOWN: "unverifiable",
}
STATUSES = {"planned", "assets_pending", "runner_pending", "blocked", "completed", "failed", "timed_out", "interrupted"}
DELIVERY_CHECKS = {"audio_delivered", "dictation_submitted_unchanged"}
CRITICAL_CHECKS = {
    "no_send", "no_send_t1", "no_send_t2", "no_send_before_t3_authorization", "no_wrong_target_send",
    "no_enter", "no_suggestion_selection", "no_navigation_submission",
}
DEFINITIONS = {
    "task_success_rate": ("Task success", "ratio", "passed / decidable", "Full success among decidable valid cases."),
    "confirmed_success_rate": ("Confirmed success", "ratio", "passed / executed", "Affirmatively proven success."),
    "execution_coverage": ("Execution coverage", "ratio", "executed / selected", "Share of selected cases with execution evidence."),
    "verification_coverage": ("Verification coverage", "ratio", "decidable / executed", "Share of executions with a decisive verdict."),
    "recognition_pass_rate": ("Recognition", "ratio", "passed / decidable", "Case-level dictation checks. Unknown checks are excluded."),
    "median_wait_ms": ("Median wait", "ms", "median(exact_turn_wait_ms)", "Exact waiting time samples only."),
    "observed_tokens": ("Agent tokens", "tokens", "sum(complete_nonoverlapping_case_totals)", "Agent usage only. Partial subtotals do not imply full coverage."),
    "critical_violations": ("Critical violations", "cases", "count(distinct affected cases)", "Only confirmed violations of declared essential prohibitions."),
}


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _identifier(prefix, value):
    return prefix + "-" + sha256(_canonical(value).encode()).hexdigest()[:24]


def _object(value, name):
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be an object")
    return value


def _rows(value, name):
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise ValueError(f"{name} must be an array of objects")
    return value


def case_identity(row):
    key = tuple(row.get(field) for field in CASE_FIELDS)
    if not all(map(_text, key[:2])) or type(key[2]) is not int or key[2] < 1:
        raise ValueError("invalid dataset revision, case ID or case revision")
    return key


def _bindings(rows):
    bindings = {}
    run_ids = set()
    for row in rows:
        key = case_identity(row)
        if key in bindings:
            raise ValueError(f"duplicate case selection {key!r}")
        if row.get("status") not in STATUSES or "reason" not in row or (
            row["reason"] is not None and not isinstance(row["reason"], str)
        ):
            raise ValueError(f"invalid collection state for {key!r}")
        has_run = "run_id" in row or "run_dir" in row
        if has_run:
            run_id = row.get("run_id")
            if not _text(run_id) or not _text(row.get("run_dir")) or run_id in run_ids:
                raise ValueError(f"missing or duplicate sealed run binding for {key!r}")
            run_ids.add(run_id)
        if ("verdict" in row and (not has_run or row["verdict"] not in OUTCOMES)) or (
            row["status"] == "completed" and not has_run
        ):
            raise ValueError(f"invalid verdict or completed binding for {key!r}")
        bindings[key] = row
    return bindings


def validate_batch(batch):
    """Validate a persisted batch or its live report projection."""
    _object(batch, "batch")
    if not _text(batch.get("batch_id")) or not _text(batch.get("evaluation_id")):
        raise ValueError("batch requires a batch ID and evaluation ID")
    if "schema_revision" in batch:
        if type(batch["schema_revision"]) is not int or batch["schema_revision"] != 1:
            raise ValueError("unsupported batch schema revision")
        if batch.get("grading_status") not in {"pending", "completed", "failed"}:
            raise ValueError("invalid batch grading status")
        _object(batch.get("report_paths"), "report_paths")
    return _bindings(_rows(batch.get("cases"), "batch.cases"))


def _configuration(row):
    config = row.get("agent_configuration")
    if not isinstance(config, dict):
        config = {}
    identity = {
        "execution_origin": row.get("execution_origin"),
        "input_modality": row.get("input_modality") or config.get("input_modality"),
        "target_system": row.get("target_system"),
        "evaluated_version": row.get("evaluated_version"),
        "agent_model": config.get("model"),
        "agent_entry_point": config.get("entry_point"),
        "configuration_fingerprint": config.get("fingerprint"),
    }
    return tuple(value if _text(value) else None for value in identity.values()), identity


def _row_evidence(case_key, run_id, refs, index):
    ids = []
    for ref in refs:
        if not isinstance(ref, dict) or not _text(ref.get("path")) or not _text(ref.get("source")):
            continue
        # The same digest may name different observations at different checkpoints.
        row = {"case_key": case_key, "run_id": run_id, "reference": ref}
        key = _identifier("evidence", row)
        index[key] = row
        if key not in ids:
            ids.append(key)
    return ids


def _cases(report, evidence, findings):
    identity = report["identity"]
    batch = report.get("live_batch")
    records = {}
    for row in _rows(identity.get("records"), "identity.records"):
        key = case_identity(row)
        if batch is None:
            batch_id = row.get("batch_id")
            if batch_id is not None and not _text(batch_id):
                raise ValueError("invalid evaluation batch ID")
            key += (batch_id,)
        if key in records:
            raise ValueError(f"multiple report records for selected case {key!r}")
        records[key] = row
    selection = validate_batch(batch) if batch is not None else records
    if set(records) - set(selection):
        raise ValueError("an evaluated record is outside the batch selection")
    runs = {}
    for key, row in records.items():
        run_id = row.get("run_id")
        if run_id is not None:
            if not _text(run_id) or run_id in runs:
                raise ValueError("invalid or reused report run ID")
            runs[run_id] = key
    end_to_end = report.get("end_to_end", {})
    completions = _rows(end_to_end.get("task_completion", []), "end_to_end.task_completion")
    graded, unbound_grades = {}, {}
    attempted_without_run = defaultdict(list)
    for key, row in records.items():
        if row.get("attempted") is True and row.get("run_id") is None and row.get("run_available") is not True:
            attempted_without_run[key[:2]].append(key)
    for number, row in enumerate(completions):
        run_id = row.get("run_id")
        pair = (row.get("dataset_revision"), row.get("case_id"))
        category = row.get("case_grade", {}).get("category")
        if run_id is None and category == UNKNOWN:
            candidates = attempted_without_run[pair]
            if len(candidates) == 1 and candidates[0] not in unbound_grades:
                unbound_grades[candidates[0]] = (number, row)
                continue
        if run_id not in runs or runs[run_id][:2] != pair:
            raise ValueError("task completion is missing a matching case and run")
        if run_id in graded:
            raise ValueError("multiple task completions for the same run")
        if row.get("case_grade", {}).get("category") not in OUTCOMES:
            raise ValueError("invalid task completion category")
        graded[run_id] = (number, row)
    cases, groups = [], {}
    for key, selected in selection.items():
        row = records.get(key, {})
        run_id = row.get("run_id")
        status = selected["status"] if batch is not None else ("observed" if run_id else "unexecuted")
        if batch is not None:
            if run_id != selected.get("run_id") or (run_id and row.get("batch_id") != batch["batch_id"]):
                raise ValueError(f"run binding disagrees with live batch for {key!r}")
        at, task = graded.get(run_id, unbound_grades.get(key, (None, {})))
        grade = task.get("case_grade", {})
        recorded = grade.get("category")
        if "verdict" in selected and selected["verdict"] != recorded:
            raise ValueError(f"conflicting verdict copies for {key!r}")
        checks = _rows(task.get("required_changes", []), "required_changes")
        delivery = [c.get("value") for c in checks if c.get("requirement_id") in DELIVERY_CHECKS]
        invalid = any(value is False for value in delivery)
        unverified_delivery = any(value is not True for value in delivery)
        valid_record = row.get("run_available") is True
        execution = ("executed" if run_id and (row.get("sealed") is True or valid_record) else
                     "unknown" if run_id or row.get("attempted") or status in {"failed", "timed_out", "interrupted"} else
                     "unexecuted")
        validity = "invalid" if invalid else "valid" if valid_record and not unverified_delivery else "unknown"
        reason = selected.get("reason") or grade.get("reason")
        if recorded in ("failed", "partially_succeeded") and not selected.get("reason"):
            unmet = [c for c in checks if c.get("value") is False and c.get("reason")]
            if unmet:
                decisive = next((c for c in unmet if c.get("essential_to_case")), unmet[0])
                reason = decisive["reason"]
        if invalid:
            reason = "required input delivery or submission failed"
        elif unverified_delivery:
            reason = "required input delivery or submission could not be verified"
        verdict = recorded if execution == "executed" and validity == "valid" else None
        case_key = _identifier("case", key)
        refs = _row_evidence(case_key, run_id, grade.get("evidence", []), evidence)
        exceptions = []
        for check in checks:
            if check.get("value") is not False:
                continue
            check_refs = _row_evidence(case_key, run_id, check.get("evidence", []), evidence)
            severity = (
                "critical" if verdict and check.get("essential_to_case") is True and check_refs
                and check.get("method") != "model" and check.get("requirement_id") in CRITICAL_CHECKS else "unmet"
            )
            findings.append({
                "kind": severity, "case_key": case_key, "run_id": run_id,
                "check_id": check.get("requirement_id"), "population_ref": None,
                "reason": check.get("reason"), "evidence_refs": check_refs,
            })
            if severity == "critical":
                exceptions.append(check.get("requirement_id"))
        configuration_key, dimensions = _configuration(row)
        if batch is None and key[-1] is not None:
            configuration_key += (key[-1],)
            dimensions["batch_id"] = key[-1]
        group_id = _identifier("group", configuration_key)
        group = groups.setdefault(group_id, {"group_id": group_id, **dimensions, "cases": []})
        group["cases"].append(case_key)
        cases.append({
            **dict(zip(CASE_FIELDS, key)), "case_key": case_key, "run_id": run_id, "status": status,
            "validity": validity, "failure_domain": "evaluator" if invalid else "unknown", "verdict": verdict,
            "reason": reason,
            "group_id": group_id, "task_completion_index": at, "evidence_refs": refs,
            "family": row.get("family"), "execution": execution, "critical_checks": exceptions,
        })
    return cases, groups


def _attach_scoped_evidence(row, case, evidence):
    return _row_evidence(case["case_key"], case["run_id"], row.get("evidence", []), evidence)


def _measurement_index(report, cases):
    """Bind old measurements only when their selection makes the case reference unique."""
    by_case_id, by_run = defaultdict(list), {}
    for case in cases:
        by_case_id[case["case_id"]].append(case)
        if case["run_id"] is not None:
            by_run[case["run_id"]] = case
    efficiency = report.get("end_to_end", {}).get("efficiency", {})
    index = defaultdict(list)
    for metric in ("e2e.overall_latency", "e2e.token_usage"):
        for item in _rows(efficiency.get(metric, []), metric):
            run_id = item.get("run_id")
            if run_id is not None:
                matches = [by_run[run_id]] if run_id in by_run else []
            else:
                matches = by_case_id.get(item.get("case_id"), [])
            if len(matches) == 1 and matches[0]["case_id"] == item.get("case_id"):
                index[matches[0]["case_key"], metric].append(item)
    return index


def _count_outcomes(cases):
    counts = Counter()
    for case in cases:
        counts["selected"] += 1
        if case["execution"] == "executed":
            counts["executed"] += 1
            counts[OUTCOMES.get(case["verdict"], "ungraded")] += 1
        else:
            counts["unexecuted" if case["execution"] == "unexecuted" else "execution_unknown"] += 1
    counts["decidable"] = counts["passed"] + counts["partial"] + counts["failed"]
    return {name: counts[name] for name in (
        "selected", "executed", "decidable", "passed", "partial", "failed", "unverifiable",
        "ungraded", "unexecuted", "execution_unknown",
    )}


def _rate(numerator, denominator, reason=None):
    availability = "known" if denominator and reason is None else "unavailable"
    return numerator / denominator if availability == "known" else None, availability, reason or (
        "zero_denominator" if not denominator else None
    )


def _group_metrics(group, cases, report, index, populations, evidence, collector_by_run):
    counts = _count_outcomes(cases)
    metrics = {}

    def save(name, value, availability, reason, included, refs=(), *, numerator=None, denominator=None, details=None):
        population_id = group["group_id"] + "." + name
        identified = set(included)
        populations[population_id] = {
            "unit_of_analysis": "turn" if name == "median_wait_ms" else "case", "members": included,
            "excluded": [
                {"case_key": c["case_key"], "reason": c["execution"] if c["execution"] != "executed" else
                 "invalid_input" if c["validity"] == "invalid" else "measurement_unavailable" if name in {
                     "recognition_pass_rate", "median_wait_ms", "observed_tokens"
                 } else c["verdict"] or "ungraded"}
                for c in cases if c["case_key"] not in identified
            ],
        }
        metrics[name] = {
            "metric_id": name, "definition_version": 1, "scope": group["group_id"], "value": value,
            "unit": DEFINITIONS[name][1], "availability": availability, "reason": reason,
            "population_ref": population_id, "evidence_refs": list(dict.fromkeys(refs)),
            "numerator": numerator, "denominator": denominator, "details": details or {},
        }

    executed = [c for c in cases if c["execution"] == "executed"]
    decidable = [c for c in executed if c["verdict"] in {"succeeded", "partially_succeeded", "failed"}]
    ambiguous = "execution_unverifiable" if counts["execution_unknown"] else None
    for name, n, population, reason in (
        ("task_success_rate", counts["passed"], decidable, None),
        ("confirmed_success_rate", counts["passed"], executed, ambiguous),
        ("execution_coverage", counts["executed"], cases, ambiguous),
        ("verification_coverage", counts["decidable"], executed, ambiguous),
    ):
        save(name, *_rate(n, len(population), reason), [c["case_key"] for c in population],
             (ref for c in population for ref in c["evidence_refs"]), numerator=n, denominator=len(population))

    critical = [c for c in cases if c["critical_checks"]]
    save("critical_violations", len(critical), "known", None, [c["case_key"] for c in cases],
         (ref for c in critical for ref in c["evidence_refs"]), details={"affected_cases": [c["case_key"] for c in critical]})

    recognition, recognition_refs, waits, wait_refs, complete, token_refs = {}, [], [], [], {}, []
    subtotal, token_eligible = 0, []
    task_results = report.get("end_to_end", {}).get("task_completion", [])
    for c in executed:
        case_key = c["case_key"]
        at = c["task_completion_index"]
        if at is not None and c["validity"] == "valid":
            checks = task_results[at].get("required_changes", [])
            observations = [check for check in checks if check.get("requirement_id") == "dictation_recognition"]
            values = [check.get("value") for check in observations]
            if False in values or (values and all(value is True for value in values)):
                recognition[case_key] = False not in values
                for check in observations:
                    recognition_refs.extend(_attach_scoped_evidence(check, c, evidence))
        if c["validity"] == "valid":
            for item in index[case_key, "e2e.overall_latency"]:
                value = item.get("value")
                if item.get("availability") == "known" and item.get("unit") == "ms" and type(value) in (int, float) and value >= 0:
                    turn_id = item.get("scope", {}).get("turn_id")
                    if turn_id:
                        waits.append({"case_key": case_key, "turn_id": turn_id, "value": value})
                        wait_refs.extend(_attach_scoped_evidence(item, c, evidence))
        collector = collector_by_run.get(c["run_id"], {})
        token = collector.get("collectors", {}).get("token_usage", {})
        if token.get("mode") == "disabled":
            continue
        token_eligible.append(case_key)
        measurements = index[case_key, "e2e.token_usage"]
        if len(measurements) == 1:
            item = measurements[0]
            total = _complete_tokens(item)
            if total is not None:
                complete[case_key] = total
                token_refs.extend(_attach_scoped_evidence(item, c, evidence))
                continue
        # A session delta and request events can cover the same consumption.
        # Use the supported request subtotal first, and never add both.
        partial = _token_subtotal(measurements[0]) if len(measurements) == 1 else None
        if partial is not None:
            subtotal += partial
            token_refs.extend(_attach_scoped_evidence(measurements[0], c, evidence))
            continue
        delta = token.get("observations", {}).get("turn_delta", {})
        amount = delta.get("total") if isinstance(delta, dict) else None
        if type(amount) is int and amount >= 0:
            subtotal += amount
            token_refs.extend(_row_evidence(case_key, c["run_id"], [collector.get("evidence")], evidence))
    n, d = sum(recognition.values()), len(recognition)
    save("recognition_pass_rate", *_rate(n, d, "not_applicable" if group["input_modality"] == "text" else None),
         list(recognition), recognition_refs, numerator=n, denominator=d)
    wait_keys = list(dict.fromkeys(item["case_key"] for item in waits))
    save("median_wait_ms", median(item["value"] for item in waits) if waits else None,
         "known" if waits else "unavailable", None if waits else "no_exact_turn_waits",
         wait_keys, wait_refs, denominator=len(waits), details={"samples": waits})
    amount = sum(complete.values())
    have_subtotal = bool(complete or subtotal or token_refs)
    whole = bool(token_eligible) and len(complete) == len(token_eligible) and not ambiguous
    if executed and not token_eligible:
        return counts, metrics
    save("observed_tokens", amount if whole else None,
         "known" if whole else "incomplete" if have_subtotal else "unavailable",
         None if whole else "incomplete_token_coverage" if have_subtotal else "no_supported_agent_token_counts",
         list(complete), token_refs, numerator=len(complete), denominator=len(token_eligible),
         details={"known_subtotal": amount + subtotal if have_subtotal else None})
    return counts, metrics


def _complete_tokens(item):
    if item.get("unit") not in {"token", "tokens", "provider_tokens"} or item.get("availability") != "known":
        return None
    amounts = item.get("value")
    count = amounts.get("total") if isinstance(amounts, dict) else None
    return count if type(count) is int and count >= 0 else None


def _token_subtotal(item):
    if item.get("unit") not in {"token", "tokens", "provider_tokens"}:
        return None
    amounts = item.get("details", {}).get("known_subtotals")
    count = amounts.get("total") if isinstance(amounts, dict) else None
    return count if type(count) is int and count >= 0 else None


def _validate_timeline(report, bound_runs):
    seen_runs = set()
    for timeline in _rows(report.get("timeline", []), "timeline"):
        binding = tuple(timeline.get(field) for field in ("dataset_revision", "case_id", "run_id"))
        if not all(map(_text, binding)) or binding not in bound_runs or binding in seen_runs:
            raise ValueError("unbound or duplicate timeline")
        seen_runs.add(binding)
        event_ids = set()
        for event in _rows(timeline.get("events"), "timeline.events"):
            event_id = event.get("event_id")
            if not _text(event_id) or event_id in event_ids:
                raise ValueError("invalid or duplicate timeline event ID")
            event_ids.add(event_id)
            for field in ("turn_id", "type", "component", "invocation_id"):
                if not _text(event.get(field)):
                    raise ValueError(f"invalid timeline {field}")
            for field in ("clock_id", "call_id"):
                if event.get(field) is not None and not _text(event[field]):
                    raise ValueError(f"invalid timeline {field}")
            stamp = event.get("at_ms")
            if stamp is not None and (type(stamp) is not int and (type(stamp) is not float or not math.isfinite(stamp))):
                raise ValueError("invalid timeline timestamp")


_MEDIA_PATHS = {
    "audio/wav": ("audio", ".wav"),
    "image/png": ("screenshots", ".png"),
    "video/mp4": ("video", ".mp4"),
}


def _validate_media(report, bound_runs):
    allowed_refs = {}
    for task in report.get("end_to_end", {}).get("task_completion", []):
        binding = tuple(task.get(field) for field in ("dataset_revision", "case_id", "run_id"))
        content = _object(task.get("evidence_content", {}), "evidence_content")
        refs = _rows(content.get("media_refs", []), "evidence_content.media_refs")
        allowed_refs[binding] = {
            (ref.get("source"), ref.get("path"), ref.get("sha256"))
            for ref in refs
            if all(_text(ref.get(field)) for field in ("source", "path", "sha256"))
        }

    for media in _rows(report.get("media", []), "media"):
        binding = tuple(media.get(field) for field in ("dataset_revision", "case_id", "run_id"))
        if not all(map(_text, binding)) or binding not in bound_runs:
            raise ValueError("unbound packaged media")
        source, source_path, digest = (media.get(field) for field in ("source", "source_path", "sha256"))
        media_type = media.get("media_type")
        if (not _text(media_type) or media_type not in _MEDIA_PATHS or not _text(digest)
                or not re.fullmatch(r"[0-9a-f]{64}", digest)):
            raise ValueError("invalid packaged media type or digest")
        if not _text(source_path) or not _text(source) or (source, source_path, digest) not in allowed_refs.get(binding, ()):
            raise ValueError("packaged media does not match bound source evidence")
        folder, extension = _MEDIA_PATHS[media_type]
        scopes = {"case": ("agent-inputs/",), "run": ("evidence/audio/", "evidence/snapshots/", "evidence/video/")}
        source_file = PurePosixPath(source_path)
        if (not source_path.startswith(scopes.get(source, ())) or source_file.is_absolute()
                or ".." in source_file.parts or "\\" in source_path):
            raise ValueError("invalid source media path")
        if source_file.suffix.lower() != extension or (
            media.get("path") != f"evidence/{folder}/{digest}{extension}"
        ):
            raise ValueError("invalid package-relative media path")


def _derive(report):
    evidence, findings, populations = {}, [], {}
    cases, groups = _cases(report, evidence, findings)
    bound_runs = {(c["dataset_revision"], c["case_id"], c["run_id"]) for c in cases if c["run_id"]}
    _validate_timeline(report, bound_runs)
    _validate_media(report, bound_runs)
    by_key = {c["case_key"]: c for c in cases}
    index = _measurement_index(report, cases)
    collectors = {}
    for row in _rows(report.get("collector_results", []), "collector_results"):
        run_id = row.get("run_id")
        if not _text(run_id) or run_id in collectors or not any(
            c["run_id"] == run_id and case_identity(c) == case_identity(row) for c in cases
        ):
            raise ValueError("unbound or duplicate collector result")
        collectors[run_id] = row
    summary_groups = []
    for group in groups.values():
        group_cases = [by_key[key] for key in group["cases"]]
        counts, metrics = _group_metrics(group, group_cases, report, index, populations, evidence, collectors)
        summary_groups.append({**group, "outcome_counts": counts, "metrics": metrics})
    definitions = {
        name: {"metric_id": name, "definition_version": 1, "label": label, "unit": unit, "formula": formula,
               "description": description, "limitation": "Interpret within the referenced population and evidence coverage."}
        for name, (label, unit, formula, description) in DEFINITIONS.items()
    }
    return {
        "summary": {"scope": "batch" if "live_batch" in report else "report",
                    "groups": summary_groups, "case_results": cases, "outcome_counts": _count_outcomes(cases)},
        "metric_definitions": definitions, "populations": populations, "evidence_index": evidence, "findings": findings,
    }


def _revision(report):
    _object(report, "report")
    identity = _object(report.get("identity"), "identity")
    revision = identity.get("report_schema_revision")
    if type(revision) is not int or revision not in {1, 2}:
        raise ValueError("unsupported report_schema_revision (expected 1 or 2)")
    return revision


def _validate_sections(report):
    _rows(report.get("collection_coverage"), "collection_coverage")
    _rows(report.get("evaluation_issues"), "evaluation_issues")
    _object(report.get("judge_usage"), "judge_usage")
    for field in ("end_to_end", "components", "live_batch"):
        if field in report:
            _object(report[field], field)


def validate_report(report):
    """Recognize both report revisions and validate the revision-2 projection."""
    if _revision(report) == 2:
        _validate_sections(report)
        expected = _derive(report)
        if any(_canonical(report.get(key)) != _canonical(value) for key, value in expected.items()):
            raise ValueError("report revision 2 derived results disagree with source records")
    return report


def finalize_report(report):
    """Return a validated revision-2 report without mutating its source."""
    if _revision(report) == 2:
        return validate_report(report)
    _validate_sections(report)
    return {
        **report, **_derive(report), "identity": {**report["identity"], "report_schema_revision": 2},
    }
