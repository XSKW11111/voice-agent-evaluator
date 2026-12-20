"""Render the evaluator's report data as a self-contained HTML document."""

import json
import re
from base64 import b64encode
from hashlib import sha256
from html import escape
from math import isfinite
from pathlib import Path


COMPONENTS = {
    "gpt_live": "GPT Live",
    "execution_agent": "Execution agent",
    "subagents": "Sub-agents",
}
LABELS = {
    "voice_agent_evaluator_benchmark": "Voice Agent Evaluator benchmark",
    "evaluator_validation": "Evaluator validation",
    "gpt_live": "GPT Live",
    "e2e": "End-to-end",
    "could_not_be_verified": "Could not be verified",
    "optional_cost": "Cost",
    "token_usage": "Token usage",
}
TONES = {
    "pass": "good", "full_pass": "good", "succeeded": "good", "verified": "good",
    "partial_pass": "partial", "partially_succeeded": "partial",
    "fail": "bad", "failed": "bad", "unmet": "bad",
}
PREDICATES = {True: "verified", False: "unmet", None: "unknown"}
REQUIREMENT_COUNTS = {"true": "Verified", "false": "Unmet", "unknown": "Unknown"}
REPORT_SLOT = re.compile(r"<!-- report:([a-z_]+) -->.*?<!-- /report:\1 -->", re.DOTALL)


def _text(value):
    if value is None:
        return "Unavailable"
    if isinstance(value, bool):
        return "true" if value else "false"
    return escape(str(value))


def _label(value):
    if isinstance(value, str):
        return _text(LABELS.get(value, value.replace("_", " ").capitalize()))
    return _text(value)


def _fields(record, *, omit=(), label_keys=True):
    parts = []
    for key, value in record.items():
        if key in omit:
            continue
        label = _label(key) if label_keys else _text(key)
        parts.append(f"<dt>{label}</dt><dd>{_value(value)}</dd>")
    return '<dl class="fields">' + "".join(parts) + "</dl>" if parts else ""


def _value(value):
    if isinstance(value, dict):
        return _fields(value, label_keys=False) or "None"
    if isinstance(value, (list, tuple)):
        return "<ul>" + "".join(f"<li>{_value(item)}</li>" for item in value) + "</ul>" if value else "None"
    return _text(value)


def _badge(status):
    return f'<span class="badge {TONES.get(status, "neutral")}">{_label(status)}</span>'


def _details(summary, content, *, expanded=False):
    state = " open" if expanded else ""
    return f"<details{state}><summary>{summary}</summary><div class=\"detail-body\">{content}</div></details>"


def _summary(title, meta="", trailing=""):
    metadata = f'<small>{meta}</small>' if meta else ""
    return (
        '<span class="summary-row">'
        f'<span class="summary-title"><strong>{title}</strong>{metadata}</span>{trailing}</span>'
    )


def _empty(message):
    return f'<p class="empty">{message}</p>'


def _evidence(refs):
    if not refs:
        return ""
    links = []
    for ref in refs:
        site = _text(ref["path"])
        if ref["selector"]:
            site += "#" + _text(ref["selector"])
        links.append(
            f'<li><code>{site}</code><small>{_text(ref["source"])} · {_text(ref["origin"])}</small>'
            f'<code class="digest">{_text(ref["sha256"])}</code></li>'
        )
    return _details(f"Evidence references · {len(refs)}", '<ul class="evidence">' + "".join(links) + "</ul>")


def _finding(finding):
    identifier = finding.get("requirement_id", finding.get("item_id"))
    status = PREDICATES[finding["value"]] if "value" in finding else finding.get("finding")
    description = finding.get("description")
    summary = _summary(_text(identifier), _text(description) if description is not None else "", _badge(status))
    body = (
        f'<p class="report-text">{_text(finding["reason"])}</p>'
        + _fields(finding, omit=("requirement_id", "item_id", "value", "finding", "description",
                                 "reason", "items", "evidence"))
        + _evidence(finding["evidence"])
        + "".join(_finding(item) for item in finding.get("items", ()))
    )
    return _details(summary, body)


def _grade_line(grade):
    score = "No numeric score" if grade["score"] is None else f'Score <b>{_text(grade["score"])}</b>'
    return (
        '<span class="result">'
        f'{_badge(grade["category"])}<small>{score} · {_label(grade["scale"])}</small></span>'
    )


def _grade_detail(grade):
    return (
        f'<p class="report-text">{_text(grade["reason"])}</p>'
        + _fields(grade, omit=("category", "score", "scale", "reason", "evidence", "items"))
        + _evidence(grade["evidence"])
        + "".join(_finding(item) for item in grade["items"])
    )


def _task_evidence(content, checks):
    inputs = "".join(
        f'<p class="meta">{_text(turn["turn_id"])} · {_text(turn["label"])}</p>'
        + (f'<p class="meta"><code>{_text(turn["path"])}</code></p>' if turn.get("path") else "")
        + f'<pre class="evidence-content">{_text(turn["content"])}</pre>'
        for turn in content["inputs"]
    )
    expected = "".join(
        f'<li>{_badge(PREDICATES[check["value"]])} {_text(check["description"])}</li>'
        for check in checks
    )
    evidence = []
    for artifact in sorted(content["artifacts"], key=lambda item: item["reference"]["source"] != "run"):
        ref = artifact["reference"]
        title = artifact.get("label") or ("Observed output" if ref["source"] == "run" else "Reference source")
        check_names = ", ".join(_label(check_id) for check_id in artifact["check_ids"])
        truncated = '<p class="meta">Content excerpt · further text omitted</p>' if artifact["truncated"] else ""
        evidence.append(
            '<div class="artifact-content">'
            f'<p><strong>{_text(title)}</strong> · <code>{_text(ref["path"])}</code></p>'
            f'<p class="meta">Checks · {check_names}</p>'
            f'<pre class="evidence-content">{_text(artifact["content"])}</pre>{truncated}</div>'
        )
    return (
        "<h4>Input</h4>" + (inputs or _empty("No input text is available."))
        + "<h4>Expected output</h4><ul class=\"expected-output\">" + expected + "</ul>"
        + "<h4>Evidence checked</h4>"
        + ("".join(evidence) or _empty("No cited text artifacts are available."))
    )


def _case_grade(group, *, task=False, expanded=False):
    grade = group["case_grade"]
    scope = grade["scope"]
    case_id = group.get("case_id", scope.get("case_id"))
    body = _grade_detail(grade)
    if task:
        checks = group["required_changes"]
        content = group.get("evidence_content")
        if content is not None:
            body = _task_evidence(content, checks) + body
        units = {key: PREDICATES[value].capitalize() for key, value in group["completion_units"].items()}
        counts = {REQUIREMENT_COUNTS[key]: count for key, count in group["requirement_counts"].items()}
        body += (
            "<h4>Required changes</h4>"
            + _fields({"required_change_counts": counts, "completion_units": units})
            + ("".join(_finding(item) for item in checks) or _empty("No required change findings are available."))
        )
    else:
        occurrences = group["occurrences"]
        if occurrences:
            body += _details(
                f"Occurrence grades · {len(occurrences)}",
                "".join(
                    _details(
                        _summary(f"Occurrence {index}", "", _grade_line(occurrence)),
                        _grade_detail(occurrence),
                    )
                    for index, occurrence in enumerate(occurrences, 1)
                ),
            )
    return _details(_summary(f"<code>{_text(case_id)}</code>", "", _grade_line(grade)), body, expanded=expanded)


def _distribution(entry):
    categories = []
    for category, count in entry["counts"].items():
        percent = _text(entry["percentages"][category])
        label = _label(category)
        categories.append(
            f'<div class="category"><span>{_badge(category)}</span>'
            f'<meter min="0" max="100" value="{percent}" aria-label="{label} percentage">{percent}%</meter>'
            f'<span class="amount">{_text(count)} <small>({percent}%)</small></span></div>'
        )
    context = " · ".join(
        (_label(entry["collection_purpose"]), _text(entry["execution_origin"]), _text(entry["evaluated_version"]))
    )
    return (
        '<article class="distribution">'
        f'<h4><code>{_text(entry["metric_id"])}</code></h4>'
        f'<p class="meta">{context}</p>'
        f'<p class="denominator">{_text(entry["denominator"])} applicable cases · {_label(entry["scale"])}</p>'
        + "".join(categories)
        + _details("Distribution scope", _fields(entry, omit=("counts", "percentages", "denominator")))
        + "</article>"
    )


def _completion(data, key):
    task = key == "task_completion"
    groups = data[key]
    title = "Task completion" if task else "Assignment completion"
    if groups:
        body = _details(
            f"Case grades · {len(groups)}",
            "".join(
                _case_grade(group, task=task, expanded=len(groups) == 1 and "evidence_content" in group)
                for group in groups
            ),
            expanded=len(groups) <= 5,
        )
    else:
        body = _empty(f"No {title.lower()} results are available.")
    distributions = "".join(
        _distribution(item) for item in data["distributions"] if item["metric_id"].endswith("." + key)
    )
    if distributions:
        body += f'<div class="distributions">{distributions}</div>'
    return f'<div class="report-block"><h3>{title}</h3>{body}</div>'


def _quality(qualities):
    return "".join(
        _details(
            _summary(f"<code>{_text(metric)}</code>", f"{len(groups)} case grades"),
            "".join(_case_grade(group) for group in groups),
        )
        for metric, groups in qualities.items()
    ) or _empty("No quality grades are available.")


def _coverage(data):
    coverage = "".join(
        f'<div><dt>{_label(key)}</dt><dd>{_text(value)}</dd></div>'
        for key, value in data["coverage"].items()
    )
    cases = data["cases"]
    limits = []
    for metric, reasons in data["applicability_limits"].items():
        for reason, count in reasons.items():
            limits.append(
                f'<li><code>{_text(metric)}</code> · {_text(count)} cases · {_text(reason)}</li>'
            )
    return (
        f'<dl class="stat-grid">{coverage}</dl>'
        + (_details(
            f"Case participation · {len(cases)}",
            _record_list(cases, "case_id", "participation"),
        ) if cases else _empty("No run records contributed to this suite."))
        + (_details("Applicability limits", "<ul>" + "".join(limits) + "</ul>") if limits else "")
    )


def _measurement(entry):
    value = entry["value"]
    if value is None:
        amount = "No numeric value"
    elif isinstance(value, dict):
        total = value.get("total")
        amount = "Structured value" if total is None else f'{_text(total)} {_text(entry["unit"] or "")}'
    else:
        amount = f'{_text(value)} {_text(entry["unit"] or "")}'
    summary = _summary(
        f'<code>{_text(entry["case_id"])}</code>', amount, _badge(entry["availability"]),
    )
    endpoints = entry["endpoints"]
    body = (
        f'<p class="report-text">{_text(entry["reason"])}</p>'
        + _fields(entry, omit=("case_id", "reason", "availability", "evidence", "endpoints"))
        + (_details(
            "Measurement endpoints", _record_list(endpoints, "event_id", "kind"),
        ) if endpoints else "")
        + _evidence(entry["evidence"])
    )
    return _details(summary, body)


def _efficiency(data):
    summaries = data["efficiency_summaries"]
    summary_list = "".join(
        _details(
            _summary(
                f'<code>{_text(entry["metric_id"])}</code>',
                f'{_text(entry["cohort"])} · {_text(entry["exact_samples"])} exact samples'
                f' · {_text(entry["observations"])} observations',
                _badge(entry["origin"]),
            ),
            _fields(entry, omit=("metric_id", "cohort", "origin", "exact_samples", "observations")),
        )
        for entry in summaries
    )
    measurements = "".join(
        _details(
            _summary(f"<code>{_text(metric)}</code>", f"{len(entries)} observations"),
            "".join(_measurement(entry) for entry in entries),
        )
        for metric, entries in data["efficiency"].items()
    )
    return (
        (_details(f"Cohort summaries · {len(summaries)}", summary_list) if summaries else "")
        + (measurements or _empty("No efficiency measurements are available."))
    )


def _transcripts(transcriptions):
    if not transcriptions:
        return _empty("No output transcriptions are available.")
    return "".join(
        _details(
            _summary(f'<code>{_text(entry["case_id"])}</code>', "", _badge(entry["origin"])),
            f'<blockquote class="report-text">{_text(entry["transcript"])}</blockquote>'
            + _fields(entry, omit=("case_id", "transcript", "audio", "evidence", "origin"))
            + _evidence((entry["audio"], entry["evidence"])),
        )
        for entry in transcriptions
    )


def _report_block(title, content):
    return f'<div class="report-block"><h3>{title}</h3>{content}</div>'


def _owner(section_id, title, data, completion_key):
    parts = [f'<section class="owner" id="{section_id}"><h2>{title}</h2>']
    if completion_key:
        parts.append(_completion(data, completion_key))
    parts.append(_report_block("Quality grades", _quality(data["quality"])))
    distributions = [
        _distribution(entry) for entry in data["distributions"]
        if not completion_key or not entry["metric_id"].endswith("." + completion_key)
    ]
    if distributions:
        parts.append(_report_block("Criterion distributions", _details(
            f"Distributions · {len(distributions)}",
            '<div class="distributions">' + "".join(distributions) + "</div>",
        )))
    parts.extend((
        _report_block("Coverage", _coverage(data)),
        _report_block("Efficiency and tested-agent usage", _efficiency(data)),
        _report_block("Output transcriptions", _transcripts(data["output_transcriptions"])),
        "</section>",
    ))
    return "".join(parts)


def _record_list(records, key, secondary):
    return "".join(
        _details(
            _summary(f"<code>{_text(record.get(key))}</code>", _text(record.get(secondary))),
            _fields(record, omit=(key, secondary)),
        )
        for record in records
    )


def _issues(issues):
    grouped = {}
    for issue in issues:
        grouped.setdefault((issue.get("case_id"), issue.get("run_id")), []).append(issue)
    return (
        f'<section class="owner" id="issues"><h2>Evaluation issues <small>{len(issues)}</small></h2>'
        + ("".join(
            _details(_summary(f"<code>{_text(case_id)}</code>", _text(run_id), f"{len(entries)} issues"),
                     _record_list(entries, "code", "reason"))
            for (case_id, run_id), entries in grouped.items()
        ) or _empty("No evaluation issues were recorded."))
        + "</section>"
    )


def _live_batch(batch):
    rows = []
    for case in batch["cases"]:
        heading = _summary(f'<code>{_text(case["case_id"])}</code>', _text(case["dataset_revision"]), _badge(case["status"]))
        details = _fields(case, omit=("case_id", "dataset_revision", "status", "reason"))
        if reason := case.get("reason"):
            details = f'<p class="report-text">{_text(reason)}</p>' + details
        rows.append(_details(heading, details, expanded=case["status"] not in ("completed", "assets_pending", "runner_pending")))
    return (
        f'<section class="owner" id="run-results"><h2>Run results <small>{len(rows)} selected cases</small></h2>'
        f'<p class="meta">Batch <code>{_text(batch["batch_id"])}</code></p>'
        + "".join(rows) + "</section>"
    )


def _judge_usage(usage):
    records = usage["records"]
    body = _fields({"availability": usage["availability"], "total_cost": usage["cost"]})
    if records:
        body += _details(
            f"Judge usage records · {len(records)}",
            _record_list((
                {("token_counts" if key == "amounts" else key): value for key, value in record.items()}
                for record in records
            ), "case_id", "metric_id"),
            expanded=len(records) <= 5,
        )
    else:
        body += _empty("No judge usage records are available.")
    return f'<section class="owner" id="judge-usage"><h2>Evaluator judge usage</h2>{body}</section>'


def _identity(identity, coverage):
    cards = []
    for entry in coverage:
        description = ""
        if entry["collection_purpose"] == "evaluator_validation":
            description = "<p>This collection uses control cases to validate the evaluator.</p>"
        stats = "".join(
            f'<div><dt>{label}</dt><dd>{_text(entry[key])}</dd></div>'
            for key, label in (
                ("requested_case_count", "Requested cases"), ("attempted_case_count", "Attempted cases"),
                ("available_case_count", "Cases with available runs"), ("attempted_run_count", "Attempted runs"),
                ("available_run_count", "Available runs"),
            )
        )
        cards.append(
            f'<article><h3>{_label(entry["collection_purpose"])}</h3>'
            f'<p class="meta">{_text(entry["dataset_revision"])}</p>{description}'
            f'<dl class="stat-grid">{stats}</dl></article>'
        )
    records = identity["records"]
    origin_list = ", ".join(dict.fromkeys(_text(record.get("execution_origin")) for record in records))
    config = identity["judge_configuration"]
    return (
        '<div class="report-context" id="identity">'
        '<section aria-label="Collection coverage">' + "".join(cards) + '</section>'
        '<section aria-label="Evaluation identity">'
        '<h3>Evaluation identity</h3>'
        + _fields({
            "evaluation_scope": LABELS.get(identity.get("evaluation_scope"), identity.get("evaluation_scope")),
            "suite": LABELS.get(identity["suite"], identity["suite"]),
            "tested_execution_origins": origin_list or "Unavailable",
            "judge_adapter": config.get("adapter_id"),
            "judge_origin": config.get("origin"),
            **{key: config[key] for key in ("judge_model", "transcription_model") if key in config},
        })
        + _details("Judge configuration", _fields(config))
        + _details(
            f"Report and record identity · {len(records)} records",
            _fields(identity, omit=("records", "judge_configuration", "evaluation_scope", "suite"))
            + _record_list(records, "case_id", "run_id"),
        )
        + "</section></div>"
    )


def report_title(identity):
    scope = identity.get("evaluation_scope")
    if scope == "codex_live_benchmark":
        configurations = [
            record.get("agent_configuration") for record in identity["records"] if record.get("attempted")
        ]
        text_attempts = [
            isinstance(config, dict) and config.get("input_modality") == "text" for config in configurations
        ]
        if text_attempts and all(text_attempts):
            return "Codex live text benchmark"
        if any(text_attempts):
            return "Codex live benchmark"
        return "Codex live voice benchmark"
    if scope == "evaluator_validation":
        return "Voice evaluator validation"
    return "Voice Agent Evaluator evaluation"



V2_MEDIA = re.compile(r"evidence/(audio|screenshots|video)/([a-f0-9]{64})\.(wav|png|mp4)\Z")
V2_MEDIA_TYPES = {
    ("audio", "wav"): "audio/wav",
    ("screenshots", "png"): "image/png",
    ("video", "mp4"): "video/mp4",
}
V2_OUTCOMES = {
    "succeeded": "Passed", "partially_succeeded": "Partial",
    "failed": "Failed", "could_not_be_verified": "Unverifiable",
}


def _v2_json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False).replace("&", r"\u0026").replace(
        "<", r"\u003c"
    ).replace(">", r"\u003e")


def _v2_case_status(case):
    verdict = case.get("verdict")
    status = verdict or case.get("status") or "unavailable"
    label = V2_OUTCOMES.get(verdict) or LABELS.get(status) or status.replace("_", " ").capitalize()
    return status, label


def _v2_case_row(case, index):
    status, label = _v2_case_status(case)
    name = case.get("title") or case.get("family")
    identifier = _text(case["case_id"])
    description = f'<strong>{_label(name)}</strong><small>{identifier}' if name else f'<strong>{identifier}</strong><small>'
    reason = case.get("reason")
    if reason:
        description += (" · " if name else "") + _text(reason)
    return (
        f'<li data-case-id="{identifier}" data-status="{_text(status)}" data-order="{index}">'
        f'<a class="case-row" href="#case-{index}" data-case-link>'
        f'<span class="badge {TONES.get(status, "neutral")}">{_text(label)}</span>'
        f'<span class="case-caption">{description}</small></span>'
        '<span class="chevron" aria-hidden="true">›</span></a></li>'
    )


def _v2_amount(metric, *, percentage=False, duration=False):
    value = metric.get("value")
    if type(value) not in (int, float):
        return "Unavailable"
    if percentage:
        return f"{value:.1%}"
    if duration:
        return f"{value / 1000:.3f}".rstrip("0").rstrip(".") + " s"
    return f"{value:,}"


def _v2_count(metric):
    numerator, denominator = metric.get("numerator"), metric.get("denominator")
    if denominator == 0:
        return ""
    if numerator is not None and denominator is not None:
        return f"{_text(numerator)} of {_text(denominator)}"
    if denominator is not None:
        return f"{_text(denominator)} sample" + ("" if denominator == 1 else "s")
    return ""


def _v2_headlines(group):
    metrics = group["metrics"]
    outcome = group["outcome_counts"]
    context = " · ".join(_label(group[key]) for key in ("target_system", "input_modality", "execution_origin")
                         if group.get(key))
    success = metrics.get("task_success_rate", {})
    amount = _v2_amount(success, percentage=True)
    if success.get("value") is None:
        proof = _label(success["reason"]) if success.get("reason") else "No decisive outcomes"
    else:
        proof = f'{_v2_count(success)} decidable cases passed'
    executed, selected, decidable = (_text(outcome.get(key)) for key in ("executed", "selected", "decidable"))
    if outcome.get("execution_unknown"):
        coverage = f'{_text(outcome["execution_unknown"])} executions could not be established'
    else:
        coverage = f'{executed} of {selected} cases ran · {decidable} of {executed} runs had decisive evidence'
    supporting = []
    for key, title in (
        ("recognition_pass_rate", "Recognition"), ("median_wait_ms", "Median wait"),
        ("observed_tokens", "Observed tokens"),
    ):
        metric = metrics.get(key)
        if not metric or metric.get("availability") == "not_applicable":
            continue
        if key == "recognition_pass_rate" and group.get("input_modality") == "text":
            continue
        value = _v2_amount(metric, percentage=key == "recognition_pass_rate", duration=key == "median_wait_ms")
        details = metric.get("details") or {}
        if key == "observed_tokens" and metric.get("availability") == "incomplete":
            subtotal = details.get("observed_subtotal", details.get("known_subtotal"))
            if type(subtotal) in (int, float):
                value = f"{subtotal:,}"
            title = "Observed token subtotal"
        sample = _v2_count(metric)
        if sample and key == "observed_tokens":
            sample += " cases fully measured"
        if metric.get("denominator") == 0 and metric.get("value") is None:
            sample = "No eligible samples"
        if not sample and metric.get("reason"):
            sample = _label(metric["reason"])
        supporting.append(f'<div><dt>{title}</dt><dd>{value}</dd><small>{sample}</small></div>')
    provisional = ""
    if outcome.get("unexecuted") or outcome.get("execution_unknown"):
        provisional = '<p class="meta">Coverage is limited to the current batch record.</p>'
    return (
        f'<section class="headline"><p class="meta">{context}</p>'
        '<div class="headline-grid"><div><div class="label">Task success</div>'
        f'<strong class="headline-value">{amount}</strong></div><div><strong>{proof}</strong>'
        f'<p class="meta">{coverage}</p>{provisional}</div></div>'
        + ('<dl class="core-metrics">' + "".join(supporting) + '</dl>' if supporting else '')
        + '</section>'
    )


def _v2_attention(cases, groups):
    priority = {"failed": 1, "partially_succeeded": 2, "could_not_be_verified": 3}

    def rank(item):
        _, case = item
        if case.get("critical_checks") or case.get("critical_violation"):
            return 0
        return priority.get(case.get("verdict"), 4 if case.get("verdict") is None else 5)

    matches = [(index, case) for index, case in enumerate(cases) if rank((index, case)) < 5]
    matches.sort(key=rank)
    critical = sum(group["metrics"].get("critical_violations", {}).get("value") or 0 for group in groups)
    if not matches and not critical:
        return ""
    warning = f'<p class="critical">{_text(critical)} confirmed critical violations</p>' if critical else ""
    rows = "".join(_v2_case_row(case, index) for index, case in matches[:3])
    return (
        '<section class="attention"><div class="spread"><h2>Needs attention</h2>'
        f'<a href="#all-cases">All {len(cases)} cases</a></div>{warning}<ul class="case-list">{rows}</ul></section>'
    )


def _v2_media(entry):
    path = entry.get("path", "")
    match = V2_MEDIA.fullmatch(path) if isinstance(path, str) else None
    if not match:
        return ""
    kind, digest, extension = match.groups()
    if entry.get("sha256") != digest or V2_MEDIA_TYPES.get((kind, extension)) != entry.get("media_type"):
        return ""
    name = _text(entry.get("source_path") or "Captured evidence")
    if kind == "screenshots":
        preview = f'<a href="{path}"><img src="{path}" alt="Captured screenshot" loading="lazy"></a>'
    else:
        tag = "audio" if kind == "audio" else "video"
        preview = f'<{tag} src="{path}" controls preload="none"></{tag}>'
    return (
        f'<figure><figcaption><code>{name}</code></figcaption>{preview}'
        '<p class="empty" data-missing-media hidden>Packaged evidence is unavailable.</p></figure>'
    )


TIMELINE_PAIRS = {
    "Speech": ("speech_start", "speech_end"),
    "Recognition": ("input_received", "component_terminal"),
    "Agent": ("assignment_received", "component_result"),
    "Tool call": ("tool_dispatch", "tool_return"),
    "Response playback": ("playback_start", "playback_end"),
}


def _v2_timeline_spans(events):
    scopes = {}
    for index, event in events:
        kind = event.get("type")
        identifier = event.get("call_id") if kind in TIMELINE_PAIRS["Tool call"] else event.get("invocation_id")
        if identifier:
            key = event.get("turn_id"), event.get("component"), identifier
            scopes.setdefault(key, {}).setdefault(kind, []).append((index, event["at_ms"]))

    for kinds in scopes.values():
        for label, (starts, ends) in TIMELINE_PAIRS.items():
            begin, finish = kinds.get(starts, []), kinds.get(ends, [])
            if len(begin) == len(finish) == 1 and begin[0][1] <= finish[0][1]:
                yield label, begin[0], finish[0]


def _v2_timeline_clock(clock, events, case_index, clock_index):
    prefix = f"timeline-{case_index}-{clock_index}"
    timed = [(index, event) for index, event in enumerate(events)
             if type(event.get("at_ms")) in (int, float) and isfinite(event["at_ms"])]
    tracks = []
    if timed:
        first = min(e["at_ms"] for _, e in timed)
        last = max(e["at_ms"] for _, e in timed)
        length = last - first or 1

        def offset(at_ms):
            return f"{100 * ((at_ms - first) / length):.4f}%"

        for label, (start_id, start), (_, finish) in _v2_timeline_spans(timed):
            width = f"{100 * ((finish - start) / length):.4f}%"
            tracks.append(
                f'<div class="timing-lane"><span>{label}</span><div><a class="timing-span" '
                f'href="#{prefix}-{start_id}" data-timing-link style="--start:{offset(start)};--duration:{width}">'
                f'<span class="visually-hidden">{label} from {_text(start)} to {_text(finish)} ms</span></a></div></div>'
            )
        by_component = {}
        for index, event in timed:
            by_component.setdefault(event.get("component"), []).append((index, event))
        for component, markers in by_component.items():
            points = "".join(
                f'<a class="timing-point" href="#{prefix}-{index}" data-timing-link style="--start:{offset(event["at_ms"])}">'
                f'<span class="visually-hidden">{_label(event["type"])} at {_text(event["at_ms"])} ms</span></a>'
                for index, event in markers
            )
            tracks.append(f'<div class="timing-lane"><span>{_label(component)}</span><div>{points}</div></div>')
        axis = (
            f'<p class="meta">{_text(first)} to {_text(last)} ms</p>'
            '<label class="meta">Timeline zoom <select data-timing-zoom>'
            '<option value="1">100%</option><option value="2">200%</option>'
            '<option value="4">400%</option></select></label>'
        )
    else:
        axis = ""
    event_rows = "".join(
        f'<li id="{prefix}-{index}" tabindex="-1"><time>'
        + (_text(event["at_ms"]) + ' ms' if event.get("at_ms") is not None else "Time unavailable")
        + '</time><span>' + _label(event.get("component")) + ' · ' + _label(event.get("type"))
        + '</span><code>' + _text(event.get("event_id")) + '</code></li>'
        for index, event in enumerate(events)
    )
    return (
        '<section class="timeline"><h4>Clock ' + _text(clock) + '</h4>' + axis
        + ('<div class="timing-scroll" tabindex="0" aria-label="Timeline tracks">'
           '<div class="timing-grid">' + "".join(tracks) + '</div></div>' if tracks else '')
        + _details("Event details", '<ol>' + event_rows + '</ol>')
        + '</section>'
    )


def _v2_timeline(timeline, case_index):
    by_clock = {}
    for event in timeline:
        by_clock.setdefault(event.get("clock_id"), []).append(event)
    return "".join(
        _v2_timeline_clock(clock, events, case_index, index)
        for index, (clock, events) in enumerate(by_clock.items())
    ) or _empty("No timeline observations are available.")


def _v2_checks(task):
    content = task.get("evidence_content", {})
    checks = task.get("required_changes", [])
    items = []
    for check in sorted(checks, key=lambda check: {False: 0, None: 1, True: 2}.get(check["value"], 3)):
        identifier = check["requirement_id"]
        artifacts = [a for a in content.get("artifacts", []) if identifier in a.get("check_ids", [])
                     and a.get("reference", {}).get("source") == "run"]
        observed = "".join(
            f'<p class="meta">{_text(a.get("label") or "Observed output")}</p>'
            f'<pre class="evidence-content">{_text(a["content"])}</pre>'
            + ('<p class="meta">Content excerpt</p>' if a.get("truncated") else '')
            for a in artifacts
        )
        if not observed:
            observed = _empty("No observed content is available for this check.")
        pair = (
            f'<div class="expected-observed"><div><h4>Expected</h4><p>{_text(check["description"])}</p></div>'
            f'<div><h4>Observed</h4>{observed}</div></div>'
        )
        items.append(_details(
            _summary(_text(check["description"]), _text(identifier), _badge(PREDICATES[check["value"]])),
            pair + f'<p class="report-text">{_text(check["reason"])}</p>' + _evidence(check["evidence"]),
            expanded=not items,
        ))
    return "".join(items) or _empty("No task checks are available for this case.")


def _v2_case_detail(case, index, task, media, timeline, evidence_index):
    _, label = _v2_case_status(case)
    status, _ = _v2_case_status(case)
    title = case.get("title") or case["case_id"]
    grade_reason = task.get("case_grade", {}).get("reason")
    reason = case.get("reason") or grade_reason
    inputs = task.get("evidence_content", {}).get("inputs", [])
    input_content = "".join(
        f'<p class="meta">{_text(turn.get("label"))} · {_text(turn.get("turn_id"))}</p>'
        f'<pre class="evidence-content">{_text(turn.get("content"))}</pre>'
        for turn in inputs
    )
    refs = []
    for key in case.get("evidence_refs") or []:
        entry = evidence_index.get(key)
        if entry and isinstance(entry.get("reference"), dict):
            refs.append(entry["reference"])
    return (
        f'<article class="panel case-detail" id="case-{index}" data-case-detail aria-labelledby="case-title-{index}">'
        f'<span class="badge {TONES.get(status, "neutral")}">{_text(label)}</span>'
        f'<h2 id="case-title-{index}" tabindex="-1">{_text(title)}</h2>'
        + (f'<p class="report-text">{_text(reason)}</p>' if reason else "")
        + ('<h3>Input</h3>' + (input_content or _empty("No input text is available."))
           + '<h3>Checks</h3>' + _v2_checks(task) if task else "")
        + _details("Timeline", _v2_timeline(timeline, index))
        + _details("Media", "".join(_v2_media(item) for item in media) or _empty("No media is available."))
        + _evidence(refs)
        + _details("Raw case data", _fields(case, omit=("task_completion_index",)))
        + '</article>'
    )


def _v2_metric_details(groups, definitions, report):
    results = []
    for group in groups:
        rows = []
        for key, metric in group["metrics"].items():
            definition = definitions.get(key, {})
            value = (
                _v2_amount(metric, percentage=True)
                if metric.get("unit") == "ratio" else _value(metric.get("value"))
            )
            summary = _summary(_text(definition["label"]) if definition.get("label") else _label(key),
                               _v2_count(metric), value)
            description = "".join(
                f'<p>{_text(definition[field])}</p>'
                for field in ("description", "formula", "limitation") if definition.get(field)
            )
            population = report.get("populations", {}).get(metric.get("population_ref"), {})
            records = {key: report["evidence_index"][key] for key in metric.get("evidence_refs", [])
                       if key in report.get("evidence_index", {})}
            content = description + _fields(metric, omit=("evidence_refs",))
            if population:
                content += _details("Contributing records and exclusions", _fields(population))
            if records:
                content += _details("Source observations", _fields(records, label_keys=False))
            rows.append(_details(summary, content))
        context = " · ".join(_label(group[key]) for key in ("target_system", "input_modality", "execution_origin")
                             if group.get(key))
        results.append(f'<section class="panel"><h3>{context or "Results"}</h3>{"".join(rows)}</section>')
    return "".join(results)


def _v2_related(entries):
    result = {}
    for entry in entries:
        key = entry.get("case_id"), entry.get("run_id")
        result.setdefault(key, []).append(entry)
    return result


def _render_v2(report, sections):
    summary = report["summary"]
    groups, cases = summary["groups"], summary["case_results"]
    tasks = report.get("end_to_end", {}).get("task_completion", [])
    media = _v2_related(report.get("media", []))
    timeline = _v2_related(report.get("timeline", []))
    details = []
    for index, case in enumerate(cases):
        key = case["case_id"], case.get("run_id")
        task_index = case.get("task_completion_index")
        task = tasks[task_index] if type(task_index) is int and 0 <= task_index < len(tasks) else {}
        related_media = [item for item in media.get(key, [])
                         if item.get("dataset_revision", case["dataset_revision"]) == case["dataset_revision"]]
        events = [event for item in timeline.get(key, []) if item.get("dataset_revision") == case["dataset_revision"]
                  for event in item["events"]]
        details.append(_v2_case_detail(case, index, task, related_media, events, report.get("evidence_index", {})))
    scope = "Whole batch" if summary["scope"] == "batch" else "Whole report"
    scope_metrics = "".join(_v2_headlines(group) for group in groups)
    totals = summary.get("outcome_counts", {})
    if len(groups) > 1 and totals:
        coverage = (f'{_text(totals["execution_unknown"])} execution states unknown'
                    if totals.get("execution_unknown") else
                    f'{_text(totals["executed"])} of {_text(totals["selected"])} cases ran')
        scope_metrics = f'<p><strong>{scope}</strong> · {coverage}</p>' + scope_metrics
    if not scope_metrics:
        scope_metrics = '<p class="empty">Task success unavailable. No applicable cases.</p>'
    if "end_to_end" not in report:
        scope_metrics = '<p class="empty">See Metrics for component results.</p>'
        summary_body = '<p><a href="#metrics">View component metrics</a></p>'
        for section_id, title_text, data, completion_key in sections:
            if completion_key == "assignment_completion":
                summary_body += _completion(data, completion_key)
    elif len(cases) == 1:
        summary_body = details.pop()
    else:
        summary_body = f'<div class="panel batch-metrics">{scope_metrics}</div>{_v2_attention(cases, groups)}'
    statuses = dict(_v2_case_status(case) for case in cases)
    options = "".join(f'<option value="{_text(status)}">{_text(label)}</option>'
                      for status, label in sorted(statuses.items(), key=lambda item: item[1]))
    rows = "".join(_v2_case_row(case, index) for index, case in enumerate(cases))
    supplementary = "".join(_owner(*section) for section in sections)
    custom, failures = [], []
    for result in report.get("collector_results", []):
        for family, item in result["collectors"].items():
            if item.get("mode") == "disabled":
                continue
            collector_scope = {"case": result["case_id"], "run": result["run_id"], "family": family}
            custom.append({**collector_scope, "kind": item.get("kind"), "version": item.get("package_version"),
                           "observations": item.get("observations"), "evidence": item.get("evidence")})
            if item.get("diagnostics") or item.get("reason"):
                failures.append({**collector_scope, "reason": item.get("reason"), "diagnostics": item.get("diagnostics")})
    metrics = _v2_metric_details(groups, report.get("metric_definitions", {}), report)
    if custom:
        metrics += _details("Collector observations", _value(custom))
    issues = _issues(report["evaluation_issues"])
    diagnostics = issues + _judge_usage(report["judge_usage"])
    if failures:
        diagnostics += _details("Collection gaps", _value(failures))
    context = _identity(report["identity"], report["collection_coverage"])
    title = report_title(report["identity"])
    template_dir = Path(__file__).with_name("templates")
    script = (template_dir / "report_v2.js").read_text(encoding="utf-8")
    digest = b64encode(sha256(script.encode("utf-8")).digest()).decode("ascii")
    slots = {
        "title": title, "csp_hash": digest, "script": script, "data": _v2_json(report),
        "summary": summary_body, "details": "".join(details), "metrics": metrics + supplementary,
        "diagnostics": diagnostics, "context": context, "sidebar": scope_metrics,
        "scope": scope, "options": options, "rows": rows,
        "case_count": str(len(cases)),
    }
    template = (template_dir / "report_v2.html").read_text(encoding="utf-8")
    return re.sub(r"@@([a-z_]+)@@", lambda match: slots[match[1]], template)

def render_html(report: dict) -> str:
    """Display recorded evaluation outcomes without changing the report or its scores."""
    sections = []
    if "end_to_end" in report:
        sections.append(("end-to-end", "End-to-end", report["end_to_end"], "task_completion"))
    sections.extend(
        (key, COMPONENTS[key], data, "assignment_completion" if "assignment_completion" in data else None)
        for key, data in report.get("components", {}).items()
    )
    if report["identity"]["report_schema_revision"] == 2:
        return _render_v2(report, sections)
    destinations = [(key, title) for key, title, _, _ in sections]
    batch = report.get("live_batch")
    if batch:
        destinations.insert(0, ("run-results", "Run results"))
    destinations.extend((("identity", "Evaluation identity"), ("issues", "Evaluation issues"),
                         ("judge-usage", "Evaluator judge usage")))
    nav = "".join(f'<a href="#{key}">{title}</a>' for key, title in destinations)
    body = "".join(_owner(*section) for section in sections)
    if batch:
        body = _live_batch(batch) + "\n" + body
    context = _identity(report["identity"], report["collection_coverage"])
    title = report_title(report["identity"])
    path = Path(__file__).with_name("templates") / "report.html"
    slots = {
        "title": f"<title>{title}</title>",
        "heading": f"<h1>{title}</h1>",
        "exports": (
            '<div class="exports" role="group" aria-label="Download report data">'
            '<a href="report.json" download>JSON</a>'
            '<a href="report.md" download>Markdown</a></div>'
        ),
        "nav": nav,
        "content": "\n".join((
            body, context, _issues(report["evaluation_issues"]), _judge_usage(report["judge_usage"]),
        )),
    }

    def replace_slot(match):
        name = match[1]
        if name not in slots:
            raise ValueError(f"Unexpected or repeated HTML report slot: {name}")
        return slots.pop(name)

    document = REPORT_SLOT.sub(replace_slot, path.read_text(encoding="utf-8"))
    if slots:
        raise ValueError(f"Missing HTML report slots: {', '.join(slots)}")
    return document
