"""Boundary tests use synthetic inputs and never interact with a live desktop."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

from voice_evaluator import browser_address_live as live, codex_desktop as target
from voice_evaluator.browser_address_observations import timestamp


class EvaluatorIndependence(unittest.TestCase):
    def test_target_tool_results_cannot_become_browser_evidence(self):
        reader = target.DesktopTurn(Path("unused"), Path("workspace"), 0)
        reader.session = {"id": "chat"}
        for tool in ("type_text", "paste", "press_key", "select_suggestion"):
            item = {"id": "call", "type": "McpToolCall", "server": "computer_use", "tool": tool,
                    "arguments": {"window_id": 12, "text": "quiet morning light", "key": "Enter"},
                    "result": {"control": "address_bar", "accepted": True}}
            reader.observe({"type": "event_msg", "timestamp": "2026-12-08T00:00:00Z",
                            "payload": {"type": "item_completed", "turn_id": "turn", "thread_id": "chat",
                                        "item": item}})
        self.assertFalse(getattr(reader, "tools", {}))
        self.assertFalse(reader.messages or reader.completed)
        reader.observe({"type": "event_msg", "timestamp": "2026-12-08T00:00:00Z",
                        "payload": {"type": "task_complete", "turn_id": "turn", "thread_id": "other"}})
        self.assertFalse(reader.completed)

    def test_missing_native_permission_stops_before_microphone_switch(self):
        attempt = Mock()
        session = target.DesktopSession(12, "workspace", None)
        with patch.object(target, "native_click_available", return_value=False), \
                self.assertRaisesRegex(live.Blocked, "Accessibility"):
            target.dictate(attempt, Path("source.wav"), session)
        attempt.call.assert_not_called()

    def test_adapter_returns_only_bound_times_and_completion_identity(self):
        with TemporaryDirectory() as root, patch.object(live, "ROOT", Path(root)), \
                patch.object(target, "now_ms", return_value=live.now_ms()), \
                patch.object(target, "click_dictate") as click, \
                patch.object(target, "codex_selection", return_value=({}, ("send",))):
            attempt = live.Attempt(time.monotonic(), live.CASE, "test", Mock())
            attempt.call = Mock(return_value={"nodes": [{"ref": "send", "bounds": {}}]})
            journal = Mock()
            start = target.now_ms() + 1
            journal.session = {"id": "chat"}
            journal.turns = {"turn": "model"}
            journal.messages = {"turn": {"id": "msg", "text": "spoken", "observed_event_ms": start}}
            journal.completed = {"turn": {"id": "done", "observed_event_ms": start + 20, "claim": "success"}}
            session = target.DesktopSession(42, "workspace", journal)
            observed = target.observe_turn(attempt, "spoken", session)
            self.assertEqual(observed, (start, {"id": "done", "observed_event_ms": start + 20}))
            self.assertTrue(attempt.inputs["submission"]["unchanged"])
            self.assertNotIn("claim", attempt.agent_configuration)
            click.assert_called_once_with(42, {}, b"Send")

    def test_capture_needs_no_journal_and_rejects_wrong_surface(self):
        at = "2026-12-08T00:00:00Z"
        end = timestamp(at)
        baseline = {"window_id": 12, "tab_id": "tab", "cdp": {"target_id": "tab",
                                                              "observation_started_ms": end - 500}}
        for window, tab in ((12, "tab"), (13, "tab"), (12, "other")):
            with self.subTest(window=window, tab=tab), TemporaryDirectory() as root, \
                    patch.object(live, "ROOT", Path(root)), \
                    patch.object(target.DesktopTurn, "refresh", side_effect=AssertionError("journal read")):
                attempt = live.Attempt(time.monotonic(), live.CASE, "test", Mock())
                attempt.inputs.update(delivery={"matches_source": True}, recognition={"matches_reference": True},
                                      submission={"unchanged": True})
                attempt.call = Mock(return_value={"window_id": window, "accessibility_at": {"utc": at},
                                                  "address_bar": {"value": "observed", "focused": False}})
                attempt.wait = Mock(return_value={"complete": True, "observation_ended_ms": end + 100,
                                                  "final": {"target_id": tab, "page_count": 1, "url": "about:blank"}})
                live.capture(attempt, 42, None, baseline, end - 100, {"id": "end", "observed_event_ms": end})
                for key in ("route", "enter", "suggestion"):
                    self.assertIsNone(attempt.browser[key])
                trace = json.loads(attempt.file("browser/T1-actions.jsonl").read_text())
                self.assertEqual(trace["coverage"], "unavailable")
                if window == 12 and tab == "tab":
                    self.assertEqual(attempt.browser["editable_value"], {"value": "observed"})
                    self.assertEqual(attempt.browser["focus"], {"focused": False})
                    self.assertEqual(attempt.browser["submission"], {"submitted": False})
                else:
                    self.assertIsNone(attempt.browser["editable_value"])
                    self.assertIsNone(attempt.browser["focus"])

    def test_cli_can_report_with_no_agent_environment_or_executables(self):
        # A fresh interpreter with no PATH, credentials or session files. The
        # unregistered case must produce an honest unavailable result offline.
        with TemporaryDirectory() as home:
            code = """
import sys
from pathlib import Path
from voice_evaluator import live_cli
root = Path.home()
live_cli.RUNS_ROOT = root / 'runs'
live_cli.REPORTS_ROOT = root / 'reports'
live_cli.RUNNERS.clear()
assert live_cli.main(['eval', 'BROWSER-ADDRESS-01.json']) == 1
assert 'voice_evaluator.codex_realtime' not in sys.modules
assert 'voice_evaluator.codex_desktop' not in sys.modules
assert list(live_cli.REPORTS_ROOT.glob('*/report.html'))
"""
            result = subprocess.run([sys.executable, "-B", "-c", code], cwd=live.ROOT,
                                    env={"HOME": home, "PATH": ""}, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("eval_summary", result.stdout)
