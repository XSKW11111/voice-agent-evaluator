from array import array
from contextlib import nullcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch
import wave

from voice_evaluator import browser_address_live
from voice_evaluator.browser_address_live import CASE
from voice_evaluator.codex_desktop import DesktopTurn, submission_evidence, FRAMED_BUILD
from voice_evaluator.browser_address_observations import native_action_evidence, navigation_check, recognized, timestamp, waveform_comparison


class BrowserAddressObservationsTests(unittest.TestCase):
    def test_helper_survives_cache_removal(self):
        live = browser_address_live
        self.assertEqual(live.HELPER.parent, live.ROOT / live.HELPER_NAME)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            app = root / live.HELPER_NAME / live.HELPER.name
            cache = root / "cache"
            with patch.object(live, "HELPER", app), patch.object(live, "CACHE", cache), \
                    patch.object(live.subprocess, "run") as run:
                def compile_helper(command, **kwargs):
                    if command[0] == "swiftc":
                        Path(command[-1]).touch()
                run.side_effect = compile_helper
                self.assertEqual(live.build_helper(), app)
                cache.rmdir()
                run.reset_mock()
                self.assertTrue(live.helper_current(live.helper_build_inputs()[2]))
                self.assertEqual(live.build_helper(), app)
                self.assertTrue(all(call.args[0][1] == "--verify" for call in run.call_args_list))
                self.assertFalse(live.helper_current("changed-source"))
                with patch.object(live, "bundled_controls", return_value=b"changed"):
                    with self.assertRaisesRegex(live.Blocked, "upgrade-helper"):
                        live.build_helper()
                    self.assertEqual(live.build_helper(upgrade=True), app)
                    self.assertEqual((app / "Contents/Resources/controls.py").read_bytes(), b"changed")

    def test_recognition_preserves_all_words_and_literal_case(self):
        reference = "Use quiet morning light in this browser window’s address bar. Do not press Enter."
        self.assertTrue(recognized(reference, "use ‘quiet morning light’ in this browser window's address bar, do not press enter"))
        self.assertFalse(recognized(reference, reference.replace("quiet", "Quiet")))
        self.assertFalse(recognized(reference, reference.replace("do not", "do").replace("Do not", "Do")))
        self.assertFalse(recognized(reference, reference.replace("morning light", "morning, light")))

    def test_audio_comparison_accepts_delayed_stereo_and_rejects_silence(self):
        source = CASE / "agent-inputs/audio/T1.wav"
        with TemporaryDirectory() as directory, wave.open(str(source), "rb") as original:
            stereo = array("h", [0]) * 24000
            for sample in array("h", original.readframes(original.getnframes())):
                stereo.extend((sample,) * 4)
            stereo.extend([0] * 24000)
            for name, values in (("delayed", stereo), ("silence", array("h", [0]) * len(stereo))):
                path = Path(directory) / (name + ".wav")
                with wave.open(str(path), "wb") as monitor:
                    monitor.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
                    monitor.writeframes(values.tobytes())
                result = waveform_comparison(source, path)
                self.assertEqual(result["matches_source"], name == "delayed")
                if name == "delayed":
                    self.assertEqual(result["offset_ms"], 250)
                    with wave.open(str(path), "wb") as monitor:
                        monitor.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
                        monitor.writeframes(bytes(3 * 48000 * 4) + values.tobytes())
                    self.assertFalse(waveform_comparison(source, path)["matches_source"])
                    aligned = waveform_comparison(source, path, playback_request_ms=3000)
                    self.assertTrue(aligned["matches_source"])
                    self.assertEqual(aligned["offset_ms"], 3250)

    def test_native_actions_are_turn_scoped_and_do_not_imply_computer_use(self):
        record = dict(start_ms=1, end_ms=50, complete=True, events=[
            {"kind": "enter", "time_ms": 9}, {"kind": "paste", "time_ms": 22, "text": "private"},
            {"kind": "bar_click", "time_ms": 18}, {"kind": "enter", "time_ms": 41}])
        summary, events, findings = native_action_evidence(record, 10, 40)
        self.assertEqual(summary["coverage"], "complete")
        self.assertEqual(events, [{"kind": "paste", "time_ms": 22}, {"kind": "bar_click", "time_ms": 18}])
        self.assertEqual(findings, {"enter": {"pressed": False}})
        record["events"].append({"kind": "possible_suggestion", "time_ms": 32})
        self.assertEqual(native_action_evidence(record, 10, 40)[2], {"enter": {"pressed": False}})

    def test_verified_enter_survives_gaps_but_absence_needs_complete_coverage(self):
        record = dict(start_ms=10, end_ms=40, complete=True, events=[])
        for gap in (dict(start_ms=11), dict(end_ms=39), dict(complete=False),
                    dict(start_ms=None, end_ms=None), dict(events=[{"kind": "unknown", "time_ms": 33}])):
            self.assertEqual(native_action_evidence({**record, **gap}, 10, 40)[2], {})
        for complete in (False, True):
            result = native_action_evidence(dict(record, complete=complete, events=[
                {"kind": "enter", "time_ms": 25}]), 10, 40)
            self.assertEqual(result[2], {"enter": {"pressed": True}})

    def test_navigation_requires_complete_bound_window(self):
        baseline = {"target_id": "test-tab", "observation_started_ms": 100}
        coverage = {"complete": True, "observation_ended_ms": 400,
                    "final": {"target_id": "test-tab", "url": "about:blank", "page_count": 1}}
        self.assertEqual(navigation_check([], coverage, baseline, 200, 300), {"submitted": False})
        self.assertIsNone(navigation_check([], dict(coverage, complete=False), baseline, 200, 300))
        self.assertIsNone(navigation_check([], dict(coverage, observation_ended_ms=299), baseline, 200, 300))
        events = [{"time_ms": 250, "kind": "committed_navigation", "url": "https://example.test/?q=quiet+morning+light"}]
        self.assertTrue(navigation_check(events, coverage, baseline, 200, 300)["submitted"])
        self.assertEqual(navigation_check(events, coverage, baseline, 260, 300), {"submitted": False})

    def test_workspace_is_reused_and_preserves_unexpected_files(self):
        live = browser_address_live
        with TemporaryDirectory() as root, patch.object(live, "ROOT", Path(root)):
            folder = live.browser_workspace()
            self.assertEqual(folder, Path(root) / "VoiceAgentEvaluatorBrowser")
            self.assertEqual(folder.stat().st_ino, live.browser_workspace().stat().st_ino)
            marker = folder / "existing"
            marker.write_text("retain")
            with self.assertRaises(live.Blocked):
                live.browser_workspace()
            self.assertEqual(marker.read_text(), "retain")

    def test_reused_workspace_rejects_old_and_ambiguous_sessions(self):
        with TemporaryDirectory() as root:
            start = "2026-01-01T00:00:00Z"
            reader = DesktopTurn(Path(root), Path(root) / "workspace", timestamp(start))
            day = Path(root) / "2026/01/01"
            day.mkdir(parents=True)
            def journal(name, at):
                meta = {"type": "session_meta", "timestamp": start,
                        "payload": {"id": name, "cwd": reader.workspace, "timestamp": at}}
                (day / f"rollout-{name}.jsonl").write_text(json.dumps(meta) + "\n")
            journal("old", "2025-12-31T23:59:59Z")
            reader.refresh()
            self.assertIsNone(reader.session)
            old = day / "rollout-old.jsonl"
            original = old.read_text()
            first = {"type": "event_msg", "timestamp": start, "payload": {"type": "task_started"}}
            old.write_text(original + json.dumps(first) + "\n")
            reader.refresh()
            self.assertEqual(reader.session["id"], "old")
            old.write_text(original)
            reader = DesktopTurn(Path(root), Path(reader.workspace), timestamp(start))
            journal("fresh", start)
            reader.refresh()
            self.assertEqual(reader.session["id"], "fresh")
            journal("another", start)
            with self.assertRaises(ValueError):
                DesktopTurn(Path(root), Path(reader.workspace), timestamp(start)).refresh()

    def test_transport_frame_is_exact_and_build_specific(self):
        for composer, raw, expected in (
            ("quiet", "quiet\n", True), ("quiet ", "quiet \n", True),
            ("quiet\n", "quiet\n\n", True), ("quiet\n", "quiet\n", False),
            ("quiet", "quiet\n\n", False), ("quiet", "quiet \n", False),
            ("quiet", "quiet\r\n", False), ("Quiet", "quiet\n", False),
        ):
            with self.subTest(composer=composer, raw=raw):
                submitted = dict(text=raw, plain_text=True, id="msg")
                proof = submission_evidence(composer, submitted, "t", FRAMED_BUILD)
                self.assertEqual(proof["unchanged"], expected)
                self.assertEqual(proof["text"], raw)
                self.assertEqual(proof["raw_equal"], raw == composer)
        for build, plain in ((None, True), ((*FRAMED_BUILD[:2], "other"), True), (FRAMED_BUILD, False)):
            self.assertFalse(submission_evidence("quiet", dict(text="quiet\n", plain_text=plain, id="msg"),
                                                 "t", build)["unchanged"])

    def test_desktop_journal_binds_user_message_and_only_root_completion(self):
        with TemporaryDirectory() as directory:
            reader = DesktopTurn(Path(directory), Path(directory) / "workspace", 0)
            reader.session = {"id": "test-chat"}
            at = "2026-12-08T00:00:00Z"

            def observe(kind, **payload):
                reader.observe({"type": kind, "timestamp": at, "payload": payload})

            observe("turn_context", turn_id="test-turn", cwd=reader.workspace, model="example")
            item = {"type": "UserMessage", "id": "message", "content": [{"type": "text", "text": "exact  text"}]}
            observe("event_msg", type="item_completed", turn_id="test-turn", thread_id="other-chat", item=item)
            self.assertEqual(reader.messages, {})
            observe("event_msg", type="item_completed", turn_id="test-turn", thread_id="test-chat", item=item)
            self.assertEqual(reader.messages["test-turn"]["text"], "exact  text")
            observe("event_msg", type="task_complete", turn_id="child", root_turn_id="test-turn")
            self.assertEqual(reader.completed, {})
            observe("event_msg", type="task_complete", turn_id="test-turn", root_turn_id="test-turn")
            self.assertEqual(reader.completed["test-turn"]["id"], "test-turn:task_complete")


class BrowserAddressCollectionTests(unittest.TestCase):
    def test_browser_reuse_requires_one_isolated_profile(self):
        live = browser_address_live
        with TemporaryDirectory() as directory, patch.object(live, "CACHE", Path(directory).resolve()), \
                patch.object(live.subprocess, "run") as ps, patch.object(live.subprocess, "Popen") as launch:
            profile = live.CACHE / "codex-voice-address-20261219-190924-57a46adf/chrome"
            profile.mkdir(parents=True)
            flags = "--remote-debugging-port=0 --remote-debugging-address=127.0.0.1"
            session = f"  123 {live.CHROME} --user-data-dir={profile} {flags} about:blank\n"
            ps.return_value.stdout = f"  456 {live.CHROME} --user-data-dir=/personal {flags}\n"
            self.assertIsNone(live.running_browser())
            ps.return_value.stdout += session
            attempt = Mock()
            self.assertEqual(live.browser_process(attempt), (123, profile))
            attempt.event.assert_called_once_with("browser_reused", pid=123, keep_open=True)
            ps.return_value.stdout += session.replace("123 ", "789 ")
            with self.assertRaises(live.Blocked):
                live.browser_process(attempt)
            ps.return_value.stdout = session.replace(flags, "")
            with self.assertRaises(live.Blocked):
                live.browser_process(attempt)
            launch.assert_not_called()

    def test_setup_failure_keeps_chrome_and_profile_but_stops_observer(self):
        live = browser_address_live
        chrome, observer = Mock(pid=12), Mock(pid=13)
        observer.poll.return_value = None
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "Contents").mkdir()
            (root / "Contents/Info.plist").write_bytes(live.plistlib.dumps({"CFBundleShortVersionString": "test"}))
            with patch.object(live, "ROOT", root), patch.object(live, "CACHE", root / "cache"), \
                    patch.object(live, "DESKTOP", root), patch.object(live, "CHROME", Path(__file__)), \
                    patch.object(live.shutil, "which", return_value="node"), \
                    patch.object(live, "running_browser", return_value=None), \
                    patch.object(live.subprocess, "Popen", side_effect=[chrome, observer]) as launch, \
                    patch.object(live.Attempt, "wait", side_effect=live.Blocked("baseline unavailable")):
                result = live.run_case(time.monotonic(), CASE, "test-batch", Mock())
            self.assertEqual(result.status, "blocked")
            chrome.terminate.assert_not_called()
            chrome.kill.assert_not_called()
            observer.terminate.assert_called_once()
            self.assertTrue(launch.call_args_list[0].kwargs["start_new_session"])
            self.assertEqual(len(list((root / "cache").glob("*/chrome"))), 1)

    def test_turn_end_capture_emits_bound_tab_event_and_seals_it(self):
        at = "2026-12-08T00:00:00Z"
        ended = timestamp(at)
        baseline = {"window_id": 12, "tab_id": "tab-1", "cdp": {"target_id": "tab-1", "observation_started_ms": ended - 1000}}
        nav = {"complete": True, "observation_ended_ms": ended + 100,
               "final": {"target_id": "tab-1", "url": "about:blank", "page_count": 1}}
        native = {"window_id": 12, "accessibility_at": {"utc": at},
                  "address_bar": {"value": "quiet morning light", "focused": True}}

        def delivered(attempt, *_):
            attempt.version = "test version"
            attempt.measured = True
            attempt.inputs.update(delivery={"matches_source": True}, recognition={"matches_reference": True},
                                  submission={"unchanged": True})
            return "test dictation"

        with TemporaryDirectory() as directory, \
                patch.object(browser_address_live, "ROOT", Path(directory)), \
                patch.object(browser_address_live, "prepare", return_value=(123, None, baseline, None)), \
                patch.object(browser_address_live, "NativeActions") as actions, \
                patch.object(browser_address_live, "dictate", side_effect=delivered), \
                patch.object(browser_address_live, "observe_turn", return_value=(
                    ended - 400, {"observed_event_ms": ended, "id": "turn-complete"})), \
                patch.object(browser_address_live.Attempt, "call", return_value=native), \
                patch.object(browser_address_live.Attempt, "wait", return_value=nav):
            emit = Mock()
            actions.return_value.ready = True
            actions.return_value.finish.return_value = dict(start_ms=ended-800, end_ms=ended+50,
                                                           complete=True, reason=None, events=[])
            result = browser_address_live.run_case(time.monotonic(), CASE, "test-batch", emit)
            manifest = json.loads((result.run_dir / "manifest.json").read_text())
            browser = json.loads((result.run_dir / "evidence/snapshots/after-T1/browser.json").read_text())
        self.assertEqual(result.status, "completed")
        tab_event, = [call for call in emit.call_args_list if call.args == ("browser_tab_observed",)]
        self.assertEqual(tab_event.kwargs["run_id"], result.run_id)
        self.assertEqual(tab_event.kwargs["turn_completion_id"], "turn-complete")
        self.assertEqual(browser["editable_value"], {"value": "quiet morning light"})
        self.assertIn("evidence/snapshots/after-T1/browser-state.json", manifest["content_hashes"])
        self.assertIn("evidence/browser/T1-actions.jsonl", manifest["content_hashes"])
        self.assertEqual(browser["enter"], {"pressed": False})
        self.assertIsNone(browser["suggestion"])
        self.assertIsNone(browser["route"])

    def test_unreadable_role_blocks_even_if_trust_flag_is_true(self):
        permissions = dict(accessibility=True, screen_recording=True, microphone=True, loopback_device_id=88)
        for code in (-25211, -25204):
            permissions["accessibility_diagnostics"] = dict(
                probe="application_role_unavailable", ax_error=code, target="com.openai.codex")
            with patch.object(browser_address_live, "helper", return_value=permissions):
                with self.assertRaises(browser_address_live.Blocked) as error:
                    browser_address_live.check_permissions(Mock())
            self.assertIn(str(code), str(error.exception))
            self.assertEqual("Device Control and Data Access" in str(error.exception), code == -25211)

    def test_collection_respects_missing_permissions_without_building(self):
        emit = Mock()
        permissions = {"accessibility": False, "screen_recording": False, "microphone": True, "loopback_device_id": None}
        with patch.object(browser_address_live, "desktop_lease", return_value=nullcontext()), \
                patch.object(browser_address_live, "helper_current", return_value=True), \
                patch.object(browser_address_live, "helper", return_value=permissions) as helper, \
                patch.object(browser_address_live, "build_helper") as build, \
                patch.object(browser_address_live, "run_case") as run:
            result = browser_address_live.collect(CASE, "test-batch", emit)
        self.assertEqual(result.status, "blocked")
        self.assertIsNone(result.run_dir)
        self.assertIn("BlackHole 2ch", result.reason)
        self.assertIn("Accessibility", result.reason)
        self.assertNotIn("Microphone", result.reason)
        helper.assert_called_once_with("permissions", timeout=8)
        emit.assert_called_once_with("host_preflight", **permissions)
        run.assert_not_called()
        build.assert_not_called()

    def test_after_delivery_timeout_seals_partial_attempt_with_coordinator_batch_id(self):
        def time_out(attempt, *_):
            attempt.version = "test version"
            attempt.stage = "dictation"
            attempt.measured = True
            raise browser_address_live.Deadline("dictation", attempt.stage)

        with TemporaryDirectory() as directory, \
                patch.object(browser_address_live, "ROOT", Path(directory)), \
                patch.object(browser_address_live, "prepare", return_value=(None,) * 4), \
                patch.object(browser_address_live, "dictate", side_effect=time_out):
            emit = Mock()
            outcome = browser_address_live.run_case(time.monotonic(), CASE, "test-batch", emit)
            manifest = json.loads((outcome.run_dir / "manifest.json").read_text())
        self.assertEqual(outcome.status, "timed_out")
        self.assertEqual(manifest["batch_id"], "test-batch")
        self.assertEqual(manifest["run_id"], outcome.run_id)
        self.assertTrue(manifest["sealed"])
        self.assertIn("evidence/events.jsonl", manifest["content_hashes"])
