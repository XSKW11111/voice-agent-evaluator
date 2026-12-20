from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from voice_evaluator import controls_app as controls
from voice_evaluator.live_support import Blocked
from voice_evaluator.run_log import RunLog


class ControlsAppTest(unittest.TestCase):
    def test_single_helper_owns_controls_and_capture(self):
        from voice_evaluator import browser_address_live as live
        self.assertEqual(live.HELPER, controls.APP)
        with patch.object(Path, "is_dir", return_value=True):
            self.assertIn(str(live.HELPER), controls.command("monitor", Path("controls-test"), 12, 34))
        permissions = dict(accessibility=True, posting=True, microphone=True, loopback_device_id=73,
                           screen_recording=True, monitoring=False)
        with patch.object(live, "helper", return_value=permissions), self.assertRaisesRegex(Blocked, "Input Monitoring"):
            live.check_permissions(lambda *args, **kwargs: None)

    def test_no_fallback_to_launcher_permissions(self):
        with patch.object(controls, "native_helper", return_value={"accessibility": False, "posting": False}):
            self.assertFalse(controls.native_click_available())
        with patch.object(controls, "APP", Path("/missing-controls-test-app")), self.assertRaises(Blocked):
            controls.command("permissions", Path("controls-test"))

    def test_control_host_receives_no_transcript(self):
        with patch.object(controls, "control") as run:
            controls.click_dictate(42, dict(x=20, y=80, width=25, height=25), b"Send")
        self.assertEqual(run.call_args.args[:-1], ("click", 42, "Send", 20, 80, 25, 25))

    def test_secondary_log_io_failure_deferred_until_after_cleanup(self):
        with TemporaryDirectory() as tmp:
            log = RunLog(Path(tmp), "BROWSER-ADDRESS-01", "sample")
            with patch.object(Path, "open", side_effect=OSError("disk full")):
                log.record("virtual_input_selected", device_id=1)
            with self.assertRaisesRegex(OSError, "disk full"):
                log.finish({"status": "blocked"}, {"grading_status": "completed", "report_paths": {}}, Path(tmp))
