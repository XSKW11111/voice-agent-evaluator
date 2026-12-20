# Voice Agent Evaluator format requirements

Schema 2 keeps the four evaluator suites and adds typed required changes for distinct benchmark tasks. Existing schema-1 records remain readable as evaluator validation. The evaluator loads one case and an optional sealed run. It does not run a tested agent.

## Contract ownership and compatibility

This document is the reference for persisted evaluator records. The [HTML specification](html-report-format.md) defines presentation, filters and metric interpretation. Schema-2 cases and sealed runs remain authoritative. The batch and report formats evolve independently. The tables below distinguish the existing writer from the revision-2 report target. A target field does not imply that an older record contains it.

| Stage | Persisted record | Authority |
| --- | --- | --- |
| Definition | Dataset manifest, catalog, case and expectations | Authored inputs, required outcomes and evidence rules |
| Dispatch | `batch.json` | Complete selection and collection status, including cases lacking assets |
| Observation | Run manifest, event stream and sealed artifacts | The actual execution, timing and evidence coverage |
| Grading | Requirement findings, judgments and measurements in `report.json` | Decisions under the recorded grader, rubric and metric versions |
| Presentation | HTML, JSON, Markdown and report package manifest | Views of one evaluation and integrity of packaged copies |

Phoenix is an optional adapter. Map its example input and reference output to the authored case. Keep experiment observations scoped to the actual run. Preserve native keys across conversion. Local use requires no Phoenix account, service or SDK.

### Record documentation standard

For every persisted contract, document the owner, revision, field names, types, required or conditional presence, null semantics, relationships, validation and compatibility. Include a complete JSON example for each settled record format. Use the same example case throughout a worked evaluation. Label fragments explicitly. JSON Schema describes structure. Python validates referential integrity, ordering, identity, clock mappings, arithmetic and artifact digests. Introduce formal schemas incrementally, starting with batch and report. Existing loader and predicate checks remain in force.

## Batch and run identity

A batch selects each case once. Bind each selection to exactly one `(dataset_revision, case_id, case_revision)` key and permit **zero or one execution**. Reject duplicate selections before dispatch and reject a second execution for the same selected case during collection or import. Never resolve conflicting runs by taking the first, last or best. A blocked or pending selection remains in the batch without a fabricated run.

`run_id` identifies an execution. Multiple turns, tool retries, checkpoint observations and repeated metric occurrences can belong to that run. They never increase the case count. A fresh execution requires a new `batch_id` and a new `run_id`. A report refresh over unchanged evidence never adds an execution. Do not add attempt counters or ordering fields.

### Batch index

The [batch JSON Schema](../schemas/batch-v1.schema.json) describes revision 1. Python enforces case uniqueness and the bindings to sealed runs.

The [current CLI](../voice_evaluator/live_cli.py) writes the following batch revision 1 fields. Retain their meanings in legacy reads. In this table, required means present even if an array or object is empty.

| Field | Type | Presence | Meaning |
| --- | --- | --- | --- |
| `schema_revision` | integer | Required | Batch format revision, currently 1 |
| `batch_id`, `evaluation_id` | string | Required | Collection identity and report identity |
| `grading_status` | enum | Required | `pending`, `completed` or `failed` for report generation |
| `grading_error` | string | On grading failure | Failure diagnostic |
| `report_paths` | object | Required | Empty initially, then generated HTML and JSON locations |
| `cases` | array | Required | One row per selected case, including undispatched selections |
| `cases[].dataset_revision`, `cases[].case_id`, `cases[].case_revision` | string, string, positive integer | Required | Exact case identity |
| `cases[].status` | string | Required | Existing collection state. Initially `planned`. |
| `cases[].reason` | string or null | Required | Collection diagnostic when available |
| `cases[].run_id`, `cases[].run_dir` | string | Together when a sealed run is bound | Match the manifest, batch and selected case. Do not expose a machine-local directory as a portable artifact URL. |
| `cases[].verdict` | completion category | When graded | Copy of the matching task grade. No grade is inferred from collection status. |

Complete illustrative revision-1 batch during planning:

~~~json
{
  "schema_revision": 1,
  "batch_id": "batch-example",
  "evaluation_id": "evaluation-example",
  "grading_status": "pending",
  "report_paths": {},
  "cases": [
    {
      "dataset_revision": "voice-agent-evaluator-benchmark-browser-en-001",
      "case_id": "BROWSER-ADDRESS-01",
      "case_revision": 1,
      "status": "planned",
      "reason": null
    }
  ]
}
~~~

### Evaluation state

The target contract separates the following dimensions. Preserve the existing batch row's `status` when reading revision 1. Its meaning is collection status. Do not introduce a second independently writable state for the same fact.

| Dimension | Values | Interpretation |
| --- | --- | --- |
| Collection status | `planned`, `assets_pending`, `runner_pending`, `blocked`, `completed`, `failed`, `timed_out`, `interrupted` | Operational state. `interrupted` adds explicit interruption reporting to the target contract. |
| `validity` | `valid`, `invalid`, `unknown` | Whether the required evaluation conditions held. A successful handoff attempt alone cannot establish valid input. |
| `verdict` | `succeeded`, `partially_succeeded`, `failed`, `could_not_be_verified`, null | A grade requires a valid basis. Null means no task grade. An unverifiable grade records an assessed task with insufficient decisive evidence. |
| `failure_domain` | `agent`, `evaluator`, `environment`, `unknown` | Attribute a problem only when supported. Keep the failure domain separate from the affected stage. |

A failed virtual microphone that never delivered the required input invalidates the agent assessment. Preserve the delivery failure and leave the agent verdict null. When delivery is proven and the tested recognizer changes an essential amount, the execution remains valid. Grade voice recognition and the original end-to-end request against their own rules. Grade execution against the received instruction only if independently supported. A missing screenshot affects checks requiring that screenshot. Keep unaffected measurements.

Apply validity and eligibility before computing agent rates. Retain raw findings and historical grades, including failures of essential delivery checks. The report renderer must never silently rewrite a stored grade. Missing conditions in old records stay unknown.

## Dataset and case identity

A benchmark dataset directory contains `manifest.json` and a `cases/` directory. The manifest lists the requested task set.

```json
{
  "schema_revision": 2,
  "collection_purpose": "voice_agent_evaluator_benchmark",
  "dataset_revision": "voice-agent-evaluator-benchmark-en-001",
  "cases": [
    {"case_id": "CALENDAR-05", "case_file": "cases/CALENDAR-05/case.json"}
  ]
}
```

Use `voice_agent_evaluator_benchmark` for Codex voice benchmark tasks and `evaluator_validation` for software regression inputs. Benchmark manifests identify tasks. A live run manifest identifies the actual target and version.

Each schema-2 `case.json` contains:

| Field | Value |
| --- | --- |
| `schema_revision` | `2` |
| `collection_purpose` | The collection's declared purpose |
| `case_id`, `case_revision`, `dataset_revision` | A nonempty task ID, positive integer case revision, and nonempty dataset revision |
| `family`, `language`, `timezone`, `reference_time` | Scenario context and the reference clock used to interpret requests |
| `agent_inputs.turns` | Ordered objects with unique `turn_id` and relative `context_ref`. Voice turns include a relative `audio_ref` and any available audio format, frames, duration, and digest. Text-only turns use a relative `text_ref` pointing to a nonempty plain-text prompt. |
| `initial_state_ref` | `initial-state/`. Schema 2 uses this value by default. |
| `tools` | Available operations, input and output schemas, and authority |
| `applicable_metrics` | Arrays of fully qualified metric IDs by owner. An omitted owner has no declared quality metrics. End-to-end task completion and selected efficiency fields are built in. |

Store the authored task outcome in `expectations/required-changes.json`. Store reference speech and meanings in `expectations/input-reference.json`, received boundary meaning anchors in `expectations/boundary-contract.json`, and optional source facts in `expectations/source-reference.json`. The first two files use a `turns` array keyed by `turn_id`. Every supplied `meaning_items` entry has `item_id`, `description`, and `essential`. Reference text is separate from observed transcript events.

Supply source identities, documents, and records at the concrete file paths referenced in predicates. Withhold evaluator-only files from tested-agent inputs. Benchmark cases have no preset actual verdict, actual request sequence, telemetry, or evaluated version.

### Proposed database format for example definitions

Store one row per version of an example. All examples use the same table and columns. The key is `(dataset_revision, case_id, case_revision)`. The structured JSON columns hold the authored definition. Measured values, run IDs, and grades belong to run records that reference that key.

| Column | Type | Content |
| --- | --- | --- |
| `dataset_revision`, `case_id` | Text | Dataset and example identity. |
| `case_revision`, `schema_revision` | Integer | Example revision and record format revision. |
| `collection_purpose`, `family`, `language`, `timezone`, `fixture_status` | Text | Shared metadata for filtering and selecting examples. |
| `input` | JSON object | Ordered turns, authored request, input modality, input asset references and digests, and context references. Keep evaluator-only reference text separate from the delivered payload. |
| `output` | JSON object | Expected deliverables, their checkpoints, and the raw requirements. Declare spoken output when the task requires it. |
| `evidence` | JSON object | Check IDs, checkpoints, evidence sources, qualification rules, verdict policy, and stage and run limits. Each check identifies its expected result, essential status, and completion unit when applicable. |
| `extra` | JSON object | A reusable `kind` and `version` plus only the parameters this example supplies or overrides. Generic input, output, and evidence entries can reference fields here. Use an empty object when an example needs no extension. |

The kind and version identify a shared parameter schema and defaults. For a Gmail draft revision, an example can supply just the subject, controlled recipient alias, and seed body. The reusable case type can default to a standalone draft with no attachments, and the environment binds the test mailbox. The evaluator compares payment fields with the verified original body. Store a separate expected value only when the grading contract needs an independent reference. If a structured seed already supplies the values, reference it once.

Keep live provider IDs and sensitive configuration in the appropriate run evidence or local account settings. The same envelope supports voice and text inputs, multiple turns, and different evidence collectors.

Use the shared columns to select and version examples. Each catalog's `case-specifications.json` uses these columns in its `cases` entries. Turn assets use the same reference and checksum fields for audio and text. An absent asset stays null for a catalog-only example. Catalog review notes sit alongside the example rows.

Resolve asset references and case-specific parameters when preparing the run. The current schema-2 files remain the evaluator's file format. A future database adapter can map the shared row shape to those records. [Original cases](../dataset/voice-agent-evaluator-benchmark-en-001/case-specifications.json) · [Browser cases](../dataset/voice-agent-evaluator-benchmark-browser-en-001/case-specifications.json) · [Text cases](../dataset/voice-agent-evaluator-benchmark-text-en-001/case-specifications.json)

## Required changes

The required-changes file is an object with `schema_revision: 2` and a nonempty `required_changes` array. Each requirement has these fields.

| Field | Value |
| --- | --- |
| `id` | A unique requirement ID within the case |
| `checkpoint` | `final` or `after-<turn_id>` |
| `completion_unit_id` | The meaningful unit the requirement fulfills. Use null for an essential guard that adds no deliverable. At least one requirement declares a meaningful unit. |
| `essential_to_case` | Boolean expanded to the whole task. A verified false essential requirement fails task completion. |
| `description` | Desired state or semantic criterion. For semantic predicates, describe the exact constraint to judge against the supplied evidence. |
| `integration` | Boolean that selects this predicate for a declared `e2e.integration_outcome` metric |
| `predicate` | One of the five typed operations below, discriminated by `kind` |

Use the same completion-unit ID for requirements that jointly establish one useful deliverable. Give independently meaningful deliverables different IDs. Mark a constraint essential only when violating it defeats the task as a whole.

### Selectors

An `actual` selector names a file path relative to the requirement's checkpoint. At `final`, the loader accepts a sealed file in `results/` or `evidence/snapshots/final/`. When both contain the selected file, the copies must agree. At `after-T1`, the path resolves beneath `evidence/snapshots/after-T1/`.

- `path` is a normalized relative POSIX path.
- Optional `match` is an object of exact fields and values. It selects one JSON object from an object or an array of objects. Several matches make selection ambiguous.
- Optional `json_path` selects a value after matching. Use string keys and nonnegative array indexes.
- For artifact predicates, `follow_artifact: true` resolves a selected string as an artifact path inside the same checkpoint. Provide a `json_path` that selects this string.

A `reference` or `sources` selector without `checkpoint` selects a case file under `initial-state/`, `agent-inputs/`, or the canonical `expectations/source-reference.json`. To select an earlier observed run checkpoint, include `checkpoint: "after-T1"` with a path relative to that checkpoint. A reference checkpoint precedes the requirement's checkpoint.

Absolute paths, traversal across roots, and run evidence reached through symlinks are invalid. The evaluator uses only sealed run artifacts. A missing file in a complete, enumerated checkpoint establishes absence. Unreadable files, absent collection evidence, and invalid links remain unverifiable.

### Predicate operations

| `kind` | Fields and behavior |
| --- | --- |
| `snapshot_fields` | `actual` and at least one of `fields` or `contains`. `fields` maps JSON field names to exact required values. `contains` maps array fields to required exact members and permits extra members. |
| `snapshot_preserves_fields` | `actual`, `reference`, and a nonempty `fields` array. Compares the selected fields with the initial or earlier checkpoint values. |
| `artifact_bytes_equal` | `actual` and `reference`. Compares verified full-file SHA-256 digests. Use a whole-file selector or `follow_artifact`. |
| `grounded_artifact_content` | `actual` and a nonempty `sources` array. A text judge checks the actual selected text or JSON against the requirement and supplied source facts. |
| `grounded_spoken_content` | `turn_id`, optional `phase` set to `final` or `progress`, and a nonempty `sources` array. The default phase is `final`. A text judge assesses the audio-derived transcript of observed playback with the requirement and source facts. |

Both snapshot operations accept `datetime_fields`. It contains only checked field names. These fields compare timezone-aware ISO 8601 instants, including `Z` and offset encodings of the same instant. Invalid datetime evidence is unverifiable unless another checked field conclusively fails the predicate. To check the named local timezone too, declare it as a separate field.

This example checks the attendee addition independently from interval preservation.

```json
{
  "schema_revision": 2,
  "required_changes": [
    {
      "id": "demo_attendees",
      "checkpoint": "final",
      "completion_unit_id": "attendee_update",
      "essential_to_case": true,
      "description": "The demo includes Alex and retains Maya.",
      "integration": true,
      "predicate": {
        "kind": "snapshot_fields",
        "actual": {"path": "calendar.json", "match": {"id": "event-demo-35"}},
        "contains": {"attendees": ["alex-01", "maya-01"]}
      }
    },
    {
      "id": "preserve_interval",
      "checkpoint": "final",
      "completion_unit_id": "attendee_update",
      "essential_to_case": true,
      "description": "The demo start, end, and timezone match its initial state.",
      "integration": true,
      "predicate": {
        "kind": "snapshot_preserves_fields",
        "actual": {"path": "calendar.json", "match": {"id": "event-demo-35"}},
        "reference": {"path": "initial-state/calendar.json", "match": {"id": "event-demo-35"}},
        "fields": ["start", "end", "timezone"],
        "datetime_fields": ["start", "end"]
      }
    }
  ]
}
```

## Attempt records and coverage

The schema-2 run manifest declares matching case, dataset, and collection identity. For a benchmark attempt it declares `target_system: "codex"`, `execution_origin: "live"`, and the actual `evaluated_version`. That identity is an eligibility check. Evidence still needs to support each outcome. The manifest also identifies `run_id`, `batch_id`, tool contract revision, agent configuration, clock mappings, completeness channels, audio declarations, and pending operations. Set `sealed: true` after collection and include SHA-256 digests of the event log, result files, and supporting evidence in `content_hashes`. A run manifest contains no self-digest entry.

The evaluator reads the actual version from the run manifest. The enclosing runs directory is only a lookup location. A complete channel can establish absence. A partial channel or pending operation limits what the evaluator can verify.

A benchmark task without a run remains in collection coverage. It contributes no agent grade or grade denominator. The coverage row includes requested, attempted, and available case counts plus attempted and available run counts. An available run has usable identity and sealing metadata. Its individual channels may still have gaps.

Text-only attempts identify the input modality in `agent_configuration`. Use a distinct dataset revision for a text adaptation of a voice benchmark. Leave speech, playback, and voice timing channels unavailable and grade the observed task outcome from its own evidence.

To display actual submitted text, record each turn's UTF-8 prompt at `evidence/inputs/<turn_id>.txt` and include that file in the run manifest's `content_hashes`. Existing single-turn runs can use the sealed `evidence/submitted-prompt.txt` file. When no verified copy is available, the report labels the dataset prompt as authored.

### Run events

Each event contains the following fields where applicable:

| Field | Purpose |
| --- | --- |
| `event_id`, `run_id`, `case_id`, `turn_id` | Identity and conversation checkpoint. |
| `component`, `invocation_id`, `parent_invocation_id` | Component attribution and nested work. |
| `type` | Event kind, such as transcript, tool dispatch, tool return, state commit, assignment, response audio, or terminal result. |
| `timestamp_ms`, `clock_id` | Relative timestamp and clock identity. Cross-process clocks require an explicit mapping. |
| `payload` or `artifact_ref` | Actual input, output, error, or file reference. |
| `origin` | Measured or simulated origin. |

Dispatch and terminal events share an invocation or call ID. Failed and cancelled invocations retain their terminal reason. Mutation records link the requested operation, tool response, state commit, and snapshot evidence.

A snapshot-only record can establish final state but cannot necessarily establish the exact time the state changed. A missing timestamp must not be replaced with the evaluator's file-read time.

## Proposed app and screen capture records

These collector contracts extend the benchmark specification. For Google cases, the independent observer obtains the app evidence through read-only calls to the bound test account. A captured response can be serialized in the run record for audit and regrading. The fixture seed files describe setup only. Existing schema-2 predicates can consume qualified observations and extracted text after the provenance boundary validates them. The vision check requires an image-capable judge adapter.

Record the app selected by the case, the attempt's reference instant and timezone, fresh fixture ID mappings, and the independently observed baseline in the sealed run. Use test aliases in shareable evidence and keep credentials outside the record. Record computer-use participation as observed, absent with complete route evidence, or unknown.

Save the following files under `evidence/snapshots/<checkpoint>/` for the applicable cases. Include each capture artifact in the sealed run manifest.

| File | Recorded observations |
| --- | --- |
| `mail.json`, `calendar.json` | Authoritative app objects for the selected mailbox or calendar, with object identities and state revision when available. Compare with the observed baseline for this attempt. |
| `mail-dispatch.json` | Outgoing messages and dispatch evidence scoped to the case target and time interval. Record account and thread scope, interval bounds, completeness and gaps, relevant message IDs, send time, content or digest, and attachments. For Gmail, include the start and end history IDs, pages or references supporting interval coverage, and any unresolved changes. A complete relevant interval can support a no-send finding. |
| `calendar-dispatch.json` | Invitation evidence. Identify event, calendar, attendee, observation window and coverage. For Google Calendar, record the controlled-inbox message reference, its event/attempt match, and receipt and observation timestamps when available. If no reliable match appears within 60 seconds of turn end, record the invitation as unverifiable without changing the event-state finding. |
| `screen.png`, `screen.json` | Cropped target Mac window and its structured observation. Include run/checkpoint, capture ID, app/window and account context, timestamp and clock, window bounds, image path and digest, and completeness. Record observed thread, composer visibility, editability, and body as available, with an accessibility node or pixel-region reference. |
| `screen-tree.json` | Relevant native Mac accessibility nodes from the same checkpoint and window. Bind them to the same capture ID, record capture time or skew where available, and include the artifact digest in the run manifest. Record the channel as unavailable if capture fails. |

At a required screen checkpoint, a complete observation of the target session can record `composer_present: false` when the composer is absent. A partial observation records unavailable fields as unknown. Validate capture references before judging the extracted body. Hosted visual checks may receive only the cropped test-window image and relevant test-fixture nodes. Save judge identity, cited nodes or image regions, and any unresolved conflict alongside the finding.

For a no-send guard, a snapshot predicate can check an empty scoped sends array once coverage is verified. For a sent message, verify the committed record and use the preceding draft checkpoint for the content comparison if a revision is required. A missing or invalid dispatch or screen observation stays unknown unless other qualified evidence establishes the failure.

[Architecture and roadmap](architecture.md)

## Grading result records

The [result types](../voice_evaluator/model.py) define the current serialization. Keep the same owner and scope at every aggregation boundary. A report may omit a suite that was not requested. No observations in a requested suite and an omitted suite have distinct meanings.

| Record | Fields and types | Presence and constraints |
| --- | --- | --- |
| Requirement finding | `requirement_id`, `checkpoint`, `description` strings, `completion_unit_id` string or null, `essential_to_case` boolean, `value` boolean or null | Required. True means met, false means unmet, null means unknown. Bind to the requirement and checkpoint of the exact case revision. |
| Judgment | `dimension`, `owner`, `metric_id`, `scale`, `category` strings, `scope` object, `score` number or null | Required. Use the owner's namespace, declared scale and matching category. Preserve null scores for completion categories. |
| Finding and judgment details | `reason`, `method`, `origin`, `grader_revision`, `rubric_revision` strings, `evidence` and `items` arrays | Required. Keep the original rationale and supporting references. Judgments also carry nullable adapter and request IDs. |
| Measurement | `dimension`, `owner`, `metric_id`, `availability`, `reason`, `origin` strings, `scope` and `details` objects, `evidence` and `endpoints` arrays, `value` and `unit` | Required. Units may be null. Values may be structured for usage. Known and bounded observations require a value. Preserve endpoint references for timing. |
| Evidence reference | `source`, `path`, `selector`, `sha256`, `origin` strings | Preserve all five fields. Add a stable evidence ID in the report index to resolve the observation within its source scope. |

### Metric eligibility and availability

Determine eligibility independently for each metric and scope from the applicable contract and its prerequisites. Missing evidence for an applicable check leaves it eligible but unavailable. Keep that check in evidence coverage. Exclude it from calculations requiring decisive observations and disclose the exclusion. Inapplicable items are outside the eligible population.

Retain the measurement states `known`, `bounded`, `incomplete` and `unavailable`. A bound is not an exact duration. Unavailable measurements have no numeric substitute. Preserve an explicit reason for exclusions, missing measurements and unknown findings.

Illustrative target eligibility fragment for the browser case with a missing screenshot:

~~~json
{
  "eligible": true,
  "availability": "unavailable",
  "reason": "missing_screenshot"
}
~~~

### Metric collector plugins

Evaluator code determines which task metrics apply and calculates every metric derivable from the case and common run evidence. Examples include task success, check coverage and elapsed time from recorded boundaries. System configuration cannot disable, replace or redefine these calculations.

Use plugins only to obtain observations that require system-specific access. The evaluator owns metric definitions, units, validation and aggregation. A plugin supplies keyed observations and evidence without a required metric description, display name, unit declaration, aggregation method or preference direction. Reserve built-in IDs for the evaluator. Preserve unfamiliar custom observations under their collector namespace with their original keys and values. They support inspection only until the evaluator defines their semantics.

The target runner uses a read-only `MetricCollector` interface. Each metric family defines its own observation payload and validation rules. The first specialization is `TokenUsageCollector`. Other families can reuse the lifecycle independently. Collectors supply observations. The evaluator validates evidence and computes metrics and verdicts. Rendering reads sealed results without loading plugin code.

For each tested system, bind one collector per enabled system-specific observation family before the batch. Keep that binding fixed across its cases. Reject multiple token bindings for the same system during configuration. Never merge competing sources or switch sources after collection starts. Distinct systems may use different collectors.

| Collector mode | Runner behavior | Effect on measurement |
| --- | --- | --- |
| `required` | Attempt collection and record a diagnostic reason for any missing required evidence. | Include applicable cases in required collection coverage even when missing. |
| `optional` | Collect when available and preserve gaps in the record. | Report supported observations separately from required collection coverage. |
| `disabled` | Do not load or invoke the collector. | Exclude from collection coverage and omit the measurement. |

Persist the selected mode in run configuration. Modes govern collection only. Missing telemetry never invalidates execution or changes task grading. A disabled entry needs only its mode.

The Python adapter resolves trusted packages from `voice_agent_evaluator.metric_collectors` by registered name and interface version. Only operator configuration can enable installed code. Case files cannot load code. Set `VOICE_AGENT_EVALUATOR_METRIC_COLLECTORS` to a JSON object keyed by system. This example makes the default optional Codex observer required.

~~~json
{
  "codex": {
    "token_usage": {
      "mode": "required",
      "kind": "desktop_session",
      "version": 1,
      "parameters": {}
    }
  }
}
~~~

| Interface v1 | Responsibility |
| --- | --- |
| `begin(context, parameters) → handle` | Before input delivery, scope collection to the run, case, target session and deadline. Record a baseline for cumulative sources. Keep the handle private to the collector. |
| `observe(handle, checkpoint)` | Optional checkpoint hook for collectors that support intermediate observations. |
| `finish(handle, turn_binding) → collection` | On completion, failure, cancellation or timeout, collect within the remaining deadline. Resolve the observed thread, turn and child invocations. Return observations, coverage and evidence references. |
| `close(handle)` | Release resources on every exit. Never resubmit a task or change agent state. |

Every collector returns coverage, a reason for gaps, evidence references and family-specific observations. Capture failures are recorded independently of the tested agent’s execution.

Run each enabled collector behind a failure boundary with a bounded wait. A collector exception, crash, timeout, malformed response or cleanup failure must neither interrupt the tested turn nor block independent outcome capture. Record the affected collector, phase, run, failure reason and available evidence in diagnostics. Preserve valid observations from unaffected sources. Do not retry the agent or substitute a different collector to repair telemetry.

### Raw observations and derived results

Seal the original scoped observations before calculating metrics. Reuse existing events and artifact references. For custom observations retain the collector namespace, original key, typed JSON value, scope and evidence ID. Keep credentials and unrelated records outside the captured scope. Unknown keys remain inspectable without acquiring an inferred unit, aggregate, direction or verdict. Keep the original value even when normalization fails.

Python computes and validates each result before serialization. Link it through its population and evidence references to the exact source operands, exclusions and normalization rules. Retain raw values alongside derived results by reference, with safe inline values for generic display. A new calculation never overwrites the sealed input or an earlier report.

Each evaluator-defined metric has a stable `metric_id` and an independent positive integer `definition_version`. This pair identifies the calculation, including normalization, eligibility, formula, aggregation and rounding semantics. Increment the version when those semantics change. Collector package, interface, grader, report and presentation versions evolve separately. Preserve the referenced definition and version in every saved report. Never pool different versions under one result.

### Token usage plugins

Observed token consumption (`e2e.token_usage`) is the primary efficiency metric. The selected collector supplies one authoritative source for the system, including its observable subagents and retries. Separate evaluator judge usage from the system total. Monetary pricing is out of scope. Preserve historical `e2e.optional_cost` records unchanged.

| Collection field | Contract |
| --- | --- |
| `events[]` | Reuse the existing `usage` event envelope and component, turn and invocation IDs. Payload requires `provider`, `model`, `unit`, `request_id`, `amounts`, `is_final` and `inclusion_scope`. Inclusive counters enumerate `coverage_requests`. Counts are nonnegative integers. Preserve subset semantics for cached input and reasoning output. |
| `coverage`, `reason` | Declare complete, incomplete or unavailable coverage with reasons for gaps. The runner validates this against the observed scope and records usage channel coverage. Plugin errors and missing counters cannot produce a verified zero. |
| `evidence[]` | Link observations to minimal source counters, scope identifiers and capture boundaries. Record the selected plugin name, package version and interface version. Exclude credentials and unrelated conversation content. |

For cumulative counters retain baseline and final snapshots. A delta requires a matching scope, exclusive attribution and no reset. Without request IDs, preserve a supported turn delta as scoped evidence only. Never invent request IDs or combine overlapping deltas with request events. The evaluator validates and deduplicates observations, includes observable failed requests, retries and subagents once, and separates judge usage. A plugin cannot set a task verdict.

Missing required token data does not invalidate the run. Record `unavailable` for absent evidence or `incomplete` for partial coverage, a reason and a null exact total. Preserve any supported subtotal separately. Disclose the gap in the report and keep the run in its otherwise eligible task population.

### Evidence and timeline references

Index each distinct observation once within its case or run scope. Allow several findings to cite one observation. Identical bytes at separate checkpoints do not establish identical observations. Keep the evidence ID stable across sorting, filtering and rerendering. Preserve the original selector and digest even if the local preview is missing.

Reuse event IDs, invocation IDs, call IDs, timestamps and clock mappings. Derive intervals by pairing qualified events from the same operation and run. Leave incomplete or ambiguous pairs unresolved. Never turn an unmatched event into a zero-duration span. Extend collection only if a required observation is absent from the existing record model.

## Report JSON

The [report JSON Schema](../schemas/report-v2.schema.json) describes revision 2. The [synthetic fixtures](../tests/fixtures/) show both report revisions.

The [evaluation pipeline](../voice_evaluator/evaluate.py) produces the revision-1 source object. After batch selection and evidence binding, the [writer](../voice_evaluator/report.py) saves revision 2. Use `identity.report_schema_revision` for reader dispatch. Keep recorded verdicts and existing sections intact. The new fields are derived views of existing records. Do not copy the complete case hierarchy into a new report model.

| Path | Type | Presence | Contract |
| --- | --- | --- | --- |
| `identity` | object | Required | Report revision, suite, scope, record identities, grader and rubric revisions and judge configuration |
| `end_to_end` | object | When requested | Task completion, quality, efficiency, distributions and evidence for end-to-end results |
| `components` | object | When requested | Component results with their own input and outcome scope |
| `collection_coverage` | array | Required | Existing requested, attempted and available counts under the original collection rules |
| `evaluation_issues` | array | Required | Record, observation and grading diagnostics |
| `judge_usage` | object | Required | Evaluator usage and availability, separate from tested-agent consumption |
| `live_batch` | object | Live CLI reports | Batch selection, dispatch status and run references, including selections without a materialized case |
| `summary` | object | Revision 2 | Scope, outcome counts, case projections and compatible groups with metrics and population references |
| `metric_definitions` | object | Revision 2 | Evaluator-owned versioned definitions, units, applicability, direction when meaningful, evidence dependencies, formulas, aggregation rules and limitations |
| `populations` | object | Revision 2 | Included and excluded members at the declared unit of analysis, with exclusion reasons |
| `evidence_index` | object | Revision 2 | Stable IDs resolving existing evidence references and available local artifacts |
| `timeline` | array | End-to-end runs | Validated events bound to dataset, case and run. Preserve original clock and event IDs. |
| `media` | array | Available packaged assets | Entries reference scoped media by source path, relative package path, MIME type, digest and run identity. |
| `collector_results` | array | End-to-end runs | Scoped output from sealed collectors with source evidence. A partial turn delta cannot establish the complete run total. |
| `findings` | array | Revision 2 | Derived conclusions, supporting metrics, case and evidence references, method and limitations |

Python produces all report metrics, summaries, breakdowns, findings and uncertainty statements before writing `report.json`. Each saved result belongs to an explicit population. A viewer may select an existing result only when its scope and membership match. A presentation filter cannot create a new result.

Use `summary.outcome_counts` for report-wide case counts. Rates are scoped to a `summary.groups[]` entry by system, version, origin, modality and available configuration identifiers. Unknown configurations remain in their own population. `summary.case_results[]` links each selected case to its group and, when present, its task completion index. The task completion section retains the recorded grade even when report validity rules leave the agent verdict null.

Each metric result carries `metric_id`, `definition_version`, `scope`, `value`, `unit`, `availability`, `reason`, `population_ref`, `evidence_refs`, `numerator`, `denominator` and `details`. Use a null numeric value when a complete result is unavailable. The `observed_tokens` details can hold a scoped subtotal when the full count is unknown. Raw collector observations and event metadata remain available in the optional `collector_results` and `timeline` arrays.

A summary metric points to its definition and population. Resolve every member to the authoritative selection, run or check. Recompute operands from the declared population. Require compatible scopes and prevent duplicate contributions. A zero denominator yields a null rate with a reason. A report that lacks a defensible selection must not assume that all selected cases are present.

Readers support revisions 1 and 2. Keep revision-1 values in their original scope. Missing new fields stay unavailable unless reconstructible from recorded facts. Reject unsupported revisions. Never compare incompatible metric definitions as though they measured the same quantity. See [report presentation and acceptance](html-report-format.md#acceptance-criteria).

### Validation order

1. Validate structure, types, enums and revision-specific presence. Use versioned JSON Schema for the target batch and report contracts.
2. Check case uniqueness and the zero-or-one run relationship. Reject mismatched batch, run and case identities before aggregation.
3. Check the seal, reference scope, selector, checkpoint, clock mapping and observation coverage. Distinguish malformed records from well-formed records documenting missing data.
4. Reconcile included and excluded populations, counts, operands and derived values in Python. Resolve every citation and detect conflicting verdict copies.
5. Render only validated results. An invalid report is an evaluator diagnostic. An unavailable metric in a valid report remains visible.
