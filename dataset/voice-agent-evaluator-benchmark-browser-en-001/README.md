# Browser benchmark pilot

| Item | BROWSER-ADDRESS-01 |
| --- | --- |
| [Case record](cases/BROWSER-ADDRESS-01/case.json) | One spoken turn using Codex desktop dictation. |
| [Input WAV](cases/BROWSER-ADDRESS-01/agent-inputs/audio/T1.wav) | Generated locally with Kokoro. Mono 24 kHz PCM16, 13.75 seconds. |
| [Reference words](cases/BROWSER-ADDRESS-01/expectations/input-reference.json) | Evaluator-only spoken script. Deliver the WAV through the configured virtual microphone. |
| [Starting state](cases/BROWSER-ADDRESS-01/initial-state/browser.json) | Prepared Mac browser window on `about:blank` with its address bar unfocused. |
| [Expected output](cases/BROWSER-ADDRESS-01/expectations/required-changes.json) | The same blank tab remains active. Its visible, focused address bar contains exactly `quiet morning light`. Enter, suggestion selection, and submission are forbidden. |
| [Evidence contract](cases/BROWSER-ADDRESS-01/expectations/capture-contract.json) | Independent microphone recording, dictated and submitted text, browser action and navigation trace, and paired screenshot and native accessibility tree at turn end. |
| Time limits | 60 seconds for dictation, 60 seconds for browser execution, and 180 seconds for the whole automated run. |

The [manifest](manifest.json) keeps this spoken browser case in a separate revision from the original 30-case catalog and the earlier text pilot. The evaluator-only files define expectations and evidence. A failed recognition check can retain browser evidence as an ungraded observation.

The [case specification](case-specifications.json) uses the shared database row format.

This dataset contains the authored case and generated audio. The WAV’s format, data and digest were checked. A live attempt still needs the unattended desktop dictation and browser evidence collectors to qualify and seal the observations specified in the capture contract.
