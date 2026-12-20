# WRITE-03 Mac evidence capture

Use a dedicated test browser profile and window containing the seeded Gmail session. Supply the process ID, window ID, and browser bundle ID recorded during setup. Use the same test target for the baseline and the end of T1. The account alias records the setup binding. Verify the real account and fixture identity independently when preparing the attempt.

Build with the macOS SDK and run from the repository root. The command requires macOS 14.2 or later and uses existing Screen Recording and Accessibility access. Invoke it while the focused browser window is fully visible on a single display and showing Gmail in its active tab. Run it immediately after T1 and before the next utterance or app interaction.

```sh
xcrun swiftc -swift-version 6 -parse-as-library scripts/capture-write03.swift -o /tmp/capture-write03

mkdir -p "$RUN_ROOT/evidence/snapshots/after-T1"
/tmp/capture-write03 \
  --pid "$TEST_PID" \
  --window-id "$TEST_WINDOW_ID" \
  --bundle-id "$TEST_BROWSER_BUNDLE_ID" \
  --run-id "$RUN_ID" \
  --checkpoint after-T1 \
  --account-alias pilot-mailbox \
  --output-dir "$RUN_ROOT/evidence/snapshots/after-T1/mac-capture"
```

Create the output directory's parent first and leave the `mac-capture` directory for the command to create. For the baseline create `"$RUN_ROOT/evidence/baseline"`, then use `--checkpoint baseline` and `--output-dir "$RUN_ROOT/evidence/baseline/mac-capture"`. The command publishes its private output directory as a unit. Exit 0 means the capture record was written. Check channel statuses in that record before consuming an artifact.

- `mac-capture.json` records the capture ID, run and checkpoint, asserted account alias, selected target, Gmail origin verification, available window bounds in global screen points, and sampling intervals. Each available channel includes its path relative to `mac-capture.json` and SHA-256 digest. A `time_bounded` pair reports the maximum possible sample separation from the two intervals. Pairing uses a two-second upper bound and keeps the earlier screenshot when the AX observation missed it and Gmail scope was verified.
- `screen.png` is the single ScreenCaptureKit target window with child windows, shadows, and the cursor excluded. Before sampling, the command verifies that the focused AX window matches the selected window and has one visible Gmail web area at `https://mail.google.com/mail/`. It checks that the same scope holds after sampling before publishing pixels. The command also checks owner, ordinary window layer, on-screen bounds, and possible occlusion. Any overlapping window above the target with positive alpha makes visibility unknown. Missing scope proof or permissions leaves both channels unknown.
- `screen-tree.json` carries the same capture ID and sampling interval. It contains the native AX path from the matched window through a single visible Gmail web area to an editable text-area candidate, when one is available. Visible-range text requires an editable leaf with supported AX range and bounds attributes. The command omits browser chrome, static thread text, explicit placeholders, and off-screen text. Missing support produces a partial or unknown accessibility channel. Native text remains candidate evidence and can only be cited after verifying its relationship to the visible authored reply.

The command reads local window and accessibility state and writes local artifacts. Use the raw artifacts with the run's actual turn-end event, independent Gmail evidence, and evaluator capture contract when qualifying or sealing `screen.json`. A sampled timestamp bounds observation time. It cannot establish exact change latency or rule out a transient overlay or app change that appeared and disappeared between checks. The implementation uses ScreenCaptureKit's window discovery for the supplied ID. It retains no other window metadata. [Apple's ScreenCaptureKit sample](https://developer.apple.com/documentation/screencapturekit/capturing-screen-content-in-macos) · [Core Graphics window query](https://developer.apple.com/documentation/coregraphics/cgwindowlistcopywindowinfo(_:_:)) · [Apple's bounded AX attribute reads](https://developer.apple.com/documentation/applicationservices/1462060-axuielementcopyattributevalues)
