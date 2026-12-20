# Run the spoken Chrome address-bar benchmark

This runner uses the existing Kokoro WAV for `BROWSER-ADDRESS-01`. It opens a dedicated Codex chat in the dedicated empty `VoiceAgentEvaluatorBrowser/` folder in the checkout and prepares one `about:blank` tab in a separate Chrome profile on the same Mac. Keep the desktop unlocked so the prepared window is available for capture.

## Evaluator independence

Start `voice-agent-evaluator` from a standalone terminal or job runner. The evaluator uses its own Python process, native Mac helper, BlackHole and local Node.js installation. Codex is the test target. No supervising agent, Codex Computer Use tool, MCP connection, or Codex CLI is needed by the evaluator. The target still needs its own capabilities for the task.

## One-time Mac setup

1. Install BlackHole 2ch. Leave your usual microphone and output selected. The runner temporarily selects BlackHole as the system input, sends the case WAV directly to BlackHole output, and restores the input device afterward.
2. From this checkout on the desktop Mac, launch the named helper and request permissions.

   ```sh
   ./voice-agent-evaluator setup codex-desktop
   ```

   Give **Voice Agent Evaluator Live Helper** Microphone, Input Monitoring, Accessibility (called **Device Control and Data Access** on macOS 27.2.1), and Screen & System Audio Recording access in **System Settings → Privacy & Security**. Setup installs `Voice Agent Evaluator Live Helper/Voice Agent Evaluator Live Helper.app` in the project and prints its absolute path. Select this copy if macOS shows an older entry from `.cache`. The app and its build record survive cache cleanup. Moving the project or rebuilding the helper may require granting access again. If macOS asks to quit and reopen the helper, accept, then rerun setup. Keep the helper at its printed path.
3. Keep Terminal permissions off. The [control dispatcher](evaluator-controls.swift) runs inside Live Helper. Setup and evaluation reuse a matching app. If setup reports a different build, review [the build inputs](../docs/evaluator-design.md#build-and-verification) before running `./voice-agent-evaluator setup codex-desktop --upgrade-helper`. Recheck grants after an upgrade.
4. Ensure the desktop app that hosts Codex has Microphone access. Its Dictate control and its usual Computer Use permission for Chrome must already work on this Mac. Resolve any permission prompt in this one-time setup before starting a measured attempt.

The helper checks the application role of a running Codex or Chrome process without reading its window contents. AXError -25211 means macOS disabled access. After rebuilding the ad hoc signed helper, an enabled entry may still refer to the earlier binary. Remove only the old helper entry in the affected pane and re-add the current project app. Recheck with setup.

5. Review the Codex folder trust prompt for `VoiceAgentEvaluatorBrowser/` once. Keep the folder empty. Each evaluation requests a new chat there. Persistent results stay under `runs/` and `reports/`, with Markdown notes in `docs/run-logs/`.

## Run and review

Run from a logged-in Mac desktop session with Codex, Chrome, Python 3.9+, Node.js 22+, and the Swift command-line tools.

```sh
./voice-agent-evaluator eval BROWSER-ADDRESS-01.json
```

`eval` checks the live permissions and audio device before starting the case. The command emits each observed milestone as JSON Lines. It gives dictation and browser execution 60 seconds each and the entire collection 180 seconds. The timeout event names both the expired deadline and active stage.

The collector compares a recording from BlackHole against the original WAV. It reads the finished composer through macOS Accessibility, then compares it with the independently observed user message and turn ID in the desktop journal. The paired Chrome screenshot and native accessibility tree use the prepared window ID and the desktop turn-completion event. The runner currently qualifies capture starts within two seconds of that event. Chrome DevTools supplies the isolated tab identity, committed URL and navigation trace.

The [desktop adapter](../voice_evaluator/codex_desktop.py) ignores tool calls and assistant claims. The [native monitor](../voice_evaluator/native_actions.py) runs under the dedicated Voice Agent Evaluator Live Helper app. If macOS withholds access, the action trace reports unavailable coverage. Check Voice Agent Evaluator Live Helper in Privacy & Security for native action checks. The monitor listens only to the dedicated Chrome PID and stores action categories and timestamps. Enter requires verified address-bar focus. An uninterrupted trace is required to verify its absence. How an edit was initiated and whether a suggestion was selected remain unverifiable without additional evidence. Native field values, focus, visibility and navigation have separate evidence sources. A finished empty composer also requires an explicit completion signal to verify a recognition failure. If the desktop layout does not expose an identifiable composer or Dictate control, the runner stops at setup and logs the missing binding.

Each dispatch creates a new `docs/run-logs/<UTC>-<case>-<batch>.md` timeline, including blocked attempts. The CLI emits the path as `run_log`. The [submission comparison](../docs/evaluator-design.md#exact-submission-and-desktop-framing) records raw equality separately from the exact user message body.

The command saves the case result and evidence paths in `runs/<batch_id>/batch.json` and prints the location of `report.html`. The report includes the input, expected values, observed evidence, and per-check results when an attempt reaches measurement. It records missing prerequisites when collection stops at setup. The runner reuses the running test Chrome profile from this checkout and emits `browser_reused`. If none is running, it launches one. Each run starts a new observer and requires a single `about:blank` tab and an unfocused address bar. Multiple matching profiles or an unsuitable tab block setup. The window stays open after failures. The observer stops. Close the window when finished inspecting it. Its local DevTools endpoint is active while Chrome is running, so reserve it for the test.

## Changing desktop selectors

Edit [desktop_selectors.py](../voice_evaluator/desktop_selectors.py) for workspace matching, composer names, button labels, relative positions and Chrome toolbar field selection. Restart the Python command after editing. Most selector changes take effect on the next launch. The Chrome labels are also bundled with the native event monitor and require an upgrade when changed.

| Layer | Contract |
| --- | --- |
| Swift helper | Reads native roles, text, labels, ancestry and bounds for the designated process. Captures Chrome fields and screenshot visibility together. Handles device routing and WAV I/O. |
| Python selectors | Match the exact workspace title or a selector by the unique composer. Exclude sidebar rows. Require a unique action and unchanged dictated text before sending. Choose one Chrome field and return the established evidence shape. |
| Python runner | Calls the helper with the remaining stage deadline. Keeps the full Codex snapshot temporary. Records selected evidence and diagnostic counts. |
| Native press | Re-read the focused Codex window. Recheck the window and selected references against the observed attributes. Abort on mismatch. A rejected press does not trigger an automatic second press. |

The temporary snapshot is exchanged through a private per-call directory in the project cache. Avoid printing or saving the full response because it can include unrelated window text. The live adapter checks the process, role and exact button label at the selected point before posting a native mouse event. The helper's separate reference-based press command remains available for diagnostics.

The signed app includes both Swift sources and the pinned Python click and event-monitoring code. Review [build inputs and upgrade policy](../docs/evaluator-design.md#build-and-verification) before replacing it.
