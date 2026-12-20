"""Render the evaluator's report data as a self-contained HTML document."""

import re
from html import escape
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


def render_html(report: dict) -> str:
    """Display recorded evaluation outcomes without changing the report or its scores."""
    sections = []
    if "end_to_end" in report:
        sections.append(("end-to-end", "End-to-end", report["end_to_end"], "task_completion"))
    sections.extend(
        (key, COMPONENTS[key], data, "assignment_completion" if "assignment_completion" in data else None)
        for key, data in report.get("components", {}).items()
    )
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
