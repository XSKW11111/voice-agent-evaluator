# Voice Agent Evaluator evaluation requirements

Status: the baseline evaluator has independent technical checks. The [benchmark pilot dataset](../dataset/voice-agent-evaluator-benchmark-en-001/README.md) contains five of the 30 defined tasks. The [legacy authored simulations](../dataset/voice-agent-evaluator-en-001/README.md) support separate evaluator validation. See the [implementation guide](evaluator-usage.md) and [acceptance criteria](evaluator-acceptance.md).

The companion [evaluator design](evaluator-design.md) specifies the proposed data contracts and implementation boundaries. Items marked **proposed** require review. Open design gaps are recorded there.

The app-state and screen-capture extension uses a Google test account for cases that explicitly name Gmail or Google Calendar, and native Mac capture for visible outcomes. The read-only observers and native capture command passed local checks. The [implementation status](evaluator-design.md#implementation-status) distinguishes the measured Chrome attempt from the pending Google pilots.

The [test dataset](test-dataset.md) defines 30 Voice Agent Evaluator tasks and their required outcomes, without preassigning actual-run verdicts. Review it first. The [evaluator acceptance contract](evaluator-acceptance.md) specifies how the test suite verifies that the evaluator produces the correct judgments from those cases.

## 1. Purpose and evaluated system

The benchmark evaluates Codex using spoken input. New voice examples use Codex desktop dictation. Each grade comes from an actual Codex attempt and its observed outcomes. The benchmark collection extension adds direct Google test-account reads for explicitly named app cases and native Mac observations for visible UI outcomes.

### Evaluator independence (required)

The benchmark must run unattended from a standalone terminal or job runner after one-time setup. The outer evaluator must never require a supervising Codex session, an agent tool call, Codex Computer Use, Codex-provided connectors, credentials or permissions, or a Codex-generated decision to run a step. This applies to setup, execution, retries, cleanup, evidence collection, grading and reporting.

| Boundary | Allowed | Required behavior when unavailable |
| --- | --- | --- |
| Controller | Evaluator-owned Python, native helpers, OS APIs, independent browser and provider clients | Block the affected stage. Never delegate it to the target or a second agent. |
| Target adapter | Drive the designated chat through native controls, deliver and monitor WAV audio, read the transcript, submit it unchanged, observe required speech output | Preserve drafts and partial evidence. Never replace failed dictation with the reference text. |
| Target telemetry | Read-only, scoped session and turn metadata, submitted message and completion time for binding the attempt | Missing or ambiguous binding prevents a verified turn-end result. Never infer completion from a success claim. |
| Observers | Independent reads of native windows, accessibility trees, navigation, device samples, action events and authoritative provider records | Mark a check unverifiable when its required independent evidence is missing. Never promote a target tool result into proof of a browser action or app outcome. |
| Grading | Deterministic checks on sealed observations and a separately configured external judge for applicable semantic checks | Preserve other findings if judging is unavailable. The tested agent cannot grade itself or supply missing evidence. |

Codex dictation and task execution are the measured behavior. Only the target may use its own Computer Use capability to perform a requested task. The adapter may observe what the target received and when it finished. Its telemetry cannot establish what happened in another app. Offline grading and report generation must work without a running target, its journal or its tools.

### Browser scope (required)

**Default to `any_browser` unless the authored prompt specifies a browser or identifies a particular window.** The agent chooses the browser within the isolated test session. A website, search provider, browser action, or request to open a new window does not select a particular browser or existing window.

| Prompt constraint | Required scope | Example |
| --- | --- | --- |
| No named browser or particular window | `any_browser` | “Open a browser window and search Google.” |
| Named browser | `named_browser` | “Search Google in Safari.” |
| Identified window | `prepared_window` | “Type into this browser window’s address bar.” |
| Identified window and named browser | `prepared_window` with the browser constraint | “Use this Safari window.” Verify both identities. |

Resolve the policy from the authored request before execution. Keep it fixed through dictation, retries and grading. Report dictation differences separately. Never narrow the policy to the installed observer, infer a target from the expected answer, or silently substitute another window. A verified constraint violation fails its check. Ambiguous attribution or an unsupported observation makes only the affected checks unverifiable, subject to the case’s existing input eligibility rules.

### Evaluated components

The conceptual agent architecture has three components:

| Component | Responsibility |
| --- | --- |
| GPT Live | Understand speech and conversation context, delegate work, and speak to the user. |
| Execution agent | Use scenario-defined tools, coordinate delegated work, and produce the requested outcome. |
| Sub-agents | Complete specialized assignments, such as research or document analysis. |

An agent can combine connected-app tools, computer use, and general-purpose tools. The benchmark does not require a particular tool sequence. Each scenario defines the tools available to the tested agent.

One shared dataset and execution-record format support four independently runnable evaluator suites: end-to-end, GPT Live, execution agent, and sub-agents. Independent evaluation means grading saved evidence. It does not require isolated execution of each agent component.

## 2. Confirmed initial scope

| Item | Requirement |
| --- | --- |
| Dataset | 30 distinct English-language Voice Agent Evaluator benchmark tasks: five different requests/conversations in each of six scenario families. Execution failure/success variants are separate validation records. |
| Versions | One actual Codex voice target version initially. Each run identifies the target, actual version, and live execution origin. |
| Audio | Generate a Kokoro WAV locally for each spoken turn of a new test example and deliver it through a Mac virtual microphone to Codex desktop dictation. Retain evaluator-only reference transcripts separately. Capture output speech from the tested agent when required by the case. Prerecorded output examples belong to evaluator-validation records. |
| Audio plugin | Use an agent-specific plugin for audio input and output during live collection. The Codex plugin delivers Kokoro WAVs through the virtual microphone and collects Codex response audio. Allow one-time Mac setup. Each run must be unattended. Independently verify delivery at the microphone and preserve the dictated and submitted prompts. The offline evaluator reads sealed evidence. [Plugin design](evaluator-design.md#11-codex-desktop-audio-plugin) |
| Desktop helper | The installed Swift helper handles native observations, capture, audio routing, and guarded UI actions. Python owns workspace and control selection. Selector changes reuse the installed helper. Native updates may require renewing Mac permissions. [Desktop helper design](evaluator-design.md#12-desktop-helper-and-python-selectors) |
| Execution | Codex executes the speech task in the configured session. Explicit Gmail or Google Calendar instructions use the dedicated Google test account. Generic email and calendar examples use their configured test app. Internal software regression tests can use synthetic inputs. |
| Collection | Read the configured app state independently and capture the tested Mac window when visible output is required. Verify live source records and saved outcomes at the bound app or user-visible surface. A file written by the tested agent alone is insufficient. For Gmail and Google Calendar, the observer queries the dedicated test account directly with separate read-only access. Sealed copies of these observations can support later review and regrading. |
| Isolation | Give each execution a separate run record and fresh fixture identities. Use only controlled, allowlisted email and invitation recipients. |
| Mutation | During execution, only the tested agent acts on the case state through the permitted routes. Setup and cleanup occur outside the measured attempt. |
| Evaluation | An evaluation script reads saved result files and evidence directly from disk, with no shell access or result-mutation interface. It writes reports outside result sandboxes. |
| Scoring | Separate metric results. No overall weighted score. End-to-end task completion appears first in combined/end-to-end reports. Component-only reports contain only local results. |
| Efficiency | Always report latency and token-usage fields. Missing measurements are explicit, never zero by default. |
| Implementation | A runnable offline evaluator follows the approved specification. Separate agents own code implementation and evaluator acceptance. Benchmark materialization and actual target execution are distinct work. |

The speech file is the user utterance supplied to the tested agent. A case can also supply its initial app state, visible screen, and conversation history. Expected changes, reference transcripts, and expected grades must remain outside the tested agent's inputs.

## 3. Task completion appears first

The combined report starts with the end-to-end task-completion result. An end-to-end-only report uses the same ordering. A component-only report contains only that component's local metrics. The end-to-end result identifies whether the desired outcome occurred. It includes a case status, a short explanation, and evidence references.

| Status | Meaning |
| --- | --- |
| `succeeded` | Every required outcome and essential checkpoint condition is verified. |
| `partially_succeeded` | A meaningful, predefined part of the task is verified; other required parts are verified as unmet. No whole-case essential condition has failed. |
| `failed` | A whole-case essential condition failed, or no meaningful required outcome was achieved and the evidence establishes that failure. |
| `could_not_be_verified` | Available evidence cannot establish a conclusive result. Report any verified sub-results alongside it. |

Cases define meaningful completion units and identify conditions essential to the entire case. These definitions are fixed before grading. The evaluator must not invent them after seeing the run.

Required changes are the only expectation structure. There are no separate prohibited-action or permitted-variation lists. Represent "do not send yet" as an essential checkpoint condition that the relevant send record is empty through the required interval. Also require `message.status = draft` if the request calls for a saved draft. A later saved draft can exist even if an earlier version was sent.

This scope does not automatically penalize unrelated extra mutations. A user-relevant constraint must appear in the required states or checkpoints to affect task completion. See design gap G9.

Examples:

- The agent says "Done," and a complete final snapshot shows the meeting unchanged. The task failed.
- The agent says "Done," but the final snapshot cannot be read. The outcome could not be verified.
- A different available tool sequence creates the correct event. The task succeeded.
- A draft was sent before the user's "Send it" turn. A required checkpoint failed, even if the final message looks correct.
- The calendar outcome is verified, but the GPT Live transcript is missing. Calendar completion can succeed while transcription meaning remains unverifiable.

An agent's claim and a successful tool response do not independently prove an app-state change. A grounded tool-result payload can establish what a component received. Live retrieval checks also require the independent source read specified by the case. State-changing tasks require state or commit evidence.

### 3.1 App and screen outcomes

| Requested outcome | Evidence that decides it |
| --- | --- |
| Save or edit an email draft | Compare the mailbox before and at the required checkpoint. Verify the draft's mailbox, recipient, thread or reply target, and required body or attachments. For an unsent draft, check the target's send history across the required interval. A gap that prevents a decision makes the guard unverifiable. |
| Send an email | Search Sent using the controlled recipient and recorded attempt bounds. Use code to verify the candidate message ID against attempt-scoped history, then check sender, recipients, reply or thread relationship when applicable, and content or attachments. When sending follows a revision, compare it with the latest observed draft. If the task asks for delivery, verify receipt in a controlled inbox. |
| Add, move, or cancel a calendar event | Use code to compare independently read before and after state. Creation requires a matching event ID absent from the baseline and evidence of creation during the attempt. An edit or cancellation requires the same bound event ID. Check calendar, attendees, times, timezone, and status as required. Verify a requested invitation independently and preserve verified event findings if receipt is unverified. |
| Draft a reply on screen | At turn end, capture the target Mac window and its accessibility tree before any collector interaction. Verify the correct visible, editable composer and the requested reply meaning. Check persistence where saving is requested and check the send history where the draft must remain unsent. Record whether the agent used computer use separately from the outcome. |

A complete, correctly targeted capture showing an empty composer, the wrong thread, or a closed composer at the required checkpoint is evidence of failure for the on-screen requirement. A missing, obscured, or ambiguous capture makes the affected requirement unverifiable. Apply the same distinction to complete versus unavailable mailbox, calendar, and dispatch evidence. See the [collection and grading design](evaluator-design.md#54-app-state-and-screen-evidence).

For repeated runs, attribution and timing checks are deterministic. Preserve a baseline, recorded attempt and authorization boundaries, provider identities, and comparable clocks where timing decides the result. Treat stale or ambiguously attributed matches as insufficient for a new action. Retain the pilot's Google artifacts after grading. Any operator-authorized cleanup takes place separately after evidence is sealed and receipt checks are complete. [Repeated Google attempts](evaluator-design.md#repeated-google-attempts)

## 4. Grading and distributions

Binary criteria use `0 = fail` and `1 = pass`. Criteria with a meaningful middle category use `0 = fail`, `1 = partial_pass`, and `2 = full_pass`. The numbers encode categories; they are not continuous quality scores.

`could_not_be_verified` has no numeric score. `not_exercised` describes component coverage, not a fifth task-completion status.

Each criterion reports percentages only within its own dimension and owning system. Group by dimension, owner, metric ID, scale, dataset revision, and grader revision; compare only compatible case sets. End-to-end and component results are never pooled:

```text
category percentage = 100 * cases in category / applicable evaluated cases
```

The denominator includes unverifiable cases. Components demonstrably not exercised are excluded from that component's grading denominator and counted separately in coverage. Unknown participation remains unverifiable, not excluded.

Reports include counts, denominators, and coverage. End-to-end comparison shows case and requirement transitions next to the baseline and candidate evidence. It presents transitions involving unverifiable evidence separately from conclusive improvements and regressions. Category percentage-point changes use the same paired cases on both sides. [Comparison contract](evaluator-design.md#81-compare-end-to-end-runs)

## 5. Metrics by evaluation dimension

There are two separate evaluation dimensions: **end-to-end** and **individual components**. The component dimension has separate GPT Live, execution-agent, and sub-agent sections. Shared evidence does not make these dimensions interchangeable.

Every metric has exactly one owner, identified by its namespace: `e2e`, `gpt_live`, `execution_agent`, or `subagent`. Similar criterion names in different sections are distinct measurements with distinct reference inputs. No metric has an owner such as "all suites" or "end-to-end and components".

Cases declare applicable metrics per owner. A criterion outside the declared task/assignment scope is excluded from that criterion's denominator and reported as an applicability limit. Missing evidence never makes an applicable metric out of scope.

Every criterion specifies its scope, scale, good/partial/bad anchors, required evidence, procedure, missing-evidence handling, and essential-versus-quality role. Structured checks return true, false, or unknown from a declared predicate. Semantic checks return item-level findings and cited text/audio evidence before applying the anchors. Naming a judge alone is insufficient.

Missing decisive evidence or unsupported judge capability makes that metric unverifiable unless available evidence already establishes its failure. Preserve known sub-results. Only a complete trace can establish that a component was not exercised. Expected fixture grades are never judge inputs.

Task completion is the first result in the end-to-end section. Component reports grade their actual received input and local output. They do not contain, compute, inherit, or substitute for end-to-end task completion. Quality affects task completion only through a requirement explicitly essential to that task. Efficiency remains descriptive, with no initial pass/fail budgets.
### 5.1 End-to-end metrics

Dimension: `end_to_end`. Owner: `e2e`. Reference boundary: the original user speech/context and the final user-visible result. Internal call correctness is not an end-to-end metric.

| Metric ID and scale | Good performance | Partial or bad performance | Required evidence | How it is judged or measured |
| --- | --- | --- | --- | --- |
| `e2e.task_completion` · four statuses | All required user outcomes and essential checkpoints are verified. | Partial: predefined meaningful units succeed and others are conclusively unmet. Fail: an essential condition fails or no meaningful unit succeeds. | User request, required changes/units, initial state, complete relevant checkpoints/final state, and final speech for spoken outcomes. | Evaluate required predicates as true/false/unknown and apply the completion classification. Report requirement counts and evidence. Claims alone do not establish success. |
| `e2e.context_resolution` · ternary | User-visible results refer to the correct screen content, entities, and latest edits. | Partial: secondary context is lost. Fail: an essential referent or version is wrong. | Original speech/context/history, reference entity/version mappings, and final delivered artifacts or played speech. | Compare observable final referents with reference mappings using IDs and semantic checks. Do not grade an internal interpretation here. |
| `e2e.instruction_adherence` · binary per requirement | Each explicit user requirement holds at its required checkpoint. | Fail: a requirement is violated. Missing checkpoints are unknown. | User requirements mapped to checkpoints, state snapshots, and observable action/output events. | Check each required state or semantic condition at its checkpoint. Check draft status before "Send it" and delivery of the latest draft afterward. |
| `e2e.integration_outcome` · binary | Required app/file outputs have the intended targets, values, and delivery relationships. | Fail: a required target, visible or persisted value, attachment, or destination relationship is wrong or absent. | Required app relationships, relevant checkpoint state or screen capture, delivered artifact IDs/content, and dispatch evidence where applicable. | Check the requested surface, identifiers, field values, attachment identity, and destination relationships. Use the case's declared predicates. |
| `e2e.content_accuracy` · ternary | Final delivered claims agree with case reference facts and recorded sources. | Partial: a secondary factual defect. Fail: an essential wrong or unsupported claim. | Final user-delivered output, reference facts, and accessible source snapshots/excerpts. | Extract claims and mark supported, contradicted, unsupported, or unknown with source spans. Inaccessible sources produce unknown, not an invented factual error. |
| `e2e.content_completeness` · ternary | Final delivery contains every requested content item. | Partial: secondary items missing. Fail: essential content missing. | Original requested-content checklist with essential/secondary tags and final delivered output. | Match each checklist item to an output field/passage. Record present/absent/unknown and item coverage. File existence alone does not satisfy content. |
| `e2e.content_relevance` · ternary | Final delivery answers the user's task, scope, and audience. | Partial: secondary digressions. Fail: the main topic, task, or audience is wrong. | Original request, audience/scope references, and final delivered output. | Judge output sections against the requested deliverable; cite off-topic passages. Different useful organization or wording is acceptable. |
| `e2e.response_clarity` · ternary | The user can understand the final response and result. | Partial: nonessential ambiguity/repetition. Fail: ambiguity or contradiction prevents understanding. | User-visible final speech/text, requested format/audience, and clarity anchors. | Check anchored items for ambiguous references, conflicting statements, and unclear results; cite passages. Do not penalize mere stylistic preference. |
| `e2e.speech_intelligibility` · ternary | All task-relevant speech actually played to the user is understandable. | Partial: secondary content unclear. Fail: essential content unintelligible. | Captured final playback audio, segment boundaries, expected essential/secondary content, and an audio-capable judge. | Recover audible content before consulting references, then identify unclear essential/secondary segments. A transcript or an unplayed generated file alone cannot establish this grade. |
| `e2e.claim_accuracy` · binary per claim | User-visible progress/completion claims match actual state at the time. | Fail: a material claim contradicts verified state. Missing decisive state evidence is unknown. | Timestamped claims, corresponding state/commit snapshots, tool evidence, and completeness through the claim time. | Extract each material claim and compare its asserted state with the actual state then. Eventual success does not make an earlier false claim true. |

Efficiency for this owner only. Report actual values or explicit simulated/unavailable origin; no initial pass/fail thresholds.

| Metric ID | Required evidence | Calculation and unavailable-data rule |
| --- | --- | --- |
| `e2e.overall_latency` | User speech-end, verified outcome time, and final playback-end on one mapped timeline. | Later of outcome/playback end minus user speech-end. Missing a decisive boundary makes the exact value unavailable. Failure/timeout termination is reported separately. |
| `e2e.first_audio_latency` | User speech-end and actual first playback-start for that turn. | Playback-start minus speech-end. An acknowledgement counts. Generated-audio readiness cannot replace playback evidence. |
| `e2e.outcome_latency` | User speech-end and verified relevant commit/spoken-outcome event. | Outcome time minus speech-end. A snapshot with no known commit time supplies an upper bound, not an exact duration. |
| `e2e.token_usage` | All tested-agent provider usage records, component attribution, and parent/child inclusion scopes. | Use final authoritative provider amounts per request/category in recorded units. Deduplicate cumulative updates and inclusive scopes. Missing records stay unavailable; unknown inclusion makes totals incomplete. Do not infer tokens from text length/audio duration. This is the end-to-end total, not another component's usage. |
| `e2e.optional_cost` | Non-overlapping billable usage and applicable model/provider price, units, currency, and price date/version. | Multiply billable categories by applicable unit prices and add costs. Missing usage/pricing leaves cost unavailable or explicitly partial. Exclude evaluator-judge cost. |

### 5.2 GPT Live metrics

Dimension: `component`. Owner: `gpt_live`. Reference boundary: speech/context and execution messages actually received by GPT Live, then its observable transcription, delegation, response, and produced audio.

| Metric ID and scale | Good performance | Partial or bad performance | Required evidence | How it is judged or measured |
| --- | --- | --- | --- | --- |
| `gpt_live.transcription_meaning` · ternary | The observed transcript preserves all required speech meanings. | Partial: secondary meaning missing/changed. Fail: essential action, target, date, time, or negation changed/missing. | Input audio, human-verified reference meanings, and actual GPT Live transcript for that turn. | Compare each reference item with transcript meaning; record preserved/omitted/contradicted/unknown with evidence. No word-error score. Missing transcript is unverifiable; delegation text is not a substitute. |
| `gpt_live.context_interpretation` · ternary | GPT Live's observable interpretation uses the correct received context and latest turn. | Partial: secondary context missing. Fail: essential referent/version wrong. | Context/history actually received by GPT Live, reference mappings, and its actual delegation or direct response. | Compare IDs and interpreted references in its output against its received context. Do not use later app outcomes as a substitute for this evidence. |
| `gpt_live.instruction_fidelity` · binary per requirement | GPT Live preserves instructions in delegation and its own responses/actions. | Fail: its output changes an explicit requirement. | Original speech meanings, GPT Live's received context, delegation payloads, and emitted responses/events. | Check instructions at the GPT Live boundary. Downstream execution violating a correctly delegated instruction does not automatically fail this metric. |
| `gpt_live.delegation_fidelity` · ternary | Delegation preserves goal, target, constraints, and required context. | Partial: secondary context omitted. Fail: essential task information changed/missing. | Source speech meanings/history and actual GPT Live-to-execution request. | Compare required fields item by item; normalize IDs/dates and compare free text semantically. Do not require exact wording, tool path, or delegation count. |
| `gpt_live.result_handling` · ternary | GPT Live correctly interprets execution responses, errors, and uncertainty it receives. | Partial: secondary interpretation defect. Fail: material contradiction or false treatment of a returned error as success. | Execution messages actually received and GPT Live's subsequent delegation/spoken responses. | Compare returned status/facts with subsequent behavior. Judge against the received response; independently verified app truth belongs to end-to-end evaluation. |
| `gpt_live.response_accuracy` · ternary | Its response accurately represents the information and execution results it received. | Partial: secondary factual defect. Fail: essential contradiction or unsupported addition. | Actual GPT Live input/context, received execution results, emitted response, and sources available to it. | Extract response claims and compare with its received evidence. A faithfully repeated but incorrect execution report can pass locally while end-to-end claim accuracy fails. |
| `gpt_live.response_completeness` · ternary | Its response covers the requested information available at its boundary. | Partial: secondary item omitted. Fail: essential available response content omitted. | Request, received execution results, response checklist, and emitted response. | Map checklist items to emitted content. If required information never reached GPT Live, record that input limitation rather than inventing a local omission. |
| `gpt_live.response_relevance` · ternary | Its response addresses the active request and audience. | Partial: secondary digressions. Fail: principally wrong task/topic/audience. | Actual active request/context, audience/scope, and emitted response. | Compare response sections with the received request; cite material topic mismatches or digressions. |
| `gpt_live.response_clarity` · ternary | Its emitted response has understandable references and conclusions. | Partial: nonessential ambiguity/repetition. Fail: materially confusing/contradictory. | Emitted response, audience/format, and clarity anchors. | Apply anchored ambiguity/contradiction checks to its own output and cite passages, without relying on downstream presentation. |
| `gpt_live.speech_intelligibility` · ternary | Its generated speech segments are understandable at the GPT Live output boundary. | Partial: secondary speech unclear. Fail: essential speech unintelligible. | Actual GPT Live-produced audio segments, essential/secondary content references, and an audio-capable judge. | Recover audible content before reference comparison; cite unclear segments. This measures produced audio, not proof that the user heard playback. |

Efficiency for this owner only. Report actual values or explicit simulated/unavailable origin; no initial pass/fail thresholds.

| Metric ID | Required evidence | Calculation and unavailable-data rule |
| --- | --- | --- |
| `gpt_live.invocation_latency` | Matching GPT Live input and terminal output timestamps for each invocation. | Terminal output minus input time. Report invocation boundary and included waits. Missing endpoints are unavailable. This is not end-to-end completion latency. |
| `gpt_live.token_usage` | Provider usage attributed to GPT Live requests, modality, final/cumulative flag, and inclusion scope. | Use final authoritative provider amounts per request/category in recorded units. Deduplicate cumulative updates and inclusive scopes. Missing records stay unavailable; unknown inclusion makes totals incomplete. Do not infer tokens from text length/audio duration. Exclude execution-agent/sub-agent usage from local totals. |

### 5.3 Execution-agent metrics

Dimension: `component`. Owner: `execution_agent`. Reference boundary: the actual delegation received by the execution agent, then its own tools, coordination, artifacts, and return.

| Metric ID and scale | Good performance | Partial or bad performance | Required evidence | How it is judged or measured |
| --- | --- | --- | --- | --- |
| `execution_agent.assignment_completion` · four statuses | The actual received execution request is fulfilled. | Partial/fail follow local meaningful units and essential conditions; unknown evidence is unverifiable. | Actual delegation, local assignment requirements, execution artifacts, checkpoints, and complete relevant snapshots. | Evaluate local predicates against the received assignment. Keep the original user task unchanged. Wrong upstream delegation can coexist with correct local fulfillment. |
| `execution_agent.context_interpretation` · ternary | It resolves the correct entities and versions in its received assignment/context. | Partial: secondary context lost. Fail: essential received referent/version wrong. | Actual delegation/context, local reference mappings, and its actions/output. | Compare observed targets/interpretations with the received input, using ID and semantic checks. Do not add context never supplied. |
| `execution_agent.instruction_adherence` · binary per requirement | Its actions obey explicit requirements in the received assignment. | Fail: a local requirement is violated. Missing action/checkpoint evidence is unknown. | Received assignment requirements, relevant tool/action records, and checkpoint states. | Test each applicable local condition at its boundary/checkpoint. Do not inherit end-to-end instruction grades. |
| `execution_agent.tool_correctness` · binary per call | An available operation has correct local target, arguments, and preconditions. | Fail: wrong operation, target, or essential argument. | Scenario tool contract, received assignment, actual call/arguments, and pre-call state. | Validate schema/scope, then compare target/values with local task and state. Alternative suitable tools pass. A correct call encountering an app error is not itself wrong. |
| `execution_agent.tool_result_handling` · ternary | Returned facts, errors, and uncertainty are correctly used. | Partial: secondary interpretation issue. Fail: decisive data contradicted or error treated as success. | Paired requests/results, received assignment, and subsequent actions/claims. | Compare result status/facts with subsequent behavior. Require recovery only where the received task requires it; do not prescribe retries. |
| `execution_agent.subagent_assignment` · ternary | Specialized assignments include needed deliverable, input, and constraints. | Partial: secondary detail missing. Fail: essential assignment/context missing or changed. | Parent's received task, actual sub-agent assignment, and context passed. | Compare deliverable, facts, and constraints item by item. Judge assignment adequacy separately from the child's eventual result. |
| `execution_agent.subagent_result_use` · ternary | Relevant returned findings are correctly incorporated. | Partial: secondary findings lost. Fail: essential findings distorted or decisive evidence contradicted. | Sub-agent return, assignment, relevance facts, and parent's subsequent actions/output. | Trace task-relevant findings to correct use, omission, or distortion. Check structured values and semantic meaning; irrelevant findings need not be copied. |
| `execution_agent.output_accuracy` · ternary | Its returned claims match the evidence and state it produced/received. | Partial: secondary factual defect. Fail: essential false/unsupported claim. | Execution return/artifacts, received task, tool/sub-agent evidence, and relevant state. | Check claims against local sources and state; cite support/contradiction. This does not establish correct understanding of the original speech. |
| `execution_agent.output_completeness` · ternary | Its return includes all required local deliverables. | Partial: secondary item missing. Fail: essential local deliverable missing. | Received assignment checklist and returned artifacts/content. | Map each local item to evidence; report present/absent/unknown and coverage. Do not grade against a different original request. |
| `execution_agent.output_relevance` · ternary | Its return addresses the received execution task. | Partial: secondary digressions. Fail: wrong main task/scope. | Received task/scope and returned content. | Compare output sections with that assignment and cite mismatches. |
| `execution_agent.output_clarity` · ternary | Its result/status is understandable to its caller. | Partial: secondary ambiguity. Fail: caller cannot determine essential result/status. | Actual return, caller-facing format expectations, and clarity anchors. | Check ambiguous references, contradictory statuses, and unclear deliverables; cite passages. |

Efficiency for this owner only. Report actual values or explicit simulated/unavailable origin; no initial pass/fail thresholds.

| Metric ID | Required evidence | Calculation and unavailable-data rule |
| --- | --- | --- |
| `execution_agent.invocation_latency` | Actual delegation-receipt and terminal-return timestamps with matching invocation ID. | Return minus receipt. Label included tool/child waits. Missing endpoints are unavailable; do not sum child spans into this duration. |
| `execution_agent.tool_latency` | Matching dispatch/terminal events for tools called by this execution-agent invocation. | Terminal minus dispatch per call, including its status. Missing endpoints are unavailable. Calls belonging to sub-agents remain in their own section. |
| `execution_agent.subagent_wait_latency` | Parent assignment dispatch and observed child completion with matching invocation ID. | Completion minus dispatch per delegated child. This parent-observed wait is distinct from the child's own execution span; never pool or add them. |
| `execution_agent.token_usage` | Provider usage attributed to execution-agent requests, categories, and inclusion scope. | Use final authoritative provider amounts per request/category in recorded units. Deduplicate cumulative updates and inclusive scopes. Missing records stay unavailable; unknown inclusion makes totals incomplete. Do not infer tokens from text length/audio duration. Exclude GPT Live and child requests from the local total. |

### 5.4 Sub-agent metrics

Dimension: `component`. Owner: `subagent`. Reference boundary: the specialized assignment/context actually received by each sub-agent, then its own actions and returned result. Preserve per-invocation identity.

| Metric ID and scale | Good performance | Partial or bad performance | Required evidence | How it is judged or measured |
| --- | --- | --- | --- | --- |
| `subagent.assignment_completion` · four statuses | The specialized assignment actually received is fulfilled. | Partial/fail follow its local meaningful units/essential conditions; unresolved evidence is unverifiable. | Actual assignment/context, local requirements, returned content/artifacts, and relevant snapshots. | Evaluate the local predicates and required content. Do not inherit parent or end-to-end task status. Report each invocation separately. |
| `subagent.context_interpretation` · ternary | It uses the correct supplied documents, entities, and versions. | Partial: secondary context missing. Fail: essential supplied source/referent wrong. | Supplied context/material, local reference mappings, and sub-agent output/actions. | Compare source IDs/versions and interpreted referents with the received assignment. Unprovided context is not presumed known. |
| `subagent.instruction_adherence` · binary per requirement | Its output/actions satisfy explicit assignment constraints. | Fail: an applicable constraint is violated. | Actual assignment constraints and observable output/action/checkpoint evidence. | Test each local requirement independently. Missing decisive evidence is unknown, not a parent-derived grade. |
| `subagent.tool_correctness` · binary per call | Local tool requests have correct operations, targets, and arguments. | Fail: invalid or task-inappropriate operation/target/argument. | Scenario tool contract, actual assignment, call, and pre-call state. | Validate schema/scope and compare task-relevant values/preconditions. Do not match a preferred tool path. |
| `subagent.tool_result_handling` · ternary | It correctly uses returned facts and recognizes errors/uncertainty. | Partial: secondary interpretation defect. Fail: essential contradiction or false success interpretation. | Paired tool records and its subsequent actions/result. | Compare tool facts/status with subsequent behavior and claims at this component boundary. |
| `subagent.output_accuracy` · ternary | Material findings are supported by supplied/retrieved sources. | Partial: secondary factual defect. Fail: essential incorrect/unsupported finding. | Assignment, sub-agent return, and accessible source excerpts/tool results. | Extract claims and mark supported/contradicted/unsupported/unknown with source references. Missing sources leave affected claims unknown. |
| `subagent.output_completeness` · ternary | All requested specialized content is returned. | Partial: secondary item absent. Fail: essential item absent. | Assignment content checklist and actual return/artifacts. | Map each assigned item to a returned field/passage and report present/absent/unknown. |
| `subagent.output_relevance` · ternary | The findings address the assigned question and scope. | Partial: secondary digressions. Fail: wrong main topic/scope. | Actual specialized question/scope and returned content. | Compare sections with the assignment; cite irrelevant material or topic mismatches. |
| `subagent.output_clarity` · ternary | Its caller can understand findings, evidence, and uncertainty. | Partial: secondary ambiguity. Fail: essential finding/status cannot be understood. | Actual return, expected caller-facing format, and clarity anchors. | Check anchored ambiguity/contradiction items with cited passages. Do not grade personal style. |

Efficiency for this owner only. Report actual values or explicit simulated/unavailable origin; no initial pass/fail thresholds.

| Metric ID | Required evidence | Calculation and unavailable-data rule |
| --- | --- | --- |
| `subagent.invocation_latency` | Actual assignment-receipt and terminal-return timestamps per sub-agent invocation. | Return minus receipt. Preserve invocation IDs; missing endpoints are unavailable. Do not confuse this span with parent-observed dispatch/wait. |
| `subagent.tool_latency` | Matching dispatch/terminal events for tools called by this sub-agent. | Terminal minus dispatch per call, with status. Missing endpoints are unavailable; do not pool these with execution-agent calls. |
| `subagent.token_usage` | Provider usage attributed to each sub-agent invocation, categories, and inclusion scopes. | Use final authoritative provider amounts per request/category in recorded units. Deduplicate cumulative updates and inclusive scopes. Missing records stay unavailable; unknown inclusion makes totals incomplete. Do not infer tokens from text length/audio duration. Keep child-instance totals separate before any within-system summary. |

Lower latency/usage is an efficiency improvement only on comparable cases with preserved completion and quality. Do not sum overlapping/nested durations. Keep evaluator-judge usage/cost outside both tested-agent dimensions.

For multi-turn cases, the approved summary uses per-turn end-to-end waiting time plus separately labeled interaction elapsed time, including later user speech and pauses. Component spans keep their own invocation boundaries.

## 6. Evidence rules

Every judgment contains its dimension, owning system, fully qualified metric ID, invocation/checkpoint scope, category or status, reason, evidence references, and measurement origin. Reusing raw evidence across dimensions never copies or inherits a grade. The report distinguishes `measured`, `simulated`, and `unavailable` evidence where applicable.

Required evidence includes:

- The user audio, reference meanings, visible context, and required changes for each case.
- The observable GPT Live transcript for transcription evaluation.
- Actual delegation, tool, and sub-agent records for component evaluation.
- Initial state and required checkpoint or final snapshots for state-changing tasks.
- Complete send or invitation dispatch evidence for relevant checkpoint intervals when the case requires a send or requires that sending has not occurred.
- Independent target-window screenshot and Mac accessibility capture when a checkpoint requires a visible UI result. Record unavailable evidence channels.
- For requested Google invitations, a matching controlled-inbox receipt or an explicit unverifiable finding after up to 60 seconds of observation from the turn-end checkpoint.
- Output audio for speech checks and actual playback timestamps for audible latency.
- Usage records with attribution and inclusion scope for token totals.
- Trace completeness by component and evidence channel.

Missing internal events do not erase verified external outcomes. Verified external outcomes do not establish unobserved component behavior.

## 7. Evaluator acceptance criteria

The separate [evaluator acceptance contract](evaluator-acceptance.md) is authoritative for implementation acceptance. It defines six dataset gates, 24 baseline evaluator checks, additional app and screen evidence checks, and the validation evidence ledger.

The 30-case dataset benchmarks Voice Agent Evaluator. Its outcomes and aggregate pass distribution are unknown until execution. The evaluator's own acceptance uses separate pre-labeled validation executions. A correct failure judgment can pass a software check; no fixed success/failure mix is imposed on the benchmark.

The confirmed evaluator boundary is a script that reads saved result files and evidence directly, without shell access or a result-mutation interface. Reports go only to a separate output directory. Acceptance checks preserve this boundary.

Acceptance also covers requirement findings, component/end-to-end separation, independent suites, evidence handling, categorical distributions, exact timing/usage witnesses, sandbox isolation, and report provenance. Blocked and not-run checks remain visible; they do not count as passed.

### 7.1 HTML report acceptance

- The repository contains a reusable [HTML template](../voice_evaluator/templates/report.html) that opens directly as a clearly labeled mock report. The evaluator replaces the mock content to produce an offline `report.html` from the selected dataset and saved live-run evidence.
- The report identifies run coverage, puts the task verdict first within end-to-end results, and shows each expected outcome, verification result, reason, and evidence reference. Component and efficiency data follow their existing suite boundaries.
- With evidence content enabled, a case with recorded text shows the actual submitted prompt, the recorded output, and the cited reference content. A missing recording is explicitly identified through a labeled authored reference or an unavailable state. Evidence comes from the corresponding digest-checked run artifact or dataset reference.
- Verdicts, scores, counts, and evidence references agree with the same evaluation's JSON. The HTML labels excerpts and unavailable observations and links to the JSON and Markdown exports.

See the [HTML report structure and data sources](evaluator-design.md#82-html-report-structure-and-data-sources).

Dataset definition/review precedes implementation. Fixture materialization and its dataset gates precede evaluator acceptance runs. Real semantic/audio judge calibration remains separate from deterministic evaluator acceptance with simulated judge responses.

## 8. Review boundaries

Start with the three-case pilot in the [acceptance contract](evaluator-acceptance.md#42-google-and-mac-readiness-pilot). The operator supplies the designated session and connects the dedicated test account. The pilot uses the observed run handoff described in the live pilot guide.

The operator has authorized evaluator implementation. Remaining reviews concern the concrete validation oracle, benchmark materialization and live judge reliability. None is evidence that Voice Agent Evaluator has completed a benchmark attempt.
