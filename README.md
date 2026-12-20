# Voice Agent Evaluator

Did a voice agent do what you asked? Voice Agent Evaluator separates what the agent heard, what it submitted, and what changed in the target app. It grades each requirement against recorded evidence and marks gaps as unverifiable.

For example, a browser can show `quiet morning light` and still fail a request to leave the text unsubmitted. The evaluator checks the editable value and focus, captures the window at turn end, and looks for Enter and navigation during the turn. A final screenshot alone cannot settle all of those questions.

## Try it offline

Run from the repository root with Python 3.9 or later. The following commands use the standard library and bundled synthetic fixtures. They need no accounts, Mac permissions, API keys, or model downloads.

```sh
python3 -m unittest discover -s tests
python3 scripts/validate_dataset.py
python3 -m voice_evaluator.demo
```

Open the HTML report in the printed directory. The demo grades two simulated attempts at attaching the latest proposal. One has a verified attachment and send. In the other, the final mailbox contains no matching sent message. Metrics that require a model remain unverified offline. No email is sent.

## Read a report

Open `report.html` locally. Summary shows full success among cases with decisive evidence. Check the number of executed and verified cases before interpreting that percentage. Choose **All cases** to search the batch and inspect a check. A single case opens on its result. The viewer works offline. Keep the folder together for audio and screenshots.

Python writes [revision 2](docs/evaluator-record-schema.md#report-json) to `report.json`, embeds the same data in HTML and writes a Markdown summary. The package manifest records file lengths and SHA-256 digests. Inspect changes with `voice_evaluator.report_package.verify_package(path)`. An empty result means the listed files match the manifest. Preserve the original run seal separately.

The [collector runtime](docs/architecture.md) reads scoped Codex journal counters by default during browser evaluation. A thread delta contributes an observed subtotal. Missing or partial counters cannot establish a complete token total. Collector failures leave task outcomes intact. See the [report specification](docs/html-report-format.md) for definitions and presentation rules.

## What works today

| Capability | Status |
| --- | --- |
| Offline grading | Four suites, evidence references, and HTML, JSON and Markdown reports. Thirty simulated attempts test the grader. |
| Spoken catalog | [30 original tasks](dataset/voice-agent-evaluator-benchmark-en-001/case-specifications.json) plus [one browser task](dataset/voice-agent-evaluator-benchmark-browser-en-001/cases/BROWSER-ADDRESS-01/case.json). Six have prepared audio and case data. |
| Live desktop | One experimental runner for Codex dictation and a prepared Chrome window on macOS. End-to-end qualification is pending. |
| Other apps | Read-only Google observer components exist. Five prepared file, Gmail and Calendar cases still need integrated runners. |

## Run a live case on macOS

Use an isolated test account with Codex desktop, Chrome, BlackHole 2ch, Node.js 22 or later and Swift command-line tools. Grant the project’s Live Helper Accessibility, Input Monitoring, Microphone and Screen & System Audio Recording access. Leave Terminal permissions off. The helper controls the desktop, records the virtual microphone and captures a designated window. The tested agent can act on the machine. Keep unrelated accounts and sensitive windows out of the test session.

```sh
./voice-agent-evaluator setup codex-desktop
./voice-agent-evaluator eval BROWSER-ADDRESS-01.json
```

The CLI resolves filenames under `tests/cases/`. Use `eval --all` to select the spoken catalog. Cases without a runner or prerequisites are reported separately. Each dispatch writes a timestamped log under `docs/run-logs/`, a batch under `runs/` and reports under `reports/`. These outputs may contain private data.

Hosted judging is opt-in and may send selected evidence to the configured provider. Review the data before enabling it.

## Documentation

- [Architecture, progress and roadmap](docs/architecture.md)
- [Input, output and evidence format requirements](docs/evaluator-record-schema.md)
- [License](LICENSE)
