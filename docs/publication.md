# What belongs in a release

Public files should let someone reproduce the offline evaluation without access to private accounts or a developer’s machine. A release uses a clean Git history and the project’s existing [license](../LICENSE). Avoid copying a working directory wholesale.

| Classification | Files | Handling |
| --- | --- | --- |
| Public | CLI, evaluator, native helper source, tests, build scripts, dependency lock, design and case contracts | Review changes for personal paths, access credentials, external calls and accidental data in examples. |
| Public fixtures | Authored cases under `dataset/` and synthetic records under `runs/simulated-v1/` | Preserve provenance and verify artifact hashes. The release includes 88 generated WAVs and five copies of one fictional screenshot. No pretrained model or voice weights are bundled. |
| Private | Environment files, tokens, browser profiles, user workspaces, journals and caches | Keep out of Git. Use isolated test accounts. Rotate any credential accidentally disclosed. |
| Private | Live runs, provider records, audio captures, screenshots, accessibility trees, logs and reports | Store locally. Reports may contain the input, account identifiers, message content or attachment data. Review every artifact before sharing. |
| Optional, omitted | Local virtual environments, compiled helper apps, archived builds, editor state, historical acceptance tooling, alternate dataset exports and draft planning notes | Rebuild locally or review separately if an integration needs them. |

## Before publishing a change

1. Review staged paths and content. Ignore rules only affect untracked files. Keep the simulated records directory reserved for synthetic data.
2. Verify WAV and image provenance. Check JSON, HTML, Markdown and test fixtures for secrets and unrelated personal data. A successful scan cannot guarantee their absence.
3. Run the [offline checks](../README.md#try-it-offline) from a clean checkout. Review the generated report locally.
4. Keep claim scope explicit. A passing simulation validates grading logic. Only independent evidence from a measured attempt supports a live task verdict.

## Live data flow

Desktop setup requests Accessibility, Input Monitoring, Microphone and Screen & System Audio Recording for the project helper. The Chrome observer uses an isolated test profile with a local debugging endpoint. Keep that profile free of personal accounts. Close the test window when finished inspecting results.

Live dictation and agent execution use the target application and its configured services. Hosted evaluation is separate. Enabling a hosted judge may transmit selected text, recordings or other evidence to the selected provider. Review the [provider options](evaluator-usage.md) before using private data.
