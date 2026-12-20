import json
import re
import unittest
from copy import deepcopy

from voice_evaluator.evaluate import _evaluate_fixtures
from voice_evaluator.html_report import render_html

from test_html_report import pair


def sample_report():
    report = _evaluate_fixtures((pair("CALENDAR.success"), pair("CALENDAR.incomplete")))
    report["identity"]["report_schema_revision"] = 2
    report["summary"] = {
        "scope": "batch",
        "groups": [{
            "group_id": "test",
            "target_system": "Test agent",
            "execution_origin": "simulated",
            "input_modality": "voice",
            "outcome_counts": {"selected": 3, "executed": 2, "decidable": 2, "unexecuted": 1},
            "metrics": {
                "task_success_rate": {"value": .5, "numerator": 1, "denominator": 2, "unit": "ratio"},
                "recognition_pass_rate": {"value": 1, "numerator": 2, "denominator": 2, "unit": "ratio"},
                "median_wait_ms": {"value": 1300, "denominator": 2, "unit": "ms"},
                "observed_tokens": {"value": None, "availability": "incomplete", "numerator": 1,
                                    "denominator": 2, "details": {"observed_subtotal": 625}},
            },
        }],
        "case_results": [{
            "case_id": task["case_id"], "dataset_revision": task["dataset_revision"], "run_id": task["run_id"],
            "verdict": task["case_grade"]["category"], "task_completion_index": i,
        } for i, task in enumerate(report["end_to_end"]["task_completion"])] + [{
            "case_id": "UNEXECUTED-01",
            "dataset_revision": "test",
            "status": "blocked",
            "reason": "Fixture missing",
        }],
    }
    record = report["identity"]["records"][0]
    report["collector_results"] = [{
        **{k: record[k] for k in ("case_id", "case_revision", "dataset_revision", "run_id")},
        "collectors": {"custom": {"observations": {"observation": '</script><img src=x onerror="alert(1)">&'}}}
    }]
    return report


class RevisionTwoHtmlTests(unittest.TestCase):
    def test_saved_results_and_evidence_are_statically_visible(self):
        report = sample_report()
        before = deepcopy(report)
        html = render_html(report)
        self.assertEqual(report, before)
        for value in (
            "50.0%", "1 of 2 decidable cases passed", "2 of 3 cases ran", "Observed token subtotal",
            "625", "UNEXECUTED-01", "Fixture missing", "Case detail", "Expected", "Observed",
        ):
            self.assertIn(value, html)
        self.assertNotIn("Previous layout", html)

    def test_embedded_data_is_canonical_and_inert(self):
        report = sample_report()
        html = render_html(report)
        data = re.search(r'<script type="application/json" id="evaluation-data">(.*?)</script>', html, re.S)
        self.assertEqual(json.loads(data[1]), report)
        self.assertNotIn("<img src=x", html)

    def test_missing_metric_and_invalid_media(self):
        report = sample_report()
        metric = report["summary"]["groups"][0]["metrics"]["task_success_rate"]
        metric.update(value=None, reason="No decisive outcomes")
        report["media"] = [{
            "case_id": "UNEXECUTED-01", "path": "https://example.invalid/image.png",
            "media_type": "image/png", "sha256": "0" * 64,
        }]
        html = render_html(report)
        self.assertIn("No decisive outcomes", html)
        self.assertIn("No media is available", html)
        self.assertNotIn('<img src="https://', html)
