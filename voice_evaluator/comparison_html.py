"""Render the saved-report comparison as standalone HTML."""

import json

from .html_report import _badge, _details, _evidence, _fields, _label, _text


def _finding(result):
    if result is None:
        return "<p>Finding unavailable.</p>"
    observation = result.get("observation")
    body = f'<p>{_text(result["reason"])}</p>'
    if observation is not None:
        if observation["availability"] == "known":
            values = json.dumps(observation["values"], indent=2, ensure_ascii=False)
            body += f"<pre><code>{_text(values)}</code></pre>"
        else:
            body += f'<p>Observed value unavailable. {_text(observation["reason"])}</p>'
    body += _evidence(result["evidence"])
    return _details(_badge(result["status"]), body, expanded=True)


def _row(title, comparison, expected=None):
    transition = comparison["transition"]
    expectation = f'<p>{_text(expected)}</p>' if expected is not None else ""
    label = _label(transition) if transition is not None else "Excluded from task deltas"
    return (
        f'<tr><th scope="row">{title}{expectation}<p class="transition">{label}</p></th>'
        f'<td>{_finding(comparison["baseline"])}</td><td>{_finding(comparison["candidate"])}</td></tr>'
    )


def _case(case):
    rows = _row("Task verdict", case["task"])
    for check in case["requirements"]:
        title = f'<code>{_text(check["requirement_id"])}</code><br>{_text(check["checkpoint"])}'
        rows += _row(title, check, check["expected"])
    excluded = "".join(
        f'<li><code>{_text(item["requirement_id"])}</code> · {_text(item["checkpoint"])}'
        f'{_fields(item["reasons"])}</li>' for item in case["requirement_coverage"]
    )
    return (
        f'<article><h3>{_text(case["case_id"])}</h3><p>{_text(case["dataset_revision"])}</p>'
        '<div class="table-wrap"><table><thead><tr><th scope="col">Finding</th>'
        + "".join(
            f'<th scope="col">{_label(side)}<p>{_text(case[side]["evaluated_version"])}'
            f' · <code>{_text(case[side]["run_id"])}</code></p></th>' for side in ("baseline", "candidate")
        ) + f'</tr></thead><tbody>{rows}</tbody></table></div>'
        + (_details("Unpaired requirements", f"<ul>{excluded}</ul>", expanded=True) if excluded else "")
        + "</article>"
    )


def _coverage(coverage):
    excluded = []
    for case in coverage["cases"]:
        if case["reasons"]:
            title = f'{_text(case["case_id"])} · {_text(case["dataset_revision"])}'
            identities = {name: [
                {field: run[field] for field in ("run_id", "evaluated_version", "case_revision") if field in run}
                for run in case[name]
            ] for name in ("baseline", "candidate")}
            excluded.append(_details(title, _fields(case["reasons"]) + _fields(identities)))
    return _fields(coverage, omit=("cases",)) + "".join(excluded)


def _deltas(cohorts):
    if not cohorts:
        return "<p>No comparable task cases. Category deltas are unavailable.</p>"
    return "".join(
        f'<h3>{_text(row["dataset_revision"])}</h3><p>{_text(row["baseline_version"])} → '
        f'{_text(row["candidate_version"])} · {_text(row["denominator"])} comparable cases</p>'
        '<div class="table-wrap"><table><thead><tr><th scope="col">Category</th><th scope="col">Baseline count</th>'
        '<th scope="col">Candidate count</th><th scope="col">Change (percentage points)</th></tr></thead><tbody>'
        + "".join(
            f'<tr><th scope="row">{_label(status)}</th><td>{_text(stats["baseline_count"])}</td>'
            f'<td>{_text(stats["candidate_count"])}</td><td>{_text(stats["delta_percentage_points"])}</td></tr>'
            for status, stats in row["categories"].items()
        ) + "</tbody></table></div>" + _fields(row["transitions"])
        for row in cohorts
    )


def render_comparison_html(comparison):
    cases = "".join(_case(case) for case in comparison["cases"]) or "<p>No matching end-to-end task findings.</p>"
    sources = "".join(_details(_label(side), _fields(source)) for side, source in comparison["sources"].items())
    return f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Voice Agent Evaluator end-to-end comparison</title>
<style>
:root {{ color-scheme: light dark; font: 16px/1.5 system-ui, sans-serif; }}
body {{ margin: auto; padding: 2rem 1rem; max-width: 72rem; }}
article, section {{ margin-block: 2rem; }}
.table-wrap {{ overflow-x: auto; }}
table {{ border-collapse: collapse; width: 100%; min-width: 40rem; table-layout: fixed; }}
th, td {{ border-bottom: 1px solid GrayText; padding: .6rem; text-align: left; vertical-align: top; }}
th p, td p {{ margin: .4em 0; }}
details {{ margin: .3rem 0; }}
summary {{ cursor: pointer; }}
dt {{ font-weight: 600; }}
dd {{ margin-inline-start: 1em; }}
.transition {{ font-weight: 500; }}
.badge {{ border: 1px solid currentColor; padding: .08em .4em; border-radius: .35em; }}
pre {{ white-space: pre-wrap; }}
code, dd {{ overflow-wrap: anywhere; }}
</style>
</head>
<body>
<main>
<h1>Voice Agent Evaluator end-to-end comparison</h1>
<p><a href="comparison.json" download>Download JSON</a></p>
<section><h2>Cases and required changes</h2>{cases}</section>
<section><h2>Task category changes</h2>{_deltas(comparison["task_category_deltas"])}</section>
<section><h2>Coverage</h2>{_coverage(comparison["coverage"])}</section>
<section><h2>Source reports</h2>{sources}</section>
</main>
</body>
</html>
'''
