# Voice Agent Evaluator usage

The evaluator grades live Codex voice attempts. Python 3.9 or later is sufficient. Run from the project root. The [pilot catalog](../dataset/voice-agent-evaluator-benchmark-en-001/README.md) contains five schema-2 cases. See the [desktop setup guide](../scripts/README-browser-address-live.md) for app evidence and session setup.

## Single attempt and batch

Create the parent directory with `mkdir -p reports` before the first example. Use a fresh output name on subsequent runs.

```sh
python3 -B -m voice_evaluator \
  --case dataset/voice-agent-evaluator-benchmark-en-001/cases/CALENDAR-05 \
  --run "$CALENDAR_ATTEMPT_DIR" \
  --suite all \
  --report-dir reports/voice-calendar-evaluation
```

```sh
python3 -B -m voice_evaluator \
  --dataset dataset/voice-agent-evaluator-benchmark-en-001 \
  --runs runs/google-mac-pilot \
  --suite e2e \
  --report-dir reports/voice-batch-evaluation
```

A batch can also use repeated `--case` and `--run` flags in matching order. Dataset-root mode matches eligible Codex attempts to the case catalog. Set `CALENDAR_ATTEMPT_DIR` to the actual attempt directory for the single-case command. The report lists excluded runs as diagnostics.

| Suite | Report sections |
| --- | --- |
| `all` | End-to-end, GPT Live, execution agent and sub-agents |
| `e2e` | User-task completion and end-to-end measures |
| `gpt_live` | GPT Live's received input, delegation, response and invocation |
| `execution_agent` | Execution agent's actual received assignment, local actions and output |
| `subagent` | Local assignment and measures for observed sub-agent invocations |

The destination directory must be new. Its parent must already exist. The evaluator resolves symlinks before checking that the destination is outside the case, run, and protected project directories. It writes `report.html`, `report.json`, and `report.md` there. An evaluation issue is recorded in a completed report. Invalid command arguments or unwritable destinations exit with code 2.

Open `report.html` in a browser to inspect the selected suites. Expand case grades, measurements, and transcriptions to see their evidence. The HTML works offline and includes download links for the adjacent JSON and Markdown files.

Open the [HTML template](../voice_evaluator/templates/report.html) directly for a preview with mock data. The evaluator replaces the preview content when it generates a report.

For end-to-end reports that can include test content, pass `--include-evidence-content`. The case view shows the input, expected outcome, and content of whole text files cited in the findings. Text artifacts above 4,000 characters appear as labeled excerpts. The displayed prompt uses the sealed run recording when available, with a labeled authored reference otherwise. The JSON export includes the same content.

Use the Python API for in-process evaluation.

```python
from voice_evaluator import evaluate, evaluate_many

report = evaluate(case_dir, run_dir, suite="gpt_live")
report = evaluate_many(
    [(case_dir, run_dir)],
    suite="all",
)
```

## Benchmark coverage

Point `--dataset` at a materialized schema-2 benchmark catalog and `--runs` at the directory for the selected attempts. The evaluator matches run manifests to declared tasks and reads the actual evaluated version from each run. An empty run directory produces requested-task coverage and an explicit absence of attempts. It produces no benchmark task grades. A missing task definition or an ambiguous run identity gives a diagnostic.

Use `evaluate(case_dir, None)` for a requested task without an attempt. The public evaluator checks that attempts identify actual Codex version, live origin, and Codex target before scoring. Software regression tests use a separate entry point.

## Compare two saved end-to-end reports

Select the baseline and candidate `report.json` files from benchmark evaluations that used `--suite e2e` or `--suite all`. Choose Codex attempts collected with equivalent input semantics and fixture bindings.

```sh
python3 -B -m voice_evaluator compare \
  --baseline-report "$BASELINE_EVALUATION_DIR/report.json" \
  --candidate-report "$CANDIDATE_EVALUATION_DIR/report.json" \
  --report-dir reports/voice-comparison
```

Open `comparison.html` for the verdicts, expected results, and expandable evidence on each side. `comparison.json` contains the same findings and the SHA-256 digest of each source report. The compare command reads only the two JSON inputs and writes to the new report directory. It runs offline.

Coverage identifies missing, unattempted, ambiguous, and incompatible cases or requirements. A pair requires eligible sealed attempts, matching case and evidence-contract revisions, and the same grading revisions and judge configuration. Findings link to the dataset, case, and run. Evidence-contract identity comes from the dataset's `evidence-requirements.json` when its declared entries match the case checks. Older reports may lack that identity or linkage. Re-evaluate both sealed attempts with the same settings to generate compatible source reports.

The task category tables group pairs by dataset and evaluated versions. Each table uses the same cases for both sides and includes unverifiable grades. A transition to or from an unverifiable grade is an evidence transition. A case with an incompletely paired requirement set stays outside the task category totals, while its compatible requirement pairs remain visible.

Structured observations show selected values such as flags, timestamps, and empty lists. Counts and digests represent other material, such as provider IDs and draft bodies. When the grader recorded only a finding and evidence references, the observed value is shown as unavailable.

## Judge adapters

Omit judge flags to run structured checks and telemetry offline. Criteria requiring semantic judgment or output transcription remain `could_not_be_verified` when no relevant adapter response exists.

### OpenRouter and DeepSeek

Set `OPENROUTER_API_KEY` in the environment. Select `--judge-openrouter` to send the chosen evidence to OpenRouter. The default transcription model is `mistralai/voxtral-mini-transcribe-3-0`. The default text judge is the pinned `deepseek/deepseek-v4.1-flash-1017` model. Set the model flags to change those identities.

```sh
python3 -B -m voice_evaluator \
  --dataset dataset/voice-agent-evaluator-benchmark-en-001 \
  --runs runs/google-mac-pilot \
  --suite e2e \
  --judge-openrouter \
  --report-dir reports/voice-deepseek-evaluation
```

Use `OpenRouterJudge(transcription_model=..., judge_model=...)` with the Python API. The adapter transcribes the supplied output WAV and sends its bound text to the judge. Direct audio intelligibility requires a separate audio-capable adapter. Provider-reported seconds and cost stay separate from token counts and from tested-agent usage.

[OpenRouter transcription guide](https://openrouter.ai/blog/tutorials/transcription-on-openrouter/) · [OpenRouter structured outputs](https://openrouter.ai/docs/guides/features/structured-outputs) · [DeepSeek judge model](https://openrouter.ai/deepseek/deepseek-v4.1-flash-1017)

### OpenAI

Set `OPENAI_API_KEY` in the environment. Select `--judge-openai` to send the audio and selected evidence to OpenAI for this evaluation. The default models are `gpt-transcribe` and `gpt-4.1-mini`. Set each model explicitly when comparison requires a fixed configuration.

```sh
python3 -B -m voice_evaluator \
  --dataset dataset/voice-agent-evaluator-benchmark-en-001 \
  --runs runs/google-mac-pilot \
  --suite all \
  --judge-openai \
  --openai-transcription-model gpt-transcribe \
  --openai-judge-model gpt-4.1-mini \
  --report-dir reports/voice-openai-evaluation
```

Use `OpenAIJudge(transcription_model=..., judge_model=...)` with the Python API. The adapter sends each output WAV to speech-to-text without reference wording. The text judge receives derived text tied to the source WAV digest, selected evidence and rubric items. GPT Live's observed input transcript and authored response events retain their original provenance. The text judge leaves direct audio intelligibility unverified. Provider errors, refusals and invalid judgments become evaluation issues. Judge usage is recorded separately when returned by the API.

[Speech-to-text API guide](https://developers.openai.com/api/docs/guides/speech-to-text) · [Structured outputs API guide](https://developers.openai.com/api/docs/guides/structured-outputs)

### Software regression replay

The private regression entry point supports simulated replay for testing the evaluator. The benchmark CLI accepts measured judges. Use `--export-judge-requests` to inspect projected evidence from an eligible attempt in `judge-requests.json`.

The export has `schema_revision: 1` and a `requests` array. Every request has `request_id`, `owner`, `metric_id`, `scale`, `rubric_revision`, `procedure`, `capability`, `items` and `evidence`. Items have `item_id`, `essential` and reference facts. Evidence has a request-local `id`, a role, a media type, a digest and content. Binary artifact content is base64. Structured and text evidence digests use canonical JSON. The `request_id` is the SHA-256 digest of the canonical JSON request without the ID field. Canonical JSON uses UTF-8, sorted keys, unescaped non-ASCII text, and no separator whitespace. Request IDs therefore change when relevant evidence or rubric content changes.

The replay file is an object with the following fields.

| Key | Value |
| --- | --- |
| `schema_revision` | `1` |
| `adapter_id` | A descriptive nonempty string |
| `capabilities` | A list containing any of `text`, `transcription`, and `audio` |
| `responses` | A map from request digest to a semantic or audio judgment |
| `transcriptions` | A map from request digest to a transcription response |
| `checklists` | A map from request digest to a received-assignment checklist |

A judgment has `category`, `score`, `reason` and `findings`. Each finding contains `item_id`, `finding`, `reason` and `evidence_ids`. The finding is `satisfied`, `unsatisfied` or `unknown`. A conclusive finding cites observed request-local evidence. A failed essential item dominates unknown evidence. An unresolved item otherwise prevents a conclusive grade. When only secondary items fail, a ternary criterion is `partial_pass`.

| Scale | Categories and scores |
| --- | --- |
| Binary | `fail` 0, `pass` 1 |
| Ternary | `fail` 0, `partial_pass` 1, `full_pass` 2 |
| Unknown | `could_not_be_verified` with `null` score |

A transcription response has `text`, `reason` and `evidence_ids` containing the source WAV's ID. Replay judgments and transcriptions have simulated origin. In Python, wrap a judge with `RecordingJudge` and call `report()` to obtain the same request export.

### Local assignment checklists

An assignment may declare its own `requirements`. Otherwise a prose assignment can produce an `assignment_checklist` request with the component's received assignment as its sole evidence. The request uses the `checklist` scale and `text` capability. A replay response has a `reason` and a nonempty `requirements` array. Each requirement has:

- A unique nonempty `requirement_id` and a `description`.
- An `essential_to_assignment` Boolean.
- A `completion_unit_id` for the independently useful deliverable. Related predicates may share one unit. Use null only for an essential guard that has no deliverable. Every checklist needs at least one meaningful unit.
- A `source_quote` that appears verbatim in the supplied assignment and `evidence_ids` containing `E1`.
- An optional `checkpoint`. The default is `local_return`.

After replaying a checklist, export again to obtain the binary local predicate judgments. The evaluator classifies their findings into local completion statuses. Invalid or missing checklists make completion unverifiable. Case-level task predicates and later outcomes are outside the checklist request.


## Report fields

The end-to-end section begins with `task_completion`. Each entry includes its case grade, tri-state required changes, completion units and evidence. Component-only reports contain the selected local section. Local evidence starts with the component's actual received input.

A quality result includes a case grade and the underlying occurrences. The case grade reduces the same criterion in this order from strongest to weakest: fail, unknown, partial pass, and pass. Coverage counts demonstrably unexercised cases separately. Criterion distributions include applicable unknown grades. Cases without a frozen applicability declaration use the documented schema-1 scenario scope. Reported category scores are codes and have no combined average.

Efficiency shows recorded endpoints, availability and provenance. `known` is an exact measurement, `bounded` is an observation-derived upper bound, and `incomplete` retains known subtotals where possible. A present zero represents an observation. An absent measurement has a null value. Multi-turn reports show individual wait times and separate interaction elapsed time including later speech and pauses. Judge usage remains separate from tested-agent usage.

The initial evaluator grades the declared required states and checkpoints. Unrelated app mutations are outside task completion unless the case expresses the relevant user constraint as a required condition.

[Evaluation requirements](evaluation-requirements.md) · [Evaluator design](evaluator-design.md) · [Acceptance contract](evaluator-acceptance.md)
