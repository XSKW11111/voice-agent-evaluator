import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from voice_evaluator.compare import compare_reports
from voice_evaluator.report_contract import finalize_report, validate_batch, validate_report


FIXTURES = Path(__file__).parent / "fixtures"


def source_report(outcomes):
    records, cases, completion = [], [], []
    for index, outcome in enumerate(outcomes):
        case = {"case_id": f"case-{index}", "dataset_revision": "synthetic-report", "case_revision": 1}
        identity = {
            **case, "target_system": "codex", "input_modality": "voice", "evaluated_version": "mock-codex",
            "execution_origin": "live",
        }
        if outcome is None:
            records.append({**identity, "attempted": False, "run_available": False})
            cases.append({**case, "status": "blocked", "reason": "synthetic missing runner"})
            continue
        run_id = f"run-{index}"
        records.append({
            **identity, "run_id": run_id, "batch_id": "synthetic-batch", "attempted": True,
            "run_available": True, "sealed": True, "schema_revision": 2, "case_schema_revision": 2,
            "collection_purpose": "voice_agent_evaluator_benchmark",
        })
        cases.append({
            **case, "status": "completed", "reason": None,
            "run_id": run_id, "run_dir": f"runs/{run_id}", "verdict": outcome,
        })
        completion.append({
            **case, "run_id": run_id,
            "case_grade": {"category": outcome, "reason": "synthetic outcome", "evidence": []},
            "required_changes": [],
        })
    return {
        "identity": {
            "report_schema_revision": 1, "records": records, "suite": "e2e",
            "evaluation_scope": "codex_live_benchmark", "grader_revision": "mock", "rubric_revision": "mock",
        },
        "live_batch": {"batch_id": "synthetic-batch", "evaluation_id": "synthetic-evaluation", "cases": cases},
        "collection_coverage": [], "evaluation_issues": [], "judge_usage": {"availability": "unavailable"},
        "end_to_end": {"task_completion": completion},
    }


class ReportContractTests(unittest.TestCase):
    def test_coverage_formulas(self):
        data = source_report(["succeeded"] * 60 + ["partially_succeeded"] * 5 + ["failed"] * 5 +
                             ["could_not_be_verified"] * 10 + [None] * 20)
        result = finalize_report(data)
        group, = result["summary"]["groups"]
        for name, n, d in (
            ("task_success_rate", 60, 70), ("confirmed_success_rate", 60, 80),
            ("execution_coverage", 80, 100), ("verification_coverage", 70, 80),
        ):
            metric = group["metrics"][name]
            self.assertEqual((metric["numerator"], metric["denominator"], metric["value"]), (n, d, n / d))
            self.assertEqual(len(result["populations"][metric["population_ref"]]["members"]), d)
        self.assertEqual(data["identity"]["report_schema_revision"], 1)
        self.assertIs(validate_report(result), result)
        group["metrics"]["task_success_rate"]["value"] = 1.0
        with self.assertRaisesRegex(ValueError, "disagree"):
            validate_report(result)

    def test_reported_collection_failure_does_not_imply_execution(self):
        data = source_report(["succeeded", None])
        data["live_batch"]["cases"][1].update(status="failed")
        group, = finalize_report(data)["summary"]["groups"]
        self.assertEqual(group["outcome_counts"]["execution_unknown"], 1)
        self.assertIsNone(group["metrics"]["execution_coverage"]["value"])

    def test_delivery_failure_keeps_raw_grade_and_removes_agent_verdict(self):
        data = source_report(["failed"])
        data["end_to_end"]["task_completion"][0]["required_changes"].append({
            "requirement_id": "audio_delivered", "value": False, "essential_to_case": True, "evidence": [],
        })
        result = finalize_report(data)
        row, = result["summary"]["case_results"]
        self.assertEqual(row["validity"], "invalid")
        self.assertIsNone(row["verdict"])
        self.assertEqual(result["end_to_end"]["task_completion"][0]["case_grade"]["category"], "failed")

    def test_collector_delta_is_a_partial_subtotal_and_preserves_verdict(self):
        data = source_report(["succeeded", "failed"])
        data["end_to_end"]["efficiency"] = {"e2e.token_usage": [{
            "case_id": "case-0", "run_id": "run-0", "availability": "known", "unit": "provider_tokens",
            "value": {"total": 40},
        }]}
        data["collector_results"] = [{
            "case_id": "case-1", "case_revision": 1, "dataset_revision": "synthetic-report", "run_id": "run-1",
            "collectors": {"token_usage": {"mode": "required", "observations": {"turn_delta": {"total": 11}}}},
        }]
        result = finalize_report(data)
        metric = result["summary"]["groups"][0]["metrics"]["observed_tokens"]
        self.assertEqual((metric["value"], metric["availability"], metric["details"]["known_subtotal"]),
                         (None, "incomplete", 51))
        self.assertEqual((metric["numerator"], metric["denominator"]), (1, 2))
        self.assertEqual(result["summary"]["case_results"][1]["verdict"], "failed")

    def test_reject_duplicate_selection_or_conflicting_run(self):
        data = source_report(["succeeded"])
        batch = data["live_batch"]
        batch["cases"].append(batch["cases"][0].copy())
        with self.assertRaisesRegex(ValueError, "duplicate case"):
            validate_batch(batch)
        batch["cases"].pop()
        batch["cases"][0]["run_id"] = "different"
        with self.assertRaisesRegex(ValueError, "run binding"):
            finalize_report(data)

    def test_saved_revisions_compare_without_rewriting(self):
        legacy = FIXTURES / "report-v1.json"
        current = FIXTURES / "report-v2.json"
        originals = legacy.read_bytes(), current.read_bytes()
        self.assertEqual(finalize_report(json.loads(originals[0])), json.loads(originals[1]))
        compare_reports(legacy, current)
        self.assertEqual((legacy.read_bytes(), current.read_bytes()), originals)
        with TemporaryDirectory() as directory:
            unsupported = Path(directory) / "unsupported.json"
            invalid = json.loads(originals[0])
            invalid["identity"]["report_schema_revision"] = 99
            unsupported.write_text(json.dumps(invalid))
            with self.assertRaisesRegex(ValueError, "report_schema_revision"):
                compare_reports(legacy, unsupported)


if __name__ == "__main__":
    unittest.main()
