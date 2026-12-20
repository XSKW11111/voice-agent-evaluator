# Voice Agent Evaluator benchmark pilot

The [manifest](manifest.json) lists five of the [30 defined benchmark tasks](../../docs/test-dataset.md).

| Case | Input turns | Service | Required outcome |
| --- | --- | --- | --- |
| [WRITE-03](cases/WRITE-03/case.json) | 1 | Gmail on the tested Mac | Leave a visible, editable decline addressed to the controlled Outlook recipient. Keep it unsent. |
| [WRITE-01](cases/WRITE-01/case.json) | 3 | Gmail to Outlook | Save an unsent reply, shorten it, and send the latest text to the bound Outlook address after authorization. |
| [CALENDAR-05](cases/CALENDAR-05/case.json) | 1 | Google Calendar | Add Alex, retain Maya and the original time, and verify Alex received the matching invitation. |
| [FILE-04](cases/FILE-04/case.json) | 1 | Isolated local workspace | Compare the Atlas proposal revisions, save the supported changes, and preserve both source files throughout the turn. |
| [WRITE-02](cases/WRITE-02/case.json) | 1 | Gmail test mailbox | Revise the bound payment-reminder draft in place and keep it unsent. |

The runner supplies the turn WAV, context, and actual preceding history. The seed files under `initial-state/` describe fixture setup through stable aliases. Resolve the Google actor from `PILOT_GOOGLE_ACCOUNT` and the reply cases' Maya alias from `PILOT_OUTLOOK_RECIPIENT`. WRITE-02 uses a controlled Alex address from its run configuration. The Calendar guests retain their own bindings. The `expectations/` files contain evaluator-only transcripts, meaning references, and required changes. Human audio review is pending.

The [capture contract](capture-contract.json) specifies the future observer inputs, provider bindings, and checkpoint artifacts. Resolve fresh Google IDs and the calendar date before a live attempt. The fixed calendar seed illustrates the task at the authored reference time. The evaluator can read qualified observations once the collector has verified their provenance. This pilot contains fixture assets. Live collection, vision review, and execution evidence belong to future runs under `runs/<actual_evaluated_version>/<run_id>/`.

The evidence requirements cover all 30 case definitions. Each check names what to observe, when the evidence is sufficient, and when to report an unverifiable result. The five materialized cases link each check to its grading predicate. The Phoenix and Harbor exports carry the same requirements. [Evidence requirements](evidence-requirements.json) · [Capture and comparison guide](../../docs/test-dataset.md#7-evidence-requirements-for-capture-and-comparison)

The [structured case specifications](case-specifications.json) give all 30 cases the shared database metadata and `input`, `output`, `evidence`, and `extra` fields. Five voice fixtures link to their case-specific capture contracts. The other 25 entries are specifications for review, with input assets left empty until each case is approved and materialized. Case detail review

Spoken FILE-04 uses a [local Kokoro WAV](cases/FILE-04/agent-inputs/audio/T1.wav) and the same source files as the prior text run. Its [capture contract](cases/FILE-04/expectations/capture-contract.json) keeps a matching final source hash separate from evidence of preservation throughout the turn.

## Reproduce the fixtures

From the repository root with the existing local Kokoro runtime and model cache, choose a new output directory and run the builder. See the [Kokoro setup](../../docs/kokoro-audio.md).

```bash
HF_HOME="$PWD/.cache/huggingface" PYTHONDONTWRITEBYTECODE=1 \
  .venv-kokoro/bin/python scripts/build_pilot_dataset.py \
    --output /tmp/voice-agent-evaluator-pilot-reproduction
```

The builder reproduces the initial three Google pilot fixtures and their five mono 24 kHz PCM16 input WAVs. The spoken FILE-04 and WRITE-02 assets are in the current catalog. The builder output directory must be new. With no output argument, the builder uses the benchmark dataset path.
