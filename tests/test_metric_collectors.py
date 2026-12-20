from datetime import datetime, timezone
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from voice_evaluator import browser_address_live as live
from voice_evaluator.collectors import ARTIFACT, Collector, Selection, SETTING, selections
from voice_evaluator.live_support import digest


ORIGIN = 1767225600000
THREAD = "test-thread"
TURN = "test-turn"


def row(offset, kind, **payload):
    stamp = datetime.fromtimestamp((ORIGIN + offset) / 1000, timezone.utc).isoformat()
    return {"timestamp": stamp, "type": kind, "payload": payload}


def event(offset, kind, **payload):
    return row(offset, "event_msg", type=kind, **payload)


def sample(offset, input_tokens, output_tokens, cached=0, reasoning=0):
    return event(offset, "token_count", info={"total_token_usage": {
        "input_tokens": input_tokens, "output_tokens": output_tokens, "total_tokens": input_tokens + output_tokens,
        "cached_input_tokens": cached, "reasoning_output_tokens": reasoning,
    }})


class MetricCollectorTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name).resolve()
        self.journal = self.folder / "2026/01/01/rollout-test.jsonl"
        self.journal.parent.mkdir(parents=True)
        self.workspace = str(self.folder / "workspace")
        self.context = {"journal_root": str(self.folder), "workspace": self.workspace,
                        "opened_ms": ORIGIN, "journal_path": None}
        self.binding = {"journal_path": str(self.journal), "thread_id": THREAD, "desktop_turn_id": TURN,
                        "submitted_ms": ORIGIN + 8, "completed_ms": ORIGIN + 40}
        self.meta = row(0, "session_meta", id=THREAD, cwd=self.workspace)
        self.start = event(5, "task_started", turn_id=TURN)
        self.complete = event(40, "task_complete", turn_id=TURN)
        self.counter = sample(25, 50, 10, 3, 2)

    def journal_rows(self, *rows):
        data = "".join(json.dumps(value) + "\n" for value in rows)
        self.journal.write_text(data)

    def collector(self, kind="desktop_session", family="token_usage", timeout=0.8, **parameters):
        worker = Collector(Selection(family, "required", kind, 1, parameters, timeout),
                           time.monotonic() + 4)
        self.addCleanup(worker.close)
        worker.begin(self.context)
        return worker

    def test_fresh_desktop_session_retains_deduplicated_scoped_delta(self):
        worker = self.collector()
        private_message = event(9, "item_completed", turn_id=TURN, item={"text": "EXCLUDE THIS PRIVATE BODY"})
        self.journal_rows(self.meta, self.start, private_message, self.counter, self.counter,
                          self.complete, sample(60, 250, 10))
        worker.finish(self.binding)
        worker.close()
        self.assertEqual(worker.record["coverage"], "partial")
        self.assertEqual(worker.record["events"], [])
        self.assertEqual(worker.record["observations"]["turn_delta"],
                         {"input": 50, "output": 10, "total": 60, "cached_input": 3, "reasoning_output": 2})
        self.assertNotIn("EXCLUDE", json.dumps(worker.record))
        self.assertIsNone(worker.process)

    def test_preallocated_empty_chat_uses_the_first_persisted_turn(self):
        meta = row(3, "session_meta", id=THREAD, cwd=self.workspace)
        meta["payload"]["timestamp"] = row(-500, "session_meta")["timestamp"]
        self.journal_rows(meta, self.start, self.counter, self.complete)
        worker = self.collector()
        worker.finish(self.binding)
        self.assertEqual(worker.record["coverage"], "partial")
        self.assertEqual(worker.record["observations"]["turn_delta"]["total"], 60)

    def test_partial_record_after_completed_turn_keeps_the_scoped_delta(self):
        self.journal_rows(self.meta, self.start, self.counter, self.complete)
        with self.journal.open("a") as journal:
            journal.write('{"type":"event_msg","payload":')
        worker = self.collector()
        worker.finish(self.binding)
        self.assertEqual(worker.record["coverage"], "partial")
        self.assertEqual(worker.record["observations"]["turn_delta"]["total"], 60)

    def test_partial_completion_record_does_not_end_the_bound_turn(self):
        self.journal_rows(self.meta, self.start, self.counter)
        with self.journal.open("a") as journal:
            journal.write(json.dumps(self.complete))
        worker = self.collector()
        worker.finish(self.binding)
        self.assertEqual(worker.record["coverage"], "unavailable")
        self.assertEqual(worker.record["observations"], {})

    def test_non_root_completion_does_not_end_the_bound_turn(self):
        child_completion = event(30, "task_complete", turn_id=TURN, root_turn_id="other")
        root_completion = event(40, "task_complete", turn_id=TURN, root_turn_id=TURN)
        self.journal_rows(self.meta, self.start, self.counter, child_completion, sample(35, 60, 15, 3, 2),
                          root_completion)
        worker = self.collector()
        worker.finish(self.binding)
        self.assertEqual(worker.record["coverage"], "partial")
        self.assertEqual(worker.record["observations"]["turn_delta"]["total"], 75)

    def test_existing_session_uses_baseline_and_detects_replaced_prefix(self):
        old = (row(-100, "session_meta", id=THREAD, cwd=self.workspace),
               event(-90, "task_started", turn_id="old"), sample(-80, 10, 2),
               event(-60, "task_complete", turn_id="old"))
        self.journal_rows(*old)
        self.context["journal_path"] = str(self.journal)
        worker = self.collector()
        self.journal_rows(*old, self.start, self.counter, self.complete)
        worker.finish(self.binding)
        self.assertEqual(worker.record["observations"]["turn_delta"]["total"], 48)
        worker.close()
        worker = self.collector()
        self.journal_rows(self.meta, self.start, self.counter, self.complete)
        worker.finish(self.binding)
        self.assertEqual(worker.record["coverage"], "unavailable")
        self.assertIn("prefix", worker.record["reason"])

    def test_prior_aborted_turn_preserves_its_baseline(self):
        self.journal_rows(row(-100, "session_meta", id=THREAD, cwd=self.workspace),
                          event(-80, "task_started", turn_id="old"), sample(-70, 3, 2),
                          event(-60, "turn_aborted", turn_id="old"), self.start, self.counter, self.complete)
        worker = self.collector()
        worker.finish(self.binding)
        self.assertEqual(worker.record["observations"]["turn_delta"]["total"], 55)

    def test_scope_mismatch_concurrent_turn_reset_and_missing_end_are_unavailable(self):
        cases = (
            ([self.meta, self.start, self.counter, self.complete], {"thread_id": "another"}),
            ([self.meta, self.start, event(7, "task_started", turn_id="another"), self.counter, self.complete], {}),
            ([self.meta, self.start, self.counter, sample(30, 20, 6), self.complete], {}),
            ([self.meta, self.start, self.counter], {}),
            ([self.meta, self.start, self.counter, self.complete], {"completed_ms": None}),
        )
        for rows, override in cases:
            with self.subTest(override=override, rows=len(rows)):
                worker = self.collector()
                self.journal_rows(*rows)
                worker.finish({**self.binding, **override})
                self.assertEqual(worker.record["coverage"], "unavailable")
                self.assertFalse(worker.record["observations"])
                worker.close()

    def test_duplicate_configuration_and_disabled_collection(self):
        value = '{"codex":{"tokens":{"mode":"disabled"},"tokens":{"mode":"disabled"}}}'
        with patch.dict(os.environ, {SETTING: value}), self.assertRaisesRegex(ValueError, "Duplicate"):
            selections("codex")
        with patch.dict(os.environ, {SETTING: '{"codex":{"tokens":{"mode":"disabled"}}}'}):
            selection, = selections("codex")
        worker = Collector(selection, time.monotonic() + 2)
        with patch("voice_evaluator.collectors.subprocess.Popen") as launch:
            worker.begin(self.context)
            worker.finish(self.binding)
            worker.close()
        launch.assert_not_called()

    def install_plugin(self):
        (self.folder / "fixture_collector.py").write_text(
            "import os\nimport time\n"
            "class Plugin:\n"
            "    interface_version = 1\n"
            "    def begin(self, context, parameters):\n"
            "        return parameters\n"
            "    def observe(self, handle, checkpoint):\n"
            "        return {'sample': checkpoint}\n"
            "    def finish(self, handle, binding):\n"
            "        if handle.get('crash'): os._exit(23)\n"
            "        if handle.get('hang'): time.sleep(5)\n"
            "        if handle.get('invalid'): return {'coverage': 'broken'}\n"
            "        return {'coverage': 'complete', 'observations': {'example': 3}}\n"
            "    def close(self, handle):\n"
            "        pass\n")
        dist = self.folder / "fixture_collector-1.0.dist-info"
        dist.mkdir()
        (dist / "METADATA").write_text("Name: fixture-collector\nVersion: 1.0\n")
        (dist / "entry_points.txt").write_text(
            "[voice_agent_evaluator.metric_collectors]\nsample = fixture_collector:Plugin\n")

    def test_installed_entry_point_returns_namespaced_raw_observations(self):
        self.install_plugin()
        with patch.dict(os.environ, {"PYTHONPATH": str(self.folder)}):
            worker = self.collector("sample", "test_metric")
            self.assertEqual(worker.observe({"stage": "ready"}), {"sample": {"stage": "ready"}})
            worker.finish(self.binding)
        self.assertEqual(worker.record["package_version"], "1.0")
        self.assertEqual(worker.record["observations"], {"example": 3})
        worker.close()

    def test_hung_invalid_and_crashed_worker_cannot_block_outcome(self):
        self.install_plugin()
        with patch.dict(os.environ, {"PYTHONPATH": str(self.folder)}):
            for failure in ("hang", "invalid", "crash"):
                with self.subTest(failure=failure):
                    worker = self.collector("sample", "test_metric", **{failure: True})
                    original = worker.process
                    started = time.monotonic()
                    worker.finish(self.binding)
                    self.assertLess(time.monotonic() - started, 1.3)
                    self.assertIsNotNone(original.poll())
                    self.assertEqual(worker.record["coverage"], "unavailable")
                    self.assertEqual(worker.record["diagnostics"][0]["phase"], "finish")

    def test_runner_captures_browser_before_sealing_collector_output(self):
        self.journal_rows(self.meta, self.start, self.counter, self.complete)
        journal = SimpleNamespace(root=self.folder, path=None, workspace=self.workspace, opened_ms=ORIGIN,
                                  session=None, messages={TURN: {"observed_event_ms": ORIGIN + 8}})
        session = SimpleNamespace(journal=journal)

        def dictate(attempt, source, target):
            attempt.version = "fixture"
            attempt.measured = True
            return "fixture"

        def observe(attempt, text, target):
            journal.path = self.journal
            journal.session = {"id": THREAD}
            attempt.inputs["submission"] = {"desktop_turn_id": TURN}
            return ORIGIN + 8, {"observed_event_ms": ORIGIN + 40}

        initial = Collector.finish
        order = []

        def finish(worker, binding):
            order.append("telemetry")
            return initial(worker, binding)

        with (
            patch.object(live, "ROOT", self.folder),
            patch.object(live, "prepare", return_value=(1, None, {"window_id": 1}, session)),
            patch.object(live, "dictate", side_effect=dictate),
            patch.object(live, "observe_turn", side_effect=observe),
            patch.object(live, "capture", side_effect=lambda *args: order.append("browser")),
            patch.object(live, "NativeActions", return_value=Mock(ready=True, finish=lambda: {})),
            patch.object(Collector, "finish", finish),
        ):
            result = live.run_case(time.monotonic(), live.CASE, "test-batch", Mock())
        self.assertEqual(result.status, "completed")
        self.assertEqual(order, ["browser", "telemetry"])
        artifact = result.run_dir / ARTIFACT
        data = json.loads(artifact.read_text())
        manifest = json.loads((result.run_dir / "manifest.json").read_text())
        self.assertEqual(data["run_id"], result.run_id)
        self.assertEqual(data["collectors"]["token_usage"]["observations"]["turn_delta"]["total"], 60)
        self.assertEqual(manifest["content_hashes"][ARTIFACT], digest(artifact))
        self.assertEqual(manifest["channels"]["usage"]["status"], "partial")
