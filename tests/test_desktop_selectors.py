from pathlib import Path
import unittest
from unittest.mock import patch

from voice_evaluator import browser_address_live as live
from voice_evaluator.desktop_selectors import codex_selection, chrome_selection, SelectionError, BUTTONS, recording_toolbar


def node(role, text, x=400, y=450, **extra):
    return dict(role=role, labels=[text], ancestry=[], ref=text,
                bounds=dict(x=x, y=y, width=40, height=20), **extra)


class DesktopSelectors(unittest.TestCase):
    def setUp(self):
        self.workspace = Path("/example/VoiceAgentEvaluatorBrowser")
        self.marker = node("AXStaticText", "marker", value=self.workspace.name)
        self.marker["ancestry"] = ["AXButton"]
        self.editor = node("AXTextArea", "Prompt", value="")
        self.editor["bounds"].update(x=350, width=400)
        self.button = node("AXButton", "Dictate")
        self.snapshot = dict(version=1, window="window", title="New chat", at={},
                             bounds=dict(x=0, y=0, width=1000, height=800),
                             nodes=[self.marker, self.editor, self.button])

    def select(self, action="codex-state", *args):
        return codex_selection(self.snapshot, self.workspace, action, *args)

    def test_exact_selector_and_window_title(self):
        state, refs = self.select("start-dictation")
        self.assertEqual(state["workspace_match"], "composer_selector")
        self.assertEqual(refs, ("window", "marker", "Prompt", "Dictate"))
        self.snapshot["title"] = str(self.workspace)
        self.assertEqual(self.select()[0]["workspace_match"], "window_title")

    def test_project_popup_requires_exact_active_project(self):
        self.marker.update(role="AXPopUpButton", ancestry=[], labels=["Change project: VoiceAgentEvaluatorBrowser"], value="")
        self.assertEqual(self.select()[0]["workspace_match"], "composer_selector")
        for label in ("Change project: VoiceAgentEvaluatorBrowser-old", "VoiceAgentEvaluatorBrowser?", "Change project: other"):
            self.marker["labels"] = [label]
            with self.assertRaises(SelectionError):
                self.select()

    def test_sidebar_or_stale_workspace_cannot_bind(self):
        for change in ({"ancestry": ["AXOutline", "AXButton"]},
                       {"value": "VoiceAgentEvaluatorBrowser-old"}, {"ancestry": []}):
            with patch.dict(self.marker, change), self.assertRaises(SelectionError):
                self.select()
        self.marker["bounds"]["x"] = 10
        with self.assertRaises(SelectionError):
            self.select()

    def test_blank_textarea_line_but_never_trim_prompt(self):
        self.editor["value"] = "\n"
        self.assertEqual(self.select("start-dictation")[0]["composer_text"], "")
        self.editor["value"] = "message\n"
        self.assertEqual(self.select()[0]["composer_text"], "message\n")
        with self.assertRaises(SelectionError):
            self.select("start-dictation")

    def test_duplicate_controls_block(self):
        for duplicate in (self.editor, self.button):
            with patch.dict(self.snapshot, nodes=self.snapshot["nodes"] + [duplicate]):
                with self.assertRaises(SelectionError):
                    self.select("start-dictation")

    def test_submit_rechecks_text_and_never_passes_it_in_argv(self):
        self.button.update(labels=["Send"], ref="send-ref")
        self.editor["value"] = "the exact transcript"
        with patch.object(live, "native_helper", return_value=self.snapshot) as call:
            with self.assertRaises(live.Blocked):
                live.helper("submit", 42, self.workspace, "other")
            self.assertEqual(call.call_count, 1)
            live.helper("submit", 42, self.workspace, self.editor["value"])
            self.assertEqual(call.call_args.args, ("codex-press", 42, "window", "marker", "Prompt", "send-ref"))

    def test_generic_stop_and_voice_chat_do_not_establish_recording(self):
        for name in ("Stop", "Stop agent", "Start new voice chat", "Cancel"):
            self.button.update(labels=[name])
            self.assertFalse(self.select()[0]["dictation_recording"])
            with self.assertRaises(SelectionError):
                self.select("stop-dictation")

    def test_draft_blocks_before_press(self):
        self.editor["value"] = "pending"
        with patch.object(live, "native_helper", return_value=self.snapshot) as call:
            with self.assertRaises(live.Blocked):
                live.helper("start-dictation", 42, self.workspace)
            self.assertEqual(call.call_count, 1)
            self.assertEqual(call.call_args.args, ("codex-snapshot", 42))

    def test_recording_and_stale_press(self):
        self.button.update(labels=["Stop dictation"])
        self.assertTrue(self.select()[0]["dictation_recording"])
        with patch.object(live, "native_helper", side_effect=[self.snapshot, live.Blocked("changed")]) as call:
            with self.assertRaisesRegex(live.Blocked, "changed"):
                live.helper("stop-dictation", 42, self.workspace)
            self.assertEqual(call.call_count, 2)

    def test_only_non_sending_stop_is_selected_by_value(self):
        self.button.update(labels=[], value="Stop dictation", ref="stop")
        self.snapshot["nodes"].extend([node("AXButton", "Cancel dictation"),
                                       node("AXButton", "Transcribe and send")])
        state, refs = self.select("stop-dictation")
        self.assertTrue(state["dictation_recording"])
        self.assertEqual(refs[-1], "stop")
        self.assertEqual(state["composer_controls"],
                         ["cancel dictation", "stop dictation", "transcribe and send"])

    def test_pending_cancel_and_send_are_never_stop(self):
        for text in ("Starting dictation; click to cancel", "Cancel dictation", "Cancel transcription",
                     "Finish dictation and submit", "Transcribe and send", "Finishing dictation"):
            self.button.update(labels=[text], value="Stop dictation")
            self.assertFalse(self.select()[0]["dictation_recording"])
            with self.assertRaises(SelectionError):
                self.select("stop-dictation")

    def test_conflicting_controls_are_not_recording_evidence(self):
        self.snapshot["nodes"].append(node("AXButton", "Stop dictation"))
        with self.assertRaises(SelectionError):
            self.select()

    def test_recording_replaces_editor_and_requires_bound_pair(self):
        stop = node("AXButton", "Stop dictation")
        cancel = node("AXButton", "Cancel dictation", x=100)
        anchor = dict(window="window", bounds=stop["bounds"].copy())
        self.snapshot["nodes"] = [stop, cancel]
        self.assertEqual(recording_toolbar(self.snapshot, anchor)["Stop dictation"], stop["bounds"])
        for controls in ([stop], [cancel], [stop, stop, cancel], [stop, node("AXButton", "Transcribe and send")]):
            with patch.dict(self.snapshot, nodes=controls):
                self.assertIsNone(recording_toolbar(self.snapshot, anchor))
        with patch.dict(stop["bounds"], x=440):
            self.assertIsNone(recording_toolbar(self.snapshot, anchor))
        with patch.dict(self.snapshot, window="other"), self.assertRaises(SelectionError):
            recording_toolbar(self.snapshot, anchor)

    def test_selector_edit_does_not_require_swift_build(self):
        key = live.helper_build_inputs()[2]
        with patch.dict(BUTTONS, {"start-dictation": {"new label"}}):
            self.assertFalse(self.select()[0]["dictation_ready"])
            self.assertEqual(live.helper_build_inputs()[2], key)

    def test_chrome_evidence_shape_and_ambiguity(self):
        field = node("AXTextField", "Address and search bar", y=60, index=1,
                     value="quiet morning light", focused=True, address_bar_unobscured=True)
        def capture(fields):
            return chrome_selection(dict(fields=fields, native_accessibility_tree=[{}, {"role": "AXTextField"}],
                                         window_bounds=self.snapshot["bounds"]))
        with self.assertRaises(SelectionError):
            capture([field, field])
        out = capture([field])
        self.assertEqual(capture([field]), out)
        with self.assertRaises(SelectionError):
            capture([dict(field, index=0)])
        self.assertTrue(out["address_bar_unobscured"])
        self.assertTrue(out["native_accessibility_tree"][1]["address_bar"])
        self.assertEqual(out["address_bar"]["value"], "quiet morning light")
