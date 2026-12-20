from copy import deepcopy
from html.parser import HTMLParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from voice_evaluator import RecordingJudge
from voice_evaluator.__main__ import _fixture_main
from voice_evaluator.evaluate import _evaluate_benchmark, _evaluate_fixture, _evaluate_fixtures
from voice_evaluator.html_report import render_html
from voice_evaluator.model import Evidence, EvidenceRef
from voice_evaluator.report_contract import finalize_report
from voice_evaluator.report import task_evidence_content


ROOT = Path(__file__).resolve().parent.parent
UNTRUSTED = 'Moved the meeting. <img src=x onerror="alert(1)"> & confirmed.'


def pair(case_id):
    return (
        ROOT / "dataset" / "voice-agent-evaluator-en-001" / "cases" / case_id,
        ROOT / "runs" / "simulated-v1" / (case_id + ".canonical"),
    )


class ReportPage(HTMLParser):
    def __init__(self, document):
        super().__init__()
        self.tags = []
        self.fragments = []
        self.in_style = False
        self.feed(document)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        if tag in ("style", "script"):
            self.in_style = True

    def handle_endtag(self, tag):
        if tag in ("style", "script"):
            self.in_style = False

    def handle_data(self, data):
        if not self.in_style and data.strip():
            self.fragments.append(data.strip())

    @property
    def text(self):
        return " ".join(self.fragments)


class TranscriptJudge:
    adapter_id = "test-transcript-judge"
    origin = "simulated"
    capabilities = frozenset({"transcription", "text"})

    def transcribe(self, request):
        return {
            "text": UNTRUSTED, "reason": "Test transcript bound to the source audio.",
            "evidence_ids": ["E1"], "provider_metrics": {"seconds": 2.75},
        }

    def judge(self, request):
        if request["metric_id"] != "e2e.content_accuracy":
            return None
        observed = next(entry["id"] for entry in request["evidence"] if not entry["role"].startswith("reference"))
        return {
            "category": "full_pass", "score": 2, "reason": "Test accuracy grade.",
            "findings": [
                {"item_id": item["item_id"], "finding": "satisfied", "reason": "Test item finding.",
                 "evidence_ids": [observed]}
                for item in request["items"]
            ],
            "usage": {"input_tokens": 50, "output_tokens": 12},
            "response_model": "test-model",
        }


class HtmlReportTests(unittest.TestCase):
    def test_blocked_batch_report_renders_without_an_attempt_or_verdict(self):
        report = _evaluate_benchmark([], "e2e", None, allow_empty=True)
        report["live_batch"] = {"batch_id": "batch-test", "evaluation_id": "eval-test", "cases": [{
            "case_id": "BROWSER-ADDRESS-01", "dataset_revision": "voice-agent-evaluator-benchmark-browser-en-001",
            "case_revision": 1, "status": "blocked", "reason": "Missing <BlackHole> & Mac permissions",
        }]}
        html = render_html(report)
        self.assertIn('id="run-results"', html)
        self.assertIn("Missing &lt;BlackHole&gt; &amp; Mac permissions", html)
        self.assertEqual(report["identity"]["records"], [])
        self.assertEqual(report["end_to_end"]["task_completion"], [])

    def test_spoken_input_shows_submitted_prompt_and_authored_reference(self):
        path = "evidence/inputs/T1.txt"
        observed = SimpleNamespace(value="Transcribed words", ref=SimpleNamespace(path=path))
        record = SimpleNamespace(turns=[{"turn_id": "T1"}], references={"T1": {"reference_text": "Authored words"}},
                                 artifact=Mock(return_value=observed))
        inputs = task_evidence_content(record, [])["inputs"]
        record.artifact.assert_called_once_with("run", path)
        self.assertEqual([(row["label"], row["content"]) for row in inputs], [
            ("Recorded submitted prompt", "Transcribed words"), ("Authored prompt transcript", "Authored words"),
        ])

    def test_address_bar_preview_exposes_only_the_cited_editable_value(self):
        path = "evidence/snapshots/after-T1/browser.json"
        reference = EvidenceRef("run", path, "", "a" * 64, "measured")
        observed = Evidence(reference, {"editable_value": {"value": "wrong text"}, "private_field": "excluded"},
                            "application/json")
        record = SimpleNamespace(turns=[], identity={"case_id": "BROWSER-ADDRESS-01"},
                                 artifact=Mock(return_value=observed))
        cited = {**reference.report(), "selector": "match fields=;json_path=editable_value"}
        finding = {"requirement_id": "exact_editable_value", "evidence": [cited]}
        previews = task_evidence_content(record, [finding])["artifacts"]
        self.assertEqual([(row["label"], row["content"]) for row in previews], [("Observed address bar", "wrong text")])
        cited["sha256"] = "b" * 64
        self.assertEqual(task_evidence_content(record, [finding])["artifacts"], [])

    def test_template_contains_a_standalone_mock_report(self):
        template = ROOT / "voice_evaluator" / "templates" / "report.html"
        page = ReportPage(template.read_text(encoding="utf-8"))
        for text in ("Mock data", "DEMO-01", "Partially succeeded", "Input", "Expected output",
                     "Evidence checked", "Loading dock at 11:00 AM", "Loading dock: 11:30 AM"):
            self.assertIn(text, page.text)
        ids = {attrs["id"] for _, attrs in page.tags if "id" in attrs}
        for tag, attrs in page.tags:
            if tag == "a":
                self.assertTrue(attrs["href"].startswith("#"))
                self.assertIn(attrs["href"][1:], ids)

    def test_report_displays_grades_tri_states_and_scoped_measurements(self):
        report = _evaluate_fixtures((
            pair("CALENDAR.success"), pair("CALENDAR.incomplete"), pair("RESEARCH.success"),
        ))
        original = deepcopy(report)
        page = ReportPage(render_html(report))
        self.assertEqual(report, original)

        self.assertNotIn("Mock data", page.text)
        self.assertNotIn("DEMO-01", page.text)
        section_ids = [attrs.get("id") for _, attrs in page.tags]
        self.assertLess(section_ids.index("results"), section_ids.index("end-to-end"))
        self.assertLess(section_ids.index("end-to-end"), section_ids.index("identity"))
        self.assertLess(page.text.index("Case grades · 3"), page.text.index("3 applicable cases · Completion"))
        self.assertLess(page.text.index("Task completion"), page.text.index("Quality grades"))
        self.assertIn("This collection uses control cases to validate the evaluator.", page.text)
        self.assertIn("Succeeded No numeric score · Completion", page.text)
        self.assertIn("Failed No numeric score · Completion", page.text)
        self.assertIn("Could not be verified No numeric score · Completion", page.text)
        self.assertIn("Pass Score 1 · Binary", page.text)
        self.assertIn("Fail Score 0 · Binary", page.text)
        self.assertIn("Could not be verified No numeric score · Binary", page.text)
        self.assertIn("Verified event ID, interval and timezone match", page.text)
        self.assertIn("Unmet", page.text)
        self.assertIn("Unknown judge capability text is unavailable", page.text)
        self.assertIn("3 applicable cases · Completion", page.text)
        self.assertIn("1 (33.3333%)", page.text)
        self.assertIn("CALENDAR.success 1300 ms Known", page.text)
        self.assertIn("Measurement endpoints", page.text)
        self.assertIn("evidence/events.jsonl#line:", page.text)
        self.assertIn("RESEARCH.success 590 provider_tokens Known", page.text)
        self.assertIn("Evaluator judge usage Availability unavailable", page.text)

    def test_transcript_and_judge_usage_are_rendered_as_inert_text(self):
        report = _evaluate_fixture(*pair("CALENDAR.success"), suite="e2e", judge=TranscriptJudge())
        page = ReportPage(render_html(report))
        self.assertIn(UNTRUSTED, page.text)
        self.assertIn("Full pass Score 2 · Ternary", page.text)
        self.assertIn("Test item finding.", page.text)
        self.assertIn("T1-final.wav", page.text)
        self.assertIn("Token counts input_tokens 50 output_tokens 12", page.text)
        self.assertIn("Provider metrics seconds 2.75", page.text)
        self.assertIn("test-model", page.text)
        self.assertFalse({"script", "img"} & {tag for tag, _ in page.tags})
        self.assertEqual(
            {attrs["href"] for tag, attrs in page.tags if tag == "a" and not attrs["href"].startswith("#")},
            {"report.json", "report.md"},
        )

    def test_component_only_cli_writes_html_alongside_existing_reports(self):
        case, run = pair("CALENDAR.success")
        expected = _evaluate_fixture(case, run, suite="execution_agent", judge=RecordingJudge(None))
        before = {path: path.read_bytes() for root in (case, run) for path in root.rglob("*") if path.is_file()}
        with TemporaryDirectory() as temporary:
            destination = Path(temporary) / "report"
            self.assertEqual(_fixture_main([
                "--case", str(case), "--run", str(run), "--suite", "execution_agent",
                "--report-dir", str(destination), "--export-judge-requests",
            ]), 0)
            self.assertEqual({path.name for path in destination.iterdir()}, {
                "report.html", "report.json", "report.md", "judge-requests.json", "manifest.json",
            })
            self.assertEqual(json.loads((destination / "report.json").read_bytes()), finalize_report(expected))
            page = ReportPage((destination / "report.html").read_text(encoding="utf-8"))
            self.assertIn("Assignment completion", page.text)
            self.assertNotIn("Task completion", page.text)
            self.assertNotIn("GPT Live", page.text)
            self.assertNotIn("Sub-agents", page.text)
            self.assertNotIn(("a", {"href": "#end-to-end"}), page.tags)
            self.assertEqual({path: path.read_bytes() for path in before}, before)

    def test_unattempted_case_has_coverage_and_no_grade(self):
        case, _ = pair("CALENDAR.success")
        page = ReportPage(render_html(_evaluate_fixture(case, None, suite="e2e")))
        self.assertIn("Requested cases 1 Attempted cases 0 Cases with available runs 0", page.text)
        self.assertIn("No task completion results are available.", page.text)
        self.assertIn("No quality grades are available.", page.text)
        self.assertIn("No efficiency measurements are available.", page.text)
        self.assertIn("run_not_available", page.text)
        self.assertNotIn("applicable cases · Completion", page.text)
        self.assertNotIn("Score 0", page.text)


if __name__ == "__main__":
    unittest.main()
