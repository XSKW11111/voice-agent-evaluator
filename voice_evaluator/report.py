from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import replace
from html import escape
import json
from pathlib import Path
from statistics import median

from .report_package import collect_media, media_references, publish
from .html_report import render_html, report_title
from .model import REVISION, RUBRIC_REVISION, SCALES, dimension, plain

PROTECTED_NAMES = {
    "dataset", "runs", "scripts", "docs", "voice_evaluator", "tests",
    ".git", ".agents", ".codex", ".aws", "README", "README.md",
}


def task_evidence_content(record, findings):
    """Project text already bound to this case and its reported findings."""
    inputs = []
    for turn in record.turns:
        turn_id = turn["turn_id"]
        prompt = record.artifact("run", f"evidence/inputs/{turn_id}.txt")
        label = "Recorded submitted prompt"
        if prompt is None and "text_ref" in turn:
            if len(record.turns) == 1:
                prompt = record.artifact("run", "evidence/submitted-prompt.txt")
            if prompt is None:
                prompt = record.artifact("case", turn["text_ref"])
                label = "Authored text prompt"
        if prompt is not None:
            inputs.append({
                "turn_id": turn_id,
                "label": label,
                "content": prompt.value,
                "path": prompt.ref.path,
            })
        reference = record.references.get(turn_id, {}).get("reference_text")
        if reference and (prompt is None or "text_ref" not in turn):
            inputs.append({
                "turn_id": turn_id,
                "label": "Authored prompt transcript",
                "content": reference,
            })

    artifacts = {}
    for finding in findings:
        for ref in finding["evidence"]:
            artifact = record.artifact(ref["source"], ref["path"])
            if artifact is None:
                continue
            preview_ref, content, title = artifact.ref, artifact.value, None
            if (record.identity.get("case_id") == "BROWSER-ADDRESS-01"
                    and finding["requirement_id"] == "exact_editable_value"
                    and ref["source"] == "run" and ref["path"] == "evidence/snapshots/after-T1/browser.json"
                    and artifact.media_type == "application/json" and isinstance(content, Mapping)):
                bar = content.get("editable_value")
                content = bar.get("value") if isinstance(bar, Mapping) else None
                preview_ref = replace(artifact.ref, selector="match fields=;json_path=editable_value")
                title = "Observed address bar"
            elif (ref["source"] == "run" and ref["origin"] == "simulated"
                  and ref["path"].startswith("evidence/snapshots/")
                  and artifact.media_type == "application/json" and not ref["selector"]):
                content = json.dumps(plain(content), ensure_ascii=False, indent=2)
                title = "Simulated snapshot · " + ref["path"].split("/")[-1]
            elif artifact.media_type not in ("text/plain", "text/markdown"):
                continue
            if preview_ref.report() != ref or not isinstance(content, str):
                continue
            preview = artifacts.setdefault(preview_ref, {
                "reference": ref,
                "content": content[:4000],
                "truncated": len(content) > 4000,
                "check_ids": [],
            })
            if title:
                preview["label"] = title
            preview["check_ids"].append(finding["requirement_id"])
    return {"inputs": inputs, "artifacts": list(artifacts.values()), "media_refs": list(media_references(record))}


def distributions(owner, grades):
    groups = defaultdict(list)
    for identity, item in grades:
        if item["owner"] != owner or not item["metric_id"].startswith(owner + ".") or (
            item["dimension"] != dimension(owner)
        ):
            raise ValueError("judgment owner does not match its report section")
        group = (
            item["metric_id"], item["scale"], identity.get("dataset_revision"),
            identity.get("collection_purpose"), identity.get("execution_origin"),
            identity.get("evaluated_version"), identity.get("batch_id"),
            item["grader_revision"], item["rubric_revision"],
        )
        groups[group].append((identity, item))
    result = []
    for group, values in groups.items():
        metric_id, scale, dataset_revision, purpose, origin, version, batch_id, grader, rubric = group
        categories = tuple(SCALES[scale])
        counts = Counter(item["category"] for _, item in values)
        denominator = len(values)
        result.append({
            "dimension": dimension(owner), "owner": owner, "metric_id": metric_id,
            "scale": scale, "dataset_revision": dataset_revision,
            "collection_purpose": purpose, "execution_origin": origin,
            "evaluated_version": version, "batch_id": batch_id,
            "grader_revision": grader, "rubric_revision": rubric,
            "case_ids": [identity.get("case_id") for identity, _ in values],
            "denominator": denominator,
            "counts": {category: counts[category] for category in categories},
            "percentages": {category: round(100 * counts[category] / denominator, 4) for category in categories},
        })
    return result


def summarize_measurements(owner, measurements):
    groups = defaultdict(list)
    for identity, item in measurements:
        if item["owner"] != owner or item["dimension"] != dimension(owner) or (
            not item["metric_id"].startswith(owner + ".")
        ):
            raise ValueError("measurement owner does not match its report section")
        comparison = (
            identity.get("family") if owner == "e2e"
            else item["details"].get("operation") or identity.get("family")
        )
        key = (
            item["metric_id"], item["unit"], item["origin"],
            identity.get("dataset_revision"), identity.get("evaluated_version"), comparison,
            identity.get("collection_purpose"), identity.get("execution_origin"),
        )
        groups[key].append(item)
    result = []
    for (metric_id, unit, origin, revision, version, comparison, purpose, execution_origin), records in groups.items():
        numbers = []
        for record in records:
            if record["availability"] == "known":
                value = record["value"]
                if isinstance(value, dict):
                    value = value.get("total")
                if type(value) in (int, float):
                    numbers.append(value)
        result.append({
            "owner": owner, "dimension": dimension(owner), "metric_id": metric_id,
            "cohort": comparison, "dataset_revision": revision, "evaluated_version": version,
            "collection_purpose": purpose, "execution_origin": execution_origin,
            "unit": unit, "origin": origin, "observations": len(records), "exact_samples": len(numbers),
            "availability_counts": dict(Counter(record["availability"] for record in records)),
            "median": median(numbers) if numbers else None,
            "min": min(numbers) if numbers else None, "max": max(numbers) if numbers else None,
        })
    return result


def section(owner, entries):
    completions, quality, efficiency, grades, measurements, coverage, limits, cases = (
        [], defaultdict(list), defaultdict(list), [], [], Counter(), defaultdict(Counter), []
    )
    transcriptions = []
    for identity, result in entries:
        coverage[result["participation"]] += 1
        case_id = identity.get("case_id")
        cases.append({
            "case_id": case_id, "run_id": identity.get("run_id"),
            "collection_purpose": identity.get("collection_purpose"),
            "participation": result["participation"], "invocation_ids": list(result["invocations"]),
        })
        for metric, reason in result["limits"].items():
            limits[metric][reason] += 1
        for item in result["completion"]:
            completions.append(item)
            grades.append((identity, item["case_grade"]))
        for identifier, data in result["quality"].items():
            quality[identifier].append(data)
            grades.append((identity, data["case_grade"]))
        for item in result["efficiency"]:
            efficiency[item["metric_id"]].append({"case_id": case_id, **item})
            measurements.append((identity, item))
        transcriptions.extend({"case_id": case_id, **item} for item in result["transcriptions"])
    first_key = None
    if owner == "e2e":
        first_key = "task_completion"
    elif owner in ("execution_agent", "subagent"):
        first_key = "assignment_completion"
    value = {first_key: completions} if first_key else {}
    value.update({
        "cases": cases,
        "quality": dict(quality),
        "efficiency": dict(efficiency),
        "distributions": distributions(owner, grades),
        "efficiency_summaries": summarize_measurements(owner, measurements),
        "coverage": {
            "exercised": coverage["exercised"], "not_exercised": coverage["not_exercised"],
            "unknown": coverage["unknown"], "case_count": sum(coverage.values()),
        },
        "applicability_limits": {metric: dict(reasons) for metric, reasons in limits.items()},
        "output_transcriptions": transcriptions,
    })
    return value


def permitted_destination(directory, input_roots):
    requested = Path(directory).expanduser()
    if requested.is_symlink():
        raise ValueError("report directory cannot be a symlink")
    destination = requested.resolve()
    roots = {Path(root).resolve() for root in input_roots}
    roots.add(Path(__file__).resolve().parent.parent)
    for root in tuple(roots):
        for ancestor in root.parents:
            if ancestor.name in ("dataset", "runs"):
                roots.add(ancestor)
    for root in roots:
        if root.name == "voice_evaluator" or root == Path(__file__).resolve().parent.parent:
            if any(destination.is_relative_to(root / name) for name in PROTECTED_NAMES):
                raise ValueError("report directory resolves inside a protected evaluator path")
            continue
        if destination.is_relative_to(root) or root.is_relative_to(destination):
            raise ValueError("report directory overlaps a case or run input")
    if any(part in PROTECTED_NAMES for part in destination.parts):
        raise ValueError("report directory resolves inside a protected path")
    if destination.exists():
        raise FileExistsError("report directory must be new")
    if not destination.parent.is_dir():
        raise FileNotFoundError("report directory's parent must already exist")
    return destination


def write_reports(report, directory, input_roots, requests=None):
    from .report_contract import finalize_report

    roots = tuple(input_roots)
    destination = permitted_destination(directory, roots)
    media, files = collect_media(report, roots)
    report = finalize_report({**report, "media": media} if media else report)
    outputs = {
        "report.json": json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
        "report.md": markdown(report),
        "report.html": render_html(report),
    }
    if requests is not None:
        outputs["judge-requests.json"] = json.dumps(requests, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    files.update({name: content.encode("utf-8") for name, content in outputs.items()})
    return publish(destination, files)


def _literal(value):
    text = escape(" ".join(str(value).splitlines()), quote=False)
    return text.translate(str.maketrans({"|": "&#124;", "`": "&#96;", "[": "&#91;", "]": "&#93;"}))


def _evidence_line(refs):
    return ", ".join(
        f"`{_literal(ref['path'])}{('#' + _literal(ref['selector'])) if ref['selector'] else ''}`"
        for ref in refs
    )


def _judgment_lines(grade):
    headline = (
        f"- `{grade['metric_id']}` · `{_literal(str(grade['scope']))}` · "
        f"**{grade['category']}** · {grade['method']} · {grade['origin']}. {_literal(grade['reason'])}"
    )
    evidence = _evidence_line(grade["evidence"])
    if evidence:
        headline += f" Evidence {evidence}."
    return headline


def _markdown_section(section_data):
    lines = []
    for metric, values in section_data["quality"].items():
        lines.extend(("", f"#### {metric}", ""))
        for case in values:
            lines.append(_judgment_lines(case["case_grade"]))
            if len(case["occurrences"]) > 1:
                lines += ["  " + _judgment_lines(grade) for grade in case["occurrences"]]
    lines.extend(("", "#### Coverage", ""))
    for label, count in section_data["coverage"].items():
        lines.append(f"- {label.replace('_', ' ')}: {count}")
    for metric, reasons in section_data["applicability_limits"].items():
        for reason, count in reasons.items():
            lines.append(f"- `{metric}` excluded for {count} case(s). {_literal(reason)}")
    if section_data["distributions"]:
        lines.extend(("", "#### Distributions", ""))
        for entry in section_data["distributions"]:
            labels = ", ".join(
                f"{category} {count} ({entry['percentages'][category]:.2f}%)"
                for category, count in entry["counts"].items()
            )
            lines.append(
                f"- `{entry['metric_id']}` · `{_literal(entry['collection_purpose'])}` · "
                f"{entry['denominator']} applicable cases · {labels}."
            )
    lines.extend(("", "#### Efficiency", ""))
    for metric, values in section_data["efficiency"].items():
        for entry in values:
            value = entry["value"]
            amount = f"{_literal(value)} {entry['unit'] or ''}" if value is not None else _literal(entry["reason"])
            endpoint_ids = ", ".join(_literal(point["event_id"]) for point in entry["endpoints"])
            endpoints = f" Endpoints `{endpoint_ids}`." if endpoint_ids else ""
            lines.append(
                f"- `{metric}` · `{_literal(entry['case_id'])}` · `{_literal(entry['scope'])}` · "
                f"{entry['availability']} · {entry['origin']} · {amount}.{endpoints}"
            )
    return lines


def markdown(report):
    identity = report["identity"]
    lines = ["# " + report_title(identity), ""]
    totals = report.get("summary", {}).get("outcome_counts")
    if totals:
        lines.extend((f"Selected {totals['selected']} · Executed {totals['executed']} · "
                      f"Unknown execution {totals['execution_unknown']} · Decidable {totals['decidable']}", ""))
    for group in report.get("summary", {}).get("groups", []):
        lines.extend(("## Summary", "", f"Group `{_literal(group['group_id'])}`", ""))
        for name, metric in group["metrics"].items():
            value = metric["value"]
            result = str(value) if value is not None else metric.get("reason") or "unavailable"
            if metric.get("numerator") is not None and metric.get("denominator") is not None:
                result += f" ({metric.get('numerator')}/{metric['denominator']})"
            refs = ", ".join(metric["evidence_refs"])
            detail = f" · Evidence {_literal(refs)}" if refs else ""
            lines.append(f"- `{name}` · {_literal(result)} · `{_literal(metric['population_ref'])}`{detail}")
        lines.append("")
    if report.get("metric_definitions"):
        lines.extend(("## Definitions", ""))
        for name, definition in report["metric_definitions"].items():
            lines.append(f"- `{name}` v{definition['definition_version']} · {_literal(definition['formula'])}")
        lines.append("")
    for case in report.get("summary", {}).get("case_results", []):
        citations = ", ".join(case.get("evidence_refs", []))
        if citations:
            lines.append(f"- `{_literal(case['case_id'])}` · Evidence {_literal(citations)}")
    if batch := report.get("live_batch"):
        lines.extend(("## Run results", ""))
        for case in batch["cases"]:
            summary = f"- `{_literal(case['case_id'])}` · {_literal(case['status'])}."
            if case.get("reason"):
                summary += f" {_literal(case['reason'])}"
            lines.append(summary)
        lines.append("")
    if "end_to_end" in report:
        data = report["end_to_end"]
        lines.extend(("## End-to-end", "", "### Task completion", ""))
        for completion in data["task_completion"]:
            lines.append(_judgment_lines(completion["case_grade"]))
            for finding in completion["required_changes"]:
                value = {True: "verified", False: "unmet", None: "unknown"}[finding["value"]]
                evidence = _evidence_line(finding["evidence"])
                citations = f" Evidence {evidence}." if evidence else ""
                lines.append(
                    f"  - `{_literal(finding['requirement_id'])}` · `{_literal(finding['checkpoint'])}` · {value}. "
                    f"{_literal(finding['reason'])}{citations}"
                )
        lines += _markdown_section(data)
    if "components" in report:
        lines.extend(("", "## Individual components"))
        titles = {"gpt_live": "GPT Live", "execution_agent": "Execution agent", "subagents": "Sub-agents"}
        for key, data in report["components"].items():
            lines.extend(("", "### " + titles[key], ""))
            for completion in data.get("assignment_completion", ()):
                lines.append(_judgment_lines(completion["case_grade"]))
                if len(completion["occurrences"]) > 1:
                    lines += ["  " + _judgment_lines(item) for item in completion["occurrences"]]
            lines += _markdown_section(data)
    lines.extend(("", "## Evaluation identity", ""))
    lines.append(f"Grader `{REVISION}`, rubric `{RUBRIC_REVISION}`, suite `{identity['suite']}`.")
    for item in identity["records"]:
        lines.append(
            f"- `{_literal(item.get('case_id'))}` · `{_literal(item.get('run_id'))}` · "
            f"`{_literal(item.get('dataset_revision'))}` · `{_literal(item.get('evaluated_version'))}` · "
            f"{_literal(item.get('execution_origin'))} · `{_literal(item.get('collection_purpose'))}`."
        )
    lines.extend(("", "## Collection coverage", ""))
    for item in report["collection_coverage"]:
        lines.append(
            f"- `{_literal(item['collection_purpose'])}` · `{_literal(item['dataset_revision'])}` · "
            f"{item['requested_case_count']} requested tasks, {item['attempted_case_count']} attempted, "
            f"{item['available_run_count']} available run records."
        )
    if report["evaluation_issues"]:
        lines.extend(("", "## Evaluation issues", ""))
        for item in report["evaluation_issues"]:
            lines.append(
                f"- `{_literal(item.get('case_id'))}` · `{_literal(item['code'])}` · {_literal(item['reason'])}"
            )
    if report["judge_usage"]["records"]:
        lines.extend(("", "## Evaluator judge usage", ""))
        for entry in report["judge_usage"]["records"]:
            amounts = []
            if entry["amounts"] is not None:
                amounts.append(f"token counts `{_literal(entry['amounts'])}`")
            if entry["provider_metrics"] is not None:
                amounts.append(f"provider metrics `{_literal(entry['provider_metrics'])}`")
            lines.append(f"- `{_literal(entry['adapter_id'])}` · {entry['origin']} · " + ", ".join(amounts) + ".")
    return "\n".join(lines) + "\n"
