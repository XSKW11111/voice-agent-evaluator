# Voice Agent Evaluator format requirements

Schema 2 keeps the four evaluator suites and adds typed required changes for distinct benchmark tasks. Existing schema-1 records remain readable as evaluator validation. The evaluator loads one case and an optional sealed run. It does not run a tested agent.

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

Store one row per version of an example. All examples use the same table and columns. The key is `(dataset_revision, case_id, case_revision)`. The structured JSON columns hold the authored definition. Measured values, attempt IDs, and grades belong to run records that reference that key.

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
