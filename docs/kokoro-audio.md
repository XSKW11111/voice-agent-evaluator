# Kokoro audio for legacy validation fixtures

The existing legacy evaluator-validation collection uses local Kokoro speech synthesis. It is not the corrected [30-task Voice Agent Evaluator benchmark](test-dataset.md); these commands do not materialize that benchmark. The 30 cases contain 40 input WAVs and 40 output/progress WAVs: 39 final responses and one research acknowledgement. No recorder or speech API key is required.

## Generate and validate

From the repository root:

```bash
python3 scripts/build_dataset.py
python3 scripts/validate_dataset.py
```

The builder uses `scripts/synthesize_kokoro.py`, which reuses the installed `.venv-kokoro` runtime and local `.cache/huggingface` model snapshot. System Python can copy cached clips; cache misses invoke the Kokoro runtime. Pillow is also needed to render the fictional Discord screenshot. The builder regenerates its owned canonical case/run directories, including event timing, duration metadata, and content seals.

The speech helper can prewarm every distinct utterance without rebuilding app fixtures:

```bash
.venv-kokoro/bin/python scripts/synthesize_kokoro.py --prewarm
```

The model is `hexgrad/Kokoro-82M`, revision `f3ff3571791e39611d31c381e3a41a3af07b4987`, with Kokoro 0.9.4 and voice `af_heart`. All canonical clips are English, mono, 24 kHz PCM16 WAV. Each input turn and output segment records actual frames/duration, file hash, model/voice hashes, and package versions. The speech cache is `/tmp/voice-agent-evaluator-kokoro-audio`; final dataset audio is copied into the repository.

The installed environment can be recreated using the existing lockfile:

```bash
uv venv --python 3.11 .venv-kokoro
uv pip install --python .venv-kokoro/bin/python -r requirements-kokoro.lock
```

## Local files

| Content | Path |
| --- | --- |
| Every example and its file links | `dataset/voice-agent-evaluator-en-001/README.md` |
| One resolved dataset row per example | `dataset/voice-agent-evaluator-en-001/examples.jsonl` |
| Input speech | `dataset/voice-agent-evaluator-en-001/cases/<case_id>/agent-inputs/audio/T<n>.wav` |
| Evaluator-only reference transcript | `dataset/voice-agent-evaluator-en-001/cases/<case_id>/expectations/input-reference.json` |
| Expected text at transcription/assignment boundaries | `dataset/voice-agent-evaluator-en-001/cases/<case_id>/expectations/boundary-contract.json` |
| Actual authored runtime transcript, received text, tools and outputs | `runs/simulated-v1/<case_id>.canonical/evidence/events.jsonl` |
| Simulated output/progress speech | `runs/simulated-v1/<case_id>.canonical/evidence/audio/<segment_id>.wav` |
| Audio metadata, provenance, omissions and content seals | `runs/simulated-v1/<case_id>.canonical/manifest.json` |
| Artifact validation | `reports/dataset-validation/report.json` |

Reference transcripts are authored synthesis scripts, separate from the authored simulated GPT Live transcript events. They are not observations from an ASR model. Runtime transcript/assignment events record the text each component sees, including the deliberate calendar delegation error.

`RETRIEVAL.unverifiable` deliberately has no final output audio or playback evidence. Its declared response text is retained. `RESEARCH.success` final audio is exactly two seconds for its simulated 7000–9000 ms playback interval: FFmpeg changes tempo when needed, then silence pads the end without cutting spoken content.

The separate `scripts/generate_audio_dataset.py` is an earlier standalone four-voice audio exporter with its own manifests and overwrite guard. The canonical dataset and validation commands above use `synthesize_kokoro.py` and its recorded `af_heart` provenance.

## Validation boundary

Artifact validation checks that audio decodes, contains nonzero samples, matches metadata/hashes, covers expected turns, and preserves deliberate omissions. It also checks app-state and execution-evidence consistency. The WAVs have not been reviewed by a human or an audio judge for wording or intelligibility. Full metric gold review and evaluator acceptance remain pending.

Audio duration is measured from generated files. Agent execution, transcription, playback times, and usage remain explicitly simulated. Synthesis runtime is not an agent-latency measurement.

Upstream: [Kokoro library](https://github.com/hexgrad/kokoro), [model](https://huggingface.co/hexgrad/Kokoro-82M), and [voice catalog](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md).
