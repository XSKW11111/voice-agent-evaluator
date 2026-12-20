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

    def test_unverified_delivery_excludes_decisive_raw_grade(self):
        data = source_report(["succeeded"])
        task, = data["end_to_end"]["task_completion"]
        task["required_changes"].append({"requirement_id": "audio_delivered", "value": None})
        result = finalize_report(data)
        case, = result["summary"]["case_results"]
        self.assertEqual((case["validity"], case["verdict"]), ("unknown", None))
        group, = result["summary"]["groups"]
        self.assertEqual(group["metrics"]["task_success_rate"]["denominator"], 0)
        self.assertEqual(group["metrics"]["execution_coverage"]["value"], 1.0)
        self.assertEqual(result["end_to_end"]["task_completion"][0]["case_grade"]["category"], "succeeded")

    def test_direct_report_keeps_attempts_in_separate_batch_scopes(self):
        data = source_report(["succeeded", "failed"])
        data.pop("live_batch")
        second = data["identity"]["records"][1]
        second.update(case_id="case-0", batch_id="another-batch")
        data["end_to_end"]["task_completion"][1]["case_id"] = "case-0"
        result = finalize_report(data)
        self.assertEqual({g["batch_id"]: g["metrics"]["task_success_rate"]["value"]
                          for g in result["summary"]["groups"]}, {"synthetic-batch": 1.0, "another-batch": 0.0})
        self.assertEqual(len({c["case_key"] for c in result["summary"]["case_results"]}), 2)
        second["batch_id"] = "synthetic-batch"
        with self.assertRaisesRegex(ValueError, "multiple report records"):
            finalize_report(data)

    def test_timeline_rejects_foreign_run_and_invalid_timestamp(self):
        data = source_report(["succeeded"])
        task, = data["end_to_end"]["task_completion"]
        event = {"event_id": "event-1", "turn_id": "turn-1", "invocation_id": "inv-1", "component": "user",
                 "type": "speech_start", "at_ms": -3.5, "clock_id": "clock-1", "call_id": None}
        timeline = {key: task[key] for key in ("case_id", "dataset_revision", "run_id")}
        data["timeline"] = [dict(timeline, events=[event])]
        validate_report(finalize_report(data))
        event["at_ms"] = "tomorrow"
        with self.assertRaisesRegex(ValueError, "invalid timeline timestamp"):
            finalize_report(data)
        data["timeline"][0]["run_id"] = "foreign"
        with self.assertRaisesRegex(ValueError, "unbound"):
            finalize_report(data)

    def test_packaged_media_must_reference_bound_source_evidence(self):
        data = source_report(["succeeded"])
        task, = data["end_to_end"]["task_completion"]
        digest = "c" * 64
        source = "evidence/snapshots/after-T1/screen.png"
        task["evidence_content"] = {"media_refs": [{"source": "run", "path": source, "sha256": digest}]}
        binding = {key: task[key] for key in ("case_id", "dataset_revision", "run_id")}
        media = dict(binding, path=f"evidence/screenshots/{digest}.png", media_type="image/png",
                     source="run", source_path=source, sha256=digest)
        data["media"] = [media]
        validate_report(finalize_report(data))
        media["path"] = f"../{digest}.png"
        with self.assertRaisesRegex(ValueError, "package-relative"):
            finalize_report(data)
        media["source_path"] = "evidence/snapshots/elsewhere.png"
        with self.assertRaisesRegex(ValueError, "bound source evidence"):
            finalize_report(data)
        media["run_id"] = "foreign"
        with self.assertRaisesRegex(ValueError, "unbound packaged media"):
            finalize_report(data)

    def test_disabled_token_collector_omits_usage_and_preserves_task(self):
        data = source_report(["succeeded"])
        data["collector_results"] = [{
            "case_id": "case-0", "case_revision": 1, "dataset_revision": "synthetic-report", "run_id": "run-0",
            "collectors": {"token_usage": {"mode": "disabled"}},
        }]
        group, = finalize_report(data)["summary"]["groups"]
        self.assertNotIn("observed_tokens", group["metrics"])
        self.assertEqual(group["metrics"]["task_success_rate"]["value"], 1.0)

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
        from voice_evaluator.html_report import render_html
        from voice_evaluator.report import markdown

        for raw in originals:
            report = json.loads(raw)
            self.assertIn("case-0", render_html(report))
            self.assertIn("case-0", markdown(report))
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
