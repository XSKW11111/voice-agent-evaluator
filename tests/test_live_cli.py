from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from voice_evaluator import live_cli
from voice_evaluator.browser_address_live import CollectionResult


ADDRESS = ("voice-agent-evaluator-benchmark-browser-en-001", "BROWSER-ADDRESS-01", 1)
ADDRESS_TEST = "BROWSER-ADDRESS-01.json"
CALENDAR = ("voice-agent-evaluator-benchmark-en-001", "CALENDAR-05", 2)


class LiveCliTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        roots = patch.multiple(live_cli, RUNS_ROOT=self.root / "runs", REPORTS_ROOT=self.root / "reports")
        roots.start()
        self.addCleanup(roots.stop)

    def invoke(self, *args):
        output, diagnostics = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(diagnostics):
            try:
                code = live_cli.main(list(args))
            except SystemExit as stop:
                code = stop.code
        events = [json.loads(line) for line in output.getvalue().splitlines()]
        for row in events:
            self.assertEqual(row["schema_revision"], 1)
            self.assertIsInstance(row["event"], str)
        return code, events, diagnostics.getvalue()

    def load_batch(self, events):
        summary = events[-1]
        self.assertEqual(summary["event"], "eval_summary")
        index = Path(summary["batch_path"])
        batch = json.loads(index.read_text())
        self.assertEqual(index, live_cli.RUNS_ROOT / batch["batch_id"] / "batch.json")
        self.assertEqual(batch["batch_id"], summary["batch_id"])
        return batch

    def sealed_result(self, case_dir, batch_id, status="completed", reason=None):
        run_id = "fake-sealed-run"
        path = self.root / run_id
        path.mkdir()
        case = json.loads((case_dir / "case.json").read_text())
        manifest = {
            **{key: case[key] for key in (*live_cli.IDENTITY_FIELDS, "schema_revision", "collection_purpose")},
            "batch_id": batch_id, "run_id": run_id, "sealed": True, "pending_operations": [],
            "execution_origin": "live", "target_system": "codex", "evaluated_version": "test-only",
            "tool_contract_revision": 1, "clock_id": "test-clock", "clock_mappings": {},
            "channels": {}, "audio": [], "content_hashes": {},
        }
        (path / "manifest.json").write_text(json.dumps(manifest))
        return CollectionResult(status=status, reason=reason, run_id=run_id, run_dir=path)

    def test_named_case_saves_planned_selection_then_collection_and_report(self):
        def collect(case_dir, batch_id, emit):
            self.assertEqual(case_dir, live_cli.DATASET_ROOT / ADDRESS[0] / "cases" / ADDRESS[1])
            batch = json.loads((live_cli.RUNS_ROOT / batch_id / "batch.json").read_text())
            self.assertEqual(batch["cases"], [{
                "dataset_revision": ADDRESS[0], "case_id": ADDRESS[1], "case_revision": ADDRESS[2],
                "status": "planned", "reason": None,
            }])
            result = self.sealed_result(case_dir, batch_id)
            emit("attempt_sealed", run_id=result.run_id)
            return result

        with patch.dict(live_cli.RUNNERS, {ADDRESS: collect}):
            code, events, _ = self.invoke("eval", ADDRESS_TEST)
        self.assertEqual(code, 0)
        batch = self.load_batch(events)
        self.assertEqual(batch["grading_status"], "completed")
        case = batch["cases"][0]
        self.assertEqual(case["status"], "completed")
        self.assertEqual(case["verdict"], "could_not_be_verified")
        self.assertEqual(case["run_id"], "fake-sealed-run")
        attempt = next(row for row in events if row["event"] == "attempt_sealed")
        for key in (*live_cli.IDENTITY_FIELDS, "run_id"):
            self.assertEqual(attempt[key], case[key])
        self.assertEqual(attempt["batch_id"], batch["batch_id"])
        report = json.loads(Path(batch["report_paths"]["json"]).read_text())
        self.assertEqual(report["live_batch"]["cases"], batch["cases"])
        self.assertEqual(report["live_batch"]["evaluation_id"], batch["evaluation_id"])
        self.assertEqual(report["identity"]["records"][0]["batch_id"], batch["batch_id"])
        self.assertTrue(Path(batch["report_paths"]["html"]).is_file())

    def test_separate_timestamped_markdown_per_dispatch(self):
        def blocked(case_dir, batch_id, emit):
            emit("observed", value="one\n")
            return CollectionResult("blocked", reason="no microphone")
        paths = []
        with patch.dict(live_cli.RUNNERS, {ADDRESS: blocked}):
            for _ in range(2):
                code, events, _ = self.invoke("eval", ADDRESS_TEST)
                self.assertEqual(code, 1)
                path = Path(next(e["path"] for e in events if e["event"] == "run_log"))
                self.assertRegex(path.name, r"^\d{8}T\d{6}\.\d{6}Z-BROWSER-ADDRESS-01-batch-")
                self.assertIn(events[-1]["batch_id"], path.name)
                log = path.read_text()
                self.assertIn("no microphone", log)
                self.assertIn("one\\n", log)
                self.assertIn("report.html", log)
                paths.append(path)
        self.assertNotEqual(*paths)
        self.assertTrue(all(path.exists() for path in paths))

    def test_all_keeps_pending_cases_and_continues_after_runner_failure(self):
        def fail(*args):
            raise OSError("test collector failed")

        def blocked(case_dir, batch_id, emit):
            batch = json.loads((live_cli.RUNS_ROOT / batch_id / "batch.json").read_text())
            statuses = {row["case_id"]: row["status"] for row in batch["cases"]}
            self.assertEqual(statuses[ADDRESS[1]], "failed")
            self.assertEqual(statuses[CALENDAR[1]], "planned")
            return CollectionResult(status="blocked", reason="test provider binding is missing")

        with patch.dict(live_cli.RUNNERS, {ADDRESS: fail, CALENDAR: blocked}):
            code, events, diagnostics = self.invoke("eval", "--all")
        self.assertEqual(code, 1)
        self.assertIn("test collector failed", diagnostics)
        batch = self.load_batch(events)
        rows = {row["case_id"]: row for row in batch["cases"]}
        self.assertEqual(len(batch["cases"]), 31)
        self.assertEqual(len(rows), 31)
        self.assertEqual(rows[ADDRESS[1]]["status"], "failed")
        self.assertEqual(rows[CALENDAR[1]]["reason"], "test provider binding is missing")
        self.assertEqual(rows[CALENDAR[1]]["status"], "blocked")
        self.assertEqual(rows["FILE-04"]["dataset_revision"], "voice-agent-evaluator-benchmark-en-001")
        self.assertEqual(rows["FILE-04"]["status"], "runner_pending")
        self.assertEqual(rows["SCREEN-01"]["status"], "assets_pending")
        self.assertTrue(all("run_id" not in row and "verdict" not in row for row in rows.values()))
        report = json.loads(Path(batch["report_paths"]["json"]).read_text())
        self.assertEqual(len(report["live_batch"]["cases"]), 31)
        self.assertEqual(len(report["identity"]["records"]), 6)
        self.assertFalse(any(record["attempted"] for record in report["identity"]["records"]))
        self.assertIn("test provider binding is missing", Path(batch["report_paths"]["html"]).read_text())

    def test_all_asset_pending_still_writes_report_without_case_pairs(self):
        dataset_root = self.root / "catalog"
        dataset = dataset_root / ADDRESS[0]
        dataset.mkdir(parents=True)
        catalog = json.loads((live_cli.DATASET_ROOT / ADDRESS[0] / "case-specifications.json").read_text())
        row = catalog["cases"][ADDRESS[1]]
        row["fixture_status"] = "catalog_only"
        row["input"]["case_record_ref"] = None
        (dataset / "case-specifications.json").write_text(json.dumps(catalog))
        with patch.object(live_cli, "DATASET_ROOT", dataset_root):
            code, events, _ = self.invoke("eval", "--all")
        self.assertEqual(code, 1)
        batch = self.load_batch(events)
        self.assertEqual(batch["cases"][0]["status"], "assets_pending")
        self.assertEqual(batch["grading_status"], "completed")
        report = json.loads(Path(batch["report_paths"]["json"]).read_text())
        self.assertEqual(report["identity"]["records"], [])
        self.assertEqual(report["live_batch"]["cases"], batch["cases"])

    def test_timeout_can_grade_a_sealed_attempt(self):
        def collect(case_dir, batch_id, emit):
            return self.sealed_result(case_dir, batch_id, "timed_out", "test deadline elapsed")

        with patch.dict(live_cli.RUNNERS, {ADDRESS: collect}):
            code, events, _ = self.invoke("eval", ADDRESS_TEST)
        self.assertEqual(code, 1)
        row = self.load_batch(events)["cases"][0]
        self.assertEqual(row["status"], "timed_out")
        self.assertEqual(row["reason"], "test deadline elapsed")
        self.assertEqual(row["verdict"], "could_not_be_verified")
        self.assertTrue(Path(row["run_dir"]).is_dir())

    def test_wrong_batch_is_never_graded(self):
        def collect(case_dir, batch_id, emit):
            return self.sealed_result(case_dir, "wrong-batch")

        with patch.dict(live_cli.RUNNERS, {ADDRESS: collect}):
            code, events, _ = self.invoke("eval", ADDRESS_TEST)
        self.assertEqual(code, 1)
        row = self.load_batch(events)["cases"][0]
        self.assertEqual(row["status"], "failed")
        self.assertIn("does not match the dispatched batch", row["reason"])
        self.assertNotIn("run_id", row)
        self.assertNotIn("verdict", row)

    def test_report_failure_keeps_the_sealed_attempt_and_its_path(self):
        def collect(case_dir, batch_id, emit):
            return self.sealed_result(case_dir, batch_id)

        with patch.dict(live_cli.RUNNERS, {ADDRESS: collect}), patch.object(
            live_cli, "write_reports", side_effect=OSError("test report write failed"),
        ):
            code, events, diagnostics = self.invoke("eval", ADDRESS_TEST)
        self.assertEqual(code, 1)
        batch = self.load_batch(events)
        self.assertEqual(batch["grading_status"], "failed")
        self.assertEqual(batch["grading_error"], "test report write failed")
        self.assertIn(batch["grading_error"], diagnostics)
        self.assertEqual(batch["cases"][0]["status"], "completed")
        result = next(row for row in events if row["event"] == "case_result")
        self.assertEqual(batch["cases"][0]["run_dir"], result["run_dir"])
        self.assertTrue(Path(result["run_dir"]).is_dir())

    def test_named_files_distinguish_the_spoken_and_text_case(self):
        for name, dataset in (
            ("FILE-04.json", "voice-agent-evaluator-benchmark-en-001"),
            ("FILE-04.text.json", "voice-agent-evaluator-benchmark-text-en-001"),
        ):
            with self.subTest(name=name):
                code, events, _ = self.invoke("eval", name)
                self.assertEqual(code, 1)
                row = self.load_batch(events)["cases"][0]
                self.assertEqual(row["dataset_revision"], dataset)
                self.assertEqual(row["case_id"], "FILE-04")
                self.assertEqual(row["status"], "runner_pending")

    def test_invalid_selections_stop_before_dispatch_and_index_creation(self):
        for options in (
            (), ("",), ("  ",), ("UNKNOWN.json",), ("nested/" + ADDRESS_TEST,), (ADDRESS_TEST, "--all"),
            (ADDRESS_TEST, "FILE-04.json"), ("--all", "--all"), ("--case", ADDRESS[1]), ("--list",),
            (ADDRESS_TEST, "--judge", "invalid"), (ADDRESS_TEST, "--judge", "openai", "--judge", "openrouter"),
        ):
            with self.subTest(options=options):
                code, events, _ = self.invoke("eval", *options)
                self.assertEqual(code, 2)
                self.assertEqual(events, [])
        self.assertFalse(live_cli.RUNS_ROOT.exists())

    def test_duplicate_filenames_stop_even_if_one_entry_is_invalid(self):
        entries = self.root / "entries"
        duplicate = entries / "nested" / ADDRESS_TEST
        duplicate.parent.mkdir(parents=True)
        duplicate.write_text("invalid JSON")
        (entries / ADDRESS_TEST).write_bytes((live_cli.TEST_CASES_ROOT / ADDRESS_TEST).read_bytes())
        with patch.object(live_cli, "TEST_CASES_ROOT", entries):
            code, events, diagnostics = self.invoke("eval", ADDRESS_TEST)
        self.assertEqual(code, 2)
        self.assertEqual(events, [])
        self.assertIn(f"nested/{ADDRESS_TEST}", diagnostics)
        self.assertFalse(live_cli.RUNS_ROOT.exists())

    def test_invalid_entries_cannot_select_uncatalogued_cases(self):
        entries = self.root / "entries"
        entries.mkdir()
        entry = entries / ADDRESS_TEST
        with patch.object(live_cli, "TEST_CASES_ROOT", entries):
            for value in (
                "{malformed", "{}", json.dumps({"case_file": "../outside/cases/CASE/case.json"}),
                json.dumps({"case_file": "voice-agent-evaluator-en-001/cases/FILE.success/case.json"}),
            ):
                with self.subTest(value=value):
                    entry.write_text(value)
                    code, events, _ = self.invoke("eval", ADDRESS_TEST)
                    self.assertEqual(code, 2)
                    self.assertEqual(events, [])
        self.assertFalse(live_cli.RUNS_ROOT.exists())

    def test_explicit_upgrade_is_setup_only(self):
        with patch("voice_evaluator.browser_address_live.setup", return_value=CollectionResult("completed")) as setup:
            code, _, _ = self.invoke("setup", "codex-desktop", "--upgrade-helper")
            self.assertEqual(code, 0)
            self.assertEqual(setup.call_args.kwargs, {"upgrade": True})
            code, _, _ = self.invoke("eval", ADDRESS_TEST, "--upgrade-helper")
            self.assertEqual(code, 2)
            setup.assert_called_once()

    def test_setup_calls_only_the_desktop_setup(self):
        def setup(emit):
            emit("host_preflight", accessibility=False)
            return CollectionResult(status="blocked", reason="test permissions missing")

        with patch("voice_evaluator.browser_address_live.setup", side_effect=setup) as runtime:
            code, events, _ = self.invoke("setup", "codex-desktop")
        runtime.assert_called_once()
        self.assertEqual(code, 1)
        self.assertEqual([event["event"] for event in events], ["host_preflight", "setup_result"])
        self.assertEqual(events[-1]["runtime"], "codex-desktop")
        self.assertEqual(events[-1]["reason"], "test permissions missing")
        self.assertFalse(live_cli.RUNS_ROOT.exists())

    def test_hosted_judge_is_instantiated_only_on_explicit_request(self):
        with patch("voice_evaluator.openai_adapter._https_post") as transport:
            default_code, default_events, _ = self.invoke("eval", "FILE-04.text.json")
            hosted_code, hosted_events, _ = self.invoke("eval", "FILE-04.text.json", "--judge", "openrouter")
        transport.assert_not_called()
        self.assertEqual((default_code, hosted_code), (1, 1))
        for events, expected in ((default_events, None), (hosted_events, "openrouter-speech-and-text")):
            paths = self.load_batch(events)["report_paths"]
            report = json.loads(Path(paths["json"]).read_text())
            self.assertEqual(report["identity"]["judge_configuration"]["adapter_id"], expected)
