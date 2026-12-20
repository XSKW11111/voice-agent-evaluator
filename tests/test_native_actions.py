import time
import unittest
from unittest.mock import Mock, patch

from voice_evaluator.native_actions import NativeActions, _Mac


class NativeActionsTests(unittest.TestCase):
    def setUp(self):
        uptime = patch("voice_evaluator.native_actions._uptime_ns", side_effect=time.monotonic_ns)
        uptime.start()
        self.addCleanup(uptime.stop)
        self.mac = Mock()
        self.mac.trusted.return_value = self.mac.listen.return_value = True
        self.mac.secure.return_value = self.mac.timeout.return_value = False
        self.mac.enabled.return_value = True
        self.mac.own.side_effect = lambda stack, obj: obj
        self.mac.timestamp.side_effect = lambda event: time.monotonic_ns()
        self.mac.flags.return_value = 0
        self.mac.on_bar.return_value = True
        self.mac.run.side_effect = lambda *args: time.sleep(.002) or 3
        mock = patch("voice_evaluator.native_actions._Mac", return_value=self.mac)
        mock.start()
        self.addCleanup(mock.stop)

    def start(self):
        monitor = NativeActions(321, 123).start()
        self.addCleanup(monitor.finish)
        return monitor

    def test_no_key_text_coordinates_or_unrelated_keys(self):
        monitor = self.start()
        key, mouse = [call.args for call in self.mac.tap.call_args_list]
        self.assertEqual(key[:4], (321, 0, 1, 1 << 10))
        self.assertEqual(mouse[:4], (321, 0, 1, sum(1 << n for n in [1, 2, 3, 4, 25, 26])))
        for code in (36, 76, 125, 48, 12, 9):
            self.mac.field.return_value = code
            self.mac.flags.return_value = (1 << 20) if code == 9 else 0
            self.assertEqual(key[4](None, 10, 555, None), 555)
        mouse[4](None, 1, 555, None)
        self.mac.on_bar.return_value = False
        mouse[4](None, 2, 555, None)
        report = monitor.finish()
        self.assertIs(report, monitor.finish())
        self.assertTrue(report["complete"])
        self.assertEqual([e["kind"] for e in report["events"]],
                         ["enter", "enter", "possible_suggestion", "possible_suggestion", "paste",
                          "bar_click", "possible_suggestion"])
        for event in report["events"]:
            self.assertEqual(set(event), {"time_ms", "kind"})
            self.assertLessEqual(report["start_ms"], event["time_ms"])
            self.assertLessEqual(event["time_ms"], report["end_ms"])
        self.assertEqual(self.mac.invalidate.call_count, 2)

    def test_unbound_or_unfocused_never_proves_enter(self):
        monitor = self.start()
        self.mac.field.return_value = 36
        for scope in (None, False):
            self.mac.on_bar.return_value = scope
            monitor._observe(self.mac, 1, 10, 555)
        result = monitor.finish()
        self.assertEqual(result["events"], [])
        self.assertFalse(result["complete"])

    def test_ax_requires_same_native_window_and_toolbar(self):
        native = object.__new__(_Mac)
        native.string = lambda _, text, encoding: text
        native.release = lambda obj: None
        values = {(1, b"AXFocusedWindow"): 2, (1, b"AXFocusedUIElement"): 3,
                  (3, b"AXWindow"): 2, (3, b"AXRole"): 4, (3, b"AXTitle"): 5,
                  (3, b"AXParent"): 6, (6, b"AXRole"): 7}
        strings = {4: b"AXTextField", 5: b"Address and search bar", 7: b"AXToolbar"}

        def attr(node, key, result):
            value = values.get((getattr(node, "value", node), key))
            result._obj.value = value
            return 0 if value else 1

        native.attr = attr
        native.equal = lambda a, b: strings.get(a.value, a.value) == getattr(b, "value", b)
        native.window = lambda node, result: setattr(result._obj, "value", 123) or 0
        self.assertTrue(native.on_bar(1, 123, None))
        self.assertIsNone(native.on_bar(1, 456, None))
        strings[7] = b"AXWebArea"
        self.assertFalse(native.on_bar(1, 123, None))
        strings[7] = b"AXToolbar"
        strings[5] = b"Search"
        self.assertFalse(native.on_bar(1, 123, None))

    def test_disabled_tap_prevents_complete_coverage(self):
        monitor = self.start()
        self.mac.tap.call_args_list[0].args[4](None, 0xFFFFFFFE, None, None)
        self.assertFalse(monitor.finish()["complete"])

    def test_unavailable_or_partial_access(self):
        self.mac.listen.return_value = False
        self.assertFalse(self.start().finish()["complete"])
        self.mac.tap.assert_not_called()
        self.mac.listen.return_value = True
        self.mac.secure.return_value = True
        self.assertFalse(self.start().finish()["complete"])
        self.mac.secure.return_value = False
        self.mac.tap.side_effect = [1, OSError("unavailable")]
        self.assertFalse(self.start().finish()["complete"])
        self.mac.invalidate.assert_called_with(1)

    def test_pid_must_be_scoped(self):
        for pid in (0, -1, 2**32, None):
            self.assertFalse(NativeActions(pid, 123).start().finish()["complete"])
        self.mac.tap.assert_not_called()
