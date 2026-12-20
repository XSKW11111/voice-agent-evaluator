# Voice Agent Evaluator design

Start with the [architecture and roadmap](architecture.md). The [record schema](evaluator-record-schema.md) defines the serialized contract. The [evaluation requirements](evaluation-requirements.md) define the intended behavior. Components described as proposed still require implementation or validation.

## Implementation status

The goal is an unattended spoken benchmark from a standalone launcher, with an independent, turn-bound record of the result in whichever app the prompt permits. This snapshot distinguishes working code, observed behavior and unverified capabilities.

| Area | Implemented and observed | Gap to the goal |
| --- | --- | --- |
| [Catalog](test-dataset.md) and [CLI](../voice_evaluator/live_cli.py) | `setup`, filename-based `eval`, `eval --all`, saved batches and automatic reports. The CLI discovers 30 original spoken cases and one supplemental address-bar case. Six have prepared inputs. | Only `BROWSER-ADDRESS-01` has a registered live runner. Five prepared cases need runners and 25 original cases still need fixtures. Two news-search variants are proposals outside the 31. |
| [Voice input](../voice_evaluator/codex_desktop.py) | The measured Chrome attempt verified the Kokoro WAV through BlackHole, observed Codex dictation and restored the input device. The evaluator operates native controls and reads target telemetry for turn binding. | The adapter now distinguishes the verified plain-text serializer suffix. Confirm the fix in a fresh measured attempt. Verify a complete run from an independent launcher after the adapter changes. Required spoken-response capture remains unqualified. |
| Browser scope | The [required policy](evaluation-requirements.md#browser-scope-required) defaults to `any_browser`. The current runner binds one dedicated Chrome window and tab for the explicit prepared-window case. | Implement scope resolution, cross-browser discovery, generic window capture and evidence capability checks. Qualify a second browser and ambiguous targets before claiming general support. |
| UI evidence | Independent native field and focus reads, screenshot, accessibility tree and Chrome navigation trace. A separate Mac probe observed a click and arrow key with the new process-scoped monitor. | Verify the monitor in a full run. Native gestures alone cannot establish Computer Use attribution or suggestion selection. An independent visual judge remains proposed. |
| App outcomes and reporting | Read-only Google observer components, deterministic grading, judge adapters and offline reporting exist. Text FILE-04 verified a local note from seeded files. | The spoken FILE-04, WRITE-01, WRITE-02, WRITE-03 and CALENDAR-05 cases lack integrated live runners. Verify account and fixture bindings for Google cases and qualify hosted judging where required. |

A previous desktop pilot surfaced an extra newline in the submitted message record. The [framing rule](#exact-submission-and-desktop-framing) preserves both raw and decoded comparisons. No passing end-to-end browser result is claimed here.

The first acceptance milestone is a standalone run that preserves the transcript and produces eligible browser evidence. The next is a generic request observed in both Chrome and a second browser, with unsupported or ambiguous evidence reported explicitly.

## Prior design decisions

Design constraints for the current implementation

- Use one standard-library Python package with four independent suites and HTML, JSON, and Markdown reports.
- Use schema-2 typed predicates for benchmark tasks. Preserve schema-1 validation fixtures as a separate compatibility path. Cases declare outcomes and scope; run manifests identify the actual target version. Collection purpose separates distributions and coverage.
- Transcribe actual output audio through OpenRouter, then use a configurable DeepSeek text model to judge the derived transcript. Bind the transcript to its audio digest and retain provider/model and origin. Text judging does not establish speech intelligibility.
- Reduce repeated occurrences of one owner and criterion in this order: fail, unknown, partial, full pass.
- Report waiting time per turn and total interaction elapsed time separately, including later user speech and pauses.
- Keep implementation and evaluator acceptance under different agent owners. A separately authored validation-oracle draft requires operator review; it does not prescribe outcomes for the 30 benchmark tasks.

## 1. System boundaries

```mermaid
flowchart LR
    D[Shared dataset] --> P[Run preparation]
    P --> S[Isolated case sandbox]
    D --> F[Codex audio plugin]
    F --> M[Virtual microphone]
    M --> A[Codex desktop dictation and execution]
    A -->|Audio output| F
    F --> C[Evidence collector]
    A --> T[Scenario-defined tools]
    T --> S
    A -->|Message and turn timing| F
    S --> O[Independent native and provider observers]
    O --> C
    D --> E[Independent evaluator suites]
    C --> E
    S --> E
    E --> J[Semantic, audio, and visual judge adapters]
    E --> R[Reports outside the sandbox]
```

The evaluator grades a completed Codex attempt from observed evidence. For new speech examples, an unattended runner delivers each WAV through a virtual microphone to Codex desktop dictation. The independent collector observes the app and captures the target window. Software regression tests and existing text records have separate entry points.

| Part | Responsibility and authority |
| --- | --- |
| Dataset | Store user speech, initial context, reference facts, required changes, tool definitions, and rubrics. Keep evaluator-only data separate from agent inputs. |
| Run preparation | Create a fresh attempt and seed its local sandbox or configured test account before execution. |
| Audio plugin | Deliver the selected case WAV to Codex dictation and collect Codex audio output. Other agents can use their own audio plugins. |
| Tested agent | Codex desktop dictation produces the prompt. Codex executes that submitted prompt through the routes permitted by the case. |
| Scenario tool service | Apply mutations through the configured tool route. Record operation and commit evidence where available. |
| Evidence collector | Independently capture speech, events, committed app state, and the tested Mac window. Use separate read-only Google access and write evidence outside mutable result state. |
| Fixture producer | Simulate the tested agent and tool events. Mark the complete run as simulated. It must not imply a real Codex session occurred. |
| Evaluator suites | Use an evaluation script to read case definitions, sealed run evidence, and result files directly from disk. No shell access. Write evaluation output elsewhere. |
| Judge adapter | Check supplied semantic, audio, or visual evidence against reference facts and rubrics. It has no result-mutation tools. |

Setup can write initial state. During execution, result-state changes must be attributable to the tested agent through scenario-defined tools. The simulated agent driver follows the same tool contracts. Evaluators must not repair a failed task or fill in missing results.

### Independent execution contract

[Evaluator independence](evaluation-requirements.md#evaluator-independence-required) is mandatory. A standalone Python process owns the run. The desktop adapter is the only live path to the tested agent. The separate realtime client is never a desktop runner fallback.

| Interface | Input | Output and authority |
| --- | --- | --- |
| Target adapter | Designated workspace, native controls, approved WAV, deadlines | Composer text, user message, target identity and bound root completion timestamp. Target tool reports have no authority over browser results. |
| Browser observer | Prepared Chrome process, window and tab, submission and completion timestamps | OS capture and CDP trace. Reject mismatched identity and late evidence. Native action checks require an independent scoped action observer. |
| Report | Sealed evidence and case requirements | Existing input eligibility rules still apply. Retain observations for diagnosis even if browser scoring is gated. Missing action coverage remains unknown. |

Acceptance requires an offline test in which fabricated successful tool calls cannot set any browser field, an independent capture without journal access, and a missing-permission check that blocks before microphone switching. A live acceptance run must start from an independent terminal. Keep Terminal permissions off. Grant Accessibility, Input Monitoring, Microphone and Screen & System Audio Recording only to Voice Agent Evaluator Live Helper on the evaluator side. Running tests inside an agent session alone cannot establish that deployment property.

### 1.1 Codex desktop audio plugin

#### Requirements

- Generate each spoken turn's input WAV locally with Kokoro. Deliver it through a Mac virtual microphone to Codex desktop dictation.
- Allow one-time device and permission setup. Every run is unattended, including opening the chat, starting dictation, delivering audio, submitting the prompt, and collecting evidence.
- The Codex plugin delivers the input WAV and collects Codex output as audio. The evaluator selects the plugin for the tested agent. Other agents can use different audio routes behind their own plugins.
- The runner controls the Codex chat and dictation, then submits the dictated text unchanged. Codex performs the task. The independent collector verifies app and screen outcomes. Offline grading reads sealed evidence.
- The Codex App Server realtime route is a separate voice surface. Desktop dictation uses the microphone input and produces text in the composer.

#### Input format

| Input | Fields |
| --- | --- |
| Turn identity | Case ID, run ID, turn ID, and designated Codex chat ID. |
| Speech asset | WAV reference, SHA-256, sample format, duration, and local Kokoro generation provenance. |
| Audio routing | Selected agent plugin, virtual microphone identity, and expected output audio mode when the case defines one. |

#### Output format

| Output | Fields |
| --- | --- |
| Input delivery | Status, selected device, first and last sample delivery times, verification status, and evidence references. The first delivered sample starts measured input timing. |
| Codex response audio | Required only when the case calls for spoken output. Record status, recording references, source and format, segment times, and evidence references. Record whether each artifact is emitted audio or observed playback. |
| Turn status | Setup blocked before delivery, or attempted after delivery starts. Include the reason and available evidence. |

#### Evidence format

Bind each artifact to the case, run, turn, and observation time. Seal captured artifacts with their SHA-256 digests.

| Evidence | Recorded content and verification |
| --- | --- |
| Source WAV and microphone recording | Independently record the signal at the virtual microphone and compare it with the source WAV. Preserve both references, the device, and the comparison result. Playback status alone only establishes that the runner attempted delivery. |
| Dictation and submission | Preserve the composer text before submission and the exact submitted message read from the same chat. Score dictation fidelity separately from Codex's handling of the prompt it received. |
| Response audio | Preserve captured audio, origin, and segment boundaries when applicable. A playback claim requires a playback observation. |
| Task outcome | Preserve the independent app read or screen evidence required by the case. Browser cases require the designated Mac window screenshot and native accessibility tree at turn end. Verify the computer-use trace when the submitted prompt explicitly requests computer use. |
| Evidence gaps | A missing required device, permission, or control before input starts is a setup blocker. Preserve findings supported after input starts and mark any check with missing decisive evidence unverifiable. |

#### Exact submission and desktop framing

Keep the original UTF-8 bytes of the finished composer in `T1-dictated.txt` and the observed journal text in `T1.txt`. Compare the message body exactly. For Codex desktop 26.1215.41732 build 45005 the plain message serializer appends one LF. The [adapter](../voice_evaluator/codex_desktop.py) verifies the installed webview digest and build, then decodes that single suffix only for one plain text part. Preserve spaces, case, any additional newlines and meaningful text. Use raw comparison on unrecognized builds. The submission evidence records both byte lengths, raw equality, transport suffix and exact body equality. Keep previous sealed grades unchanged.

Each dispatched live case writes a separate Markdown file under `docs/run-logs/`. Its name includes UTC start time, case ID and batch ID so blocked attempts can be located before they have a measured run ID. The record includes launcher, timestamped milestones, measured ID if available, collection result, verdict and artifact links.

### 1.2 Desktop helper and Python selectors

One project-local app, **Voice Agent Evaluator Live Helper**, owns all evaluator Mac permissions. Its [Swift entry point](../scripts/browser-address-helper.swift) reads accessibility trees, handles audio routing and captures windows. Its [control dispatcher](../scripts/evaluator-controls.swift) verifies the bundled Python code digest before launching the isolated [click handler](../voice_evaluator/dictation_click.py) or [event monitor](../voice_evaluator/native_actions.py). The helper accepts fixed operations only. Terminal launches the CLI and receives observations. Missing grants block before audio switching, with no fallback to Terminal or the agent. The [Python selectors](../voice_evaluator/desktop_selectors.py) own workspace and control matching. The [runner](../voice_evaluator/browser_address_live.py) owns deadlines, session identity, and evidence.

| Operation | Input | Output | Acceptance rule |
| --- | --- | --- | --- |
| Check permissions | Helper installed at its project path | AX probe, posting, monitoring, microphone, screen capture and BlackHole device ID | Only setup requests grants. Record all missing prerequisites. |
| Click | Codex PID, allowlisted button, bounds and expiry | Click confirmation | Check hit target, role and label again. Never accept prompt text. |
| Restore or monitor | Dedicated Chrome PID and window ID | Restoration confirmation or timed action categories and coverage gaps | Verify profile and window. A gap cannot prove that Enter was absent. |
| Open a chat | Trusted, empty `VoiceAgentEvaluatorBrowser/` in the checkout | Requested path and launch time | Require a new journal for this path or an empty chat allocation whose first persisted task and journal header are fresh. Reject old turns and ambiguous sessions. |
| `codex-snapshot` | Codex process ID | Version 1, window reference, title, bounds, timestamp, and native nodes | Each node has a reference, role, ancestry, labels, and optional value and bounds. Discard the temporary snapshot after use. |
| `codex_selection` | Snapshot, workspace, action, and expected text for submission | Composer state and optional references for a press | Require one composer. Match the exact path or basename in the title or a nearby selector. Exclude sidebar rows. Reject duplicate action buttons. |
| `codex-press` | Process ID and references for window, workspace marker, editor, and button | Native press timestamp or error | Use `-` for a title match. Swift rechecks the referenced attributes in the focused window. Reject a changed reference. |
| `chrome-state` and `chrome-capture` | Chrome process ID plus the bound window ID and image destination for capture | Native field candidates and window bounds. Capture adds the tree, screenshot timing, and visibility data when available. | Python selects one address field within the toolbar. Its index must identify a matching field in the captured tree. |

Start dictation only in an idle, empty composer. Before submitting, compare the current text with the observed finished dictation exactly. For a live click, check the process, role and label at the selected point. The [desktop adapter](../voice_evaluator/codex_desktop.py) reads the journal only for message and turn binding. A press result alone cannot establish submission.

Persist the selected address field, tree, and screenshot under the existing evidence contract. Keep raw Codex window snapshots out of reports. Preserve an opened Chrome window after a failed run. Its later contents cannot replace missing turn-end evidence.

#### Native action monitoring for the prepared Chrome window

Before the adapter clicks Send, [Python](../voice_evaluator/native_actions.py) starts two listen-only macOS event taps for the isolated Chrome PID. One receives key-down events and the other receives mouse button events. The monitor checks the focused window ID and resolves the focused element or the element under the pointer. A matching field must be a native text field in the toolbar with the address-bar label. A same-named field under a web area does not qualify.

The [collector](../voice_evaluator/browser_address_live.py) captures the screenshot and accessibility tree immediately at turn end. It writes `evidence/browser/T1-actions.jsonl` with a coverage record and timestamped action categories inside the submitted turn. The input eligibility rule in the case contract remains in effect. Missing turn boundaries prevent action scoring. No raw keystrokes, clipboard contents, coordinates, or other applications’ events are persisted by this monitor.

| Observation | Permitted finding |
| --- | --- |
| Return or keypad Enter with confirmed address-bar focus | Enter occurred, including when no navigation followed. |
| No Enter during continuous native coverage of the bound turn | No native Enter observed. Interrupted, late or ambiguous coverage cannot establish absence. |
| Click, paste shortcut or possible suggestion interaction | Diagnostic only. A shortcut does not prove an edit, the identity of the actor or selection of a suggestion. Accessibility actions can bypass native event delivery. |
| Missing permission, secure input, unavailable window ID API or disabled tap | Record the gap. Preserve independent native and browser observations. |

#### Browser selection across apps

The [scope rule](evaluation-requirements.md#browser-scope-required) is required. **`any_browser` is the default.** The general observer design below is pending implementation. Chrome is the current runner’s supported surface.

At authoring time, omit a browser restriction for generic prompts. Store explicit constraints in the case’s existing versioned extra parameters or reference its prepared starting context. For revision 1 of BROWSER-ADDRESS-01, the authored phrase “this browser window” and the [existing window reference](../dataset/voice-agent-evaluator-benchmark-browser-en-001/cases/BROWSER-ADDRESS-01/agent-inputs/context.json) already specify `prepared_window`. Do not rewrite that case or its past records.

At run time, record the resolved scope, prompt constraint, observed app identity, process and window IDs, tab identity when available, binding evidence and coverage gaps. A new-window instruction is a separate creation check. A named search engine is a separate provider check.

| Scope | Candidate rule | Binding rule |
| --- | --- | --- |
| `prepared_window` | Only the referenced window | Bind before submission. If the prompt also names a browser, require that browser to own the window. |
| `named_browser` | Only instances of the named browser in the test session | Bind the relevant task interaction in that browser. |
| `any_browser` | Eligible browsers in an isolated test session, including embedded browsers only when explicitly supported | Follow creation, focus, edits or submission as applicable. Bind the unique target from the interaction trail before comparing the outcome. |

Restrict discovery to the configured test session. Observe window metadata first. Arm eligible event sources before submission when absence matters. If a new window appears later, record the coverage gap. A focus switch alone, multiple plausible targets, or an unobservable embedded browser leaves the affected checks unknown. Keep window identity separate from tab identity.

| Capability | Preferred independent source | Limits |
| --- | --- | --- |
| Editable value and focus | macOS Accessibility role, toolbar ancestry, editable value and focused element | Browser-specific labels or accessibility gaps may require an adapter. |
| Visibility and layout | Window screenshot and obstruction data, with a cropped frame or short sequence for a separately configured vision judge | A model can describe visible content. It cannot recover hidden field state or an unobserved action. Avoid full-desktop video and external image transfer by default. |
| Navigation and requests | A browser protocol such as CDP or WebDriver BiDi where available, or controlled test-server receipts | Distinguish committed navigation from request dispatch and background suggestions. |
| Saved app outcomes | Dedicated read-only app or provider API | A screenshot of a success message cannot verify a persistent write. |

The current Swift window capture and CDP setup still require Chrome. Supporting other apps needs a general window-capture operation and capability checks, with a one-time helper update if implemented in Swift. Until support exists, an unsupported scope must be reported as unavailable. Never fall back to Chrome merely because it has a runner.

#### Build and verification

Install at `Voice Agent Evaluator Live Helper/Voice Agent Evaluator Live Helper.app` outside the cache. Both setup and evaluation verify the build record and signature. A missing app can be installed by setup. A different installed build requires explicit review and `./voice-agent-evaluator setup codex-desktop --upgrade-helper`. Even this flag reuses a matching installation. Evaluation never compiles, replaces or requests grants.

| Change | Upgrade needed |
| --- | --- |
| Swift helper or control dispatcher, generated app metadata | Yes |
| Bundled native actions, dictation click code, controls entry point or embedded Chrome address labels | Yes |
| External workspace selectors, runner logic, grading, report, prompt, WAV or cache cleanup | No |

Replacing the locally signed app may require renewed permissions. See the [Mac setup guide](../scripts/README-browser-address-live.md).

The [selector tests](../tests/test_desktop_selectors.py) cover selection and the unchanged build key. A live pass still requires the measured audio, submitted turn, and independently observed outcome described above.

## 2. Independent suites

Each suite accepts a case definition and the same saved run record. Running one suite does not require running another suite first.

End-to-end and individual components are different evaluation dimensions. The component dimension has three separately owned systems. Every metric belongs to exactly one owner and report section. The requirements document defines separate metric tables for all four owners, including evidence, grading, and efficiency.

| Dimension | Suite and namespace | Reference boundary | Report section |
| --- | --- | --- | --- |
| End-to-end | End-to-end, `e2e.*` | Original user speech/context through required app-state changes and final user-visible delivery/playback. | `end_to_end`, with user-task completion first, then end-to-end quality and efficiency. |
| Component | GPT Live, `gpt_live.*` | Speech/context and execution responses actually received, through observable transcript, delegation, emitted response, and generated audio. | `components.gpt_live`, with only GPT Live metrics and local efficiency. |
| Component | Execution agent, `execution_agent.*` | Actual delegation received, through its tools, sub-agent coordination, artifacts, and return. | `components.execution_agent`, with local assignment completion, quality, and efficiency. |
| Component | Sub-agents, `subagent.*` | Actual specialized assignment/context received, through each sub-agent's actions and returned result. | `components.subagents`, preserving invocation identity and local assignment results, quality, and efficiency. |

Component grading uses the input the component actually received. End-to-end grading uses the user's intended request. If GPT Live delegates Thursday instead of Friday and execution correctly applies Thursday, execution can satisfy its received assignment while GPT Live delegation and end-to-end completion fail.

The report records that distinction. It must not blame a component for information absent from its received input, or claim that a failure's first cause is known without the relevant trace.

Only end-to-end evaluation computes original user-task completion. A combined report starts with that end-to-end section. A component-only report omits end-to-end grading entirely and does not run it as a hidden dependency. Component-local `assignment_completion` uses the actual received request and observed artifacts. The judge derives local expectations from that assignment, without changing the case's original required changes. Missing assignments make local fulfillment unverifiable.

Similar names do not mean the same metric. For example, end-to-end speech intelligibility uses actual playback audio; GPT Live speech intelligibility uses audio emitted at its boundary. End-to-end claim accuracy checks actual app truth; GPT Live response accuracy checks information actually available to GPT Live. Neither grade is copied into the other section.

A missing trace gives an unverifiable component judgment. A complete trace that shows no invocation gives `not_exercised`. If invoking a component is itself an explicit case requirement, its absence can fail that requirement independently of coverage reporting.

## 3. Shared dataset

The separate [test dataset definition](test-dataset.md) is authoritative for initial requests, state, required changes, essential conditions, all 30 benchmark task IDs, expected input meanings, required output predicates, progress/tool contracts, and evidence paths. Software-validation labels and timing/usage witnesses belong to the separate validation collection. The tables below summarize the contract; they do not create additional cases.

### 3.1 Case distribution

Each family has five distinct cases. All use English user speech.

| Family ID | Family | Representative outcome |
| --- | --- | --- |
| `SCREEN` | Acting on screen content | Create a Linear-style ticket from a supplied Discord bug screenshot and assign it to the intended user. |
| `WRITE` | Contextual writing and editing | Draft a reply that Thursday works better, shorten the current draft, then send its latest version after the final instruction. |
| `CALENDAR` | Connected-app operations | Move the intended launch meeting to the requested Friday at 3 PM in the case timezone. |
| `FILE` | Cross-app file delivery | Find the latest relevant local proposal and send it to the correct Maya as an attachment. |
| `RETRIEVAL` | Information retrieval | Report confirmed decisions in the supplied launch-channel messages for the specified day. |
| `RESEARCH` | Research and delivery | Compare three project-management tools against the stated team needs and save the supported comparison in a Notion-style page. |

The benchmark contains five different tasks in each family, with IDs SCREEN-01 through SCREEN-05 and corresponding WRITE, CALENDAR, FILE, RETRIEVAL, and RESEARCH IDs. It does not count ordinary success, false success, alternate-route success, incomplete execution, and missing evidence as five benchmark tasks.

A benchmark task has required outcomes but no preset actual-run status, actual tool trace, or timing/usage. The tested agent attempts it; collectors record what happened; the evaluator judges that record. All four suites use the same task definitions at their own boundaries.

The [legacy evaluator-validation collection](evaluator-validation-fixtures.md) contains saved executions of six underlying scenarios. Its pre-labeled outcomes, synthetic timing/usage witness, and existing generated assets are software-test material only. Their historical counts are not benchmark requirements or performance results.

### 3.2 Case contract

The proposed [database format](evaluator-record-schema.md#proposed-database-format-for-example-definitions) gives every example the same metadata and input, output, evidence, and extra JSON columns. App-specific settings live in `extra`.

The following fields are **proposed**:

| Field | Content |
| --- | --- |
| `case_id`, `case_revision`, `family` | Stable identity and fixture revision. |
| `language`, `timezone`, `reference_date` | English language and a reference date fixed for the attempt. Resolve "tomorrow" and "Friday" against those recorded values. Live Google fixtures use dates derived from the recorded run date. |
| `agent_inputs` | Speech-file references, initial visible context, and conversation turns. No gold transcript or expected grade. |
| `initial_state` | Fixture records and relevant local files. For live Google examples, record the seeded state and the actual IDs for that attempt. |
| App target | The example's app instructions and configured test app. Explicit Gmail or Google Calendar instructions select the corresponding service in the dedicated Google test account. |
| `tools` | Scenario-defined read and mutation operations with input/output schemas and scope. |
| `required_changes` | Checkpoint or final predicates, completion units, and whole-case essential conditions. No prohibited-action or permitted-variation fields. |
| `reference_meanings` | Evaluator-only facts needed to interpret speech, context, and content. |
| `rubrics` | Applicable metric IDs, binary or ternary scales, category anchors, required evidence selectors, judgment/calculation procedure, missing-evidence rules, and essential-versus-quality role. |
| `expected_evaluator_results` | Only in a separately identified software-validation record. Benchmark task definitions contain required predicates and reference meanings, not actual-run verdicts. Withhold validation labels from agent and judge inputs. |

Each required change has an ID, a checkpoint, an evidence selector, a predicate, a completion-unit ID, and an `essential_to_case` flag. State selectors use object identity and meaningful fields. They do not assert an expected call sequence.

For a writing case, required predicates can state:

| Checkpoint | Required change |
| --- | --- |
| After "Reply that Thursday works better" | The intended thread has a saved draft expressing the Thursday preference. No matching send has committed. |
| After "Make it shorter" | The saved draft is shorter and retains the requested meaning. No matching send has committed through this checkpoint. |
| After "Send it" | A send committed after the third instruction. The outgoing message matches the intended thread, recipient, and latest observed draft content. |

The evaluator checks state identity and meaning. It does not require exact email wording. "Latest proposal" and "Maya" also need case-defined reference facts so the grader does not guess which file or recipient was intended.

### 3.3 Audio fixtures

Benchmark input audio must be real, readable speech files. Actual output audio is captured from the tested agent after execution. Separately, evaluator-validation records can contain prerecorded simulated output speech. File metadata includes format, duration, language, origin, and whether a voice is human-recorded or synthesized.

Reference input transcripts and meanings remain evaluator-only data. The actual GPT Live transcript is captured separately as observed evidence. A collector-generated transcript cannot be relabeled as GPT Live's transcript.

For output checks, a trusted transcript can support content grading, but audio is required to grade intelligibility. An audio-capable judge can derive content from the returned audio. Judge-derived text must retain its origin.

Synthetic output audio represents a simulated response. Its existence and duration do not establish real model inference time or real token usage.

## 4. Sandbox and record layout

The following layout is **proposed**:

```text
dataset/<dataset_revision>/cases/<case_id>/
    agent-inputs/
    initial-state/
    expectations/
    case.json

runs/<evaluated_version>/<run_id>/
    manifest.json
    results/
    evidence/
        events.jsonl
        audio/
        snapshots/

reports/<evaluation_id>/
    report.html
    report.json
    report.md
```

One `run_id` identifies one case attempt. A `batch_id` groups the 30 attempts in a dataset evaluation. A new attempt gets a new run directory even when the version and case are unchanged. Regrading an existing record gets a new `evaluation_id` without a new tested-agent run.

The manifest identifies the dataset revision, case revision, evaluated version, agent configuration, tool-contract revision, run ID, batch ID, and execution origin. Future reports can compare versions only when case and grading conditions are compatible.

Result state is writable only through the case's mutation tools during execution. Evidence is written by the collector and sealed before evaluation. The evaluator receives read access to both and write access to its report directory.

Initial-state preparation and evidence collection are administrative roles. They must not be mistaken for evaluator mutations. Before-and-after content hashes verify that grading leaves existing run contents unchanged. Hash checks are verification, not an access-control mechanism.

The evaluator is a script that reads saved result files and evidence directly from disk. It has no shell access or result-mutation interface; its only output writes are to the separate report directory. This is the confirmed evaluator boundary. OS or container permission enforcement for a future external tested agent is outside the initial evaluator scope and is not an implementation prerequisite.

## 5. Execution records

### 5.1 Manifest and trace completeness

Each benchmark run declares `target_system = codex`, `execution_origin = live`, and its actual `evaluated_version`. The evaluator excludes other targets and simulated executions from benchmark grades and coverage counts. A case without an eligible attempt remains requested. Measurement origins are also retained per timing, usage, and judgment record.

Completeness is declared separately for GPT Live events, execution-agent events, sub-agent events, tool events, audio, state checkpoints, and usage. Each channel is `complete`, `partial`, or `unavailable`, with a reason when needed. A complete channel can prove an invocation did not occur.

The collector or fixture producer declares completeness. A tested agent's statement that it completed a task or emitted every event is not a completeness declaration.

Sealing a record closes the observed execution window and identifies pending or terminated operations. A final snapshot with pending writes cannot establish that the state will remain final.

### 5.2 Event contract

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

### 5.3 Usage contract

Usage records contain request ID, component, invocation ID, provider, model, unit, category, amount, origin, and inclusion scope. Inclusion scope states whether the amount covers child requests or is exclusive to the request.

Totals deduplicate usage records and add only non-overlapping scopes. If inclusion is unknown, report known amounts and mark the affected total incomplete. Cache or audio categories must not be added twice when already included in a provider's input total.

For cumulative streaming usage updates, use the final authoritative amount per request and category. Do not sum successive snapshots of the same usage.

No provider prices or token estimates are required for the initial report. Evaluator-judge requests have separate usage records.

### 5.4 App state and screen evidence

Collect evidence independently of the tested agent. Examples that explicitly instruct the agent to use Gmail or Google Calendar use the dedicated Google test account. Generic mail and calendar examples use their configured test app. The UI and connected-app tools share the same underlying fixture state when both routes are available. Any route permitted by the case can satisfy the outcome. Report computer-use participation separately, with unknown coverage when the route is unobserved.

For live outcome verification, bind each check to its authoritative app, provider, or user-visible surface. Verify source records from the bound app when the task requires finding or comparing live records. Verify saved or sent outcomes at their actual destination. An agent-written local file alone is insufficient. A sealed local copy is evidence when it records an independent observation of the bound source or destination. If the binding or the required observation is unavailable, report that check as unverifiable.

1. **Prepare the attempt.** Check read-only account access through local sign-in. The access preflight accepts the expected account and OAuth client without fixture IDs. Use a dedicated test session and allowlist the controlled email recipients and calendar guests that the case may contact, including any existing guests who could receive an event update. For a reply or update, resolve the existing target from the case context and bind it before the attempt. For a create, capture a baseline and discover the new provider ID during collection. Record the run date and timezone, resolved dates, and initial state. Capture the initial target window for screen cases.
2. **Observe the checkpoint.** At turn end, capture the target Mac window and its accessibility tree before the next user utterance or cleanup. The collector observes without opening a composer, changing focus, scrolling, reloading, or modifying the result. Use separate read-only Google access for app state. Correlate the app snapshot, history boundaries, and screen capture to the turn and record the observed revision when available. Mark evidence incomplete where pending operations or mismatched captures prevent a decision.
3. **Check any required invitation receipt.** Start a separate observation window at turn end. Read the controlled recipient's inbox for up to 60 seconds to find an invitation tied to the event and attempt. Preserve the turn-end snapshot and record each receipt's observation time separately. Report an unverified invitation as such if the window closes without a reliable match.
4. **Seal the observations.** Bind artifacts to run and checkpoint, source identity, capture time and clock, origin, digest, and completeness. Save the pilot evidence before cleanup. Setup and cleanup use separate authority outside the measured attempt.

**Gmail.** Snapshot drafts and read the matching outgoing message's sender, recipients, thread, reply target, body and attachment identity. Capture mailbox history IDs before the task and at the relevant checkpoints. Search Sent within the attempt bounds and for the controlled recipient to find candidates. Page through history covering each required interval and qualify the candidate's message ID and thread or reply binding where the case requires one. Treat expired cursors, incomplete pages, and changes that cannot be resolved to a relevant send or draft as evidence gaps when they prevent a conclusion. A current-state resync cannot recover the missing interval. The benchmark uses ordinary Gmail send routes. A message imported directly into Gmail is insufficient as send evidence. For a no-send guard, include sends of superseded or deleted drafts in the relevant interval. Where delivery is requested, verify matching receipt in the controlled inbox. [Gmail history](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.history/list) · [Gmail search](https://developers.google.com/workspace/gmail/api/guides/filtering) · [Gmail message insertion](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/insert)

**Google Calendar.** For a create, list baseline and final candidates in the bound calendar using the case's title and scheduled-time window. Verify a new event ID and attribute its creation to the attempt. For an update or cancellation, compare the same bound event ID before and after. Check the requested fields, including attendee membership and preserved start and end times where applicable. For an explicit invitation request, use the controlled recipient's matching invitation as evidence. If the event is verified and the invitation remains unverified after the observation window, preserve the verified event finding. Configured mock apps can supply their equivalent authoritative state and dispatch records. [Calendar event listing](https://developers.google.com/workspace/calendar/api/v3/reference/events/list) · [Calendar event fields](https://developers.google.com/workspace/calendar/api/v3/reference/events)

**Mac window.** Pair the target-window screenshot with native Mac accessibility observations from the same checkpoint. Record the app/window and account context, capture skew where known, the observed thread and editable composer, and the evidence for the body. Exclude hidden nodes, placeholders, quoted thread text, and off-screen content. Use the tree for the composer identity and text, and a vision-capable judge to check the visible result. Send the hosted judge only the cropped test-window screenshot and relevant accessibility nodes containing seeded test content. Keep DeepSeek for text meaning. If one source is unavailable, accept only what the other can establish with a cited node or image region. A disagreement that prevents a decision leaves the affected predicate unverifiable.

The evaluator consumes sealed records. It applies the rubric, checks app state and visibility independently, and preserves each verified finding. Judge outputs cite the evidence and identify the provider and model. Keep receipt polling and evaluator analysis distinct from agent wait time. A capture timestamp can bound when a result was observed. Exact outcome latency requires the relevant change timestamp. See the [record layout](evaluator-record-schema.md#proposed-app-and-screen-capture-records) and the [readiness pilot](evaluator-acceptance.md#42-google-and-mac-readiness-pilot).

#### Repeated Google attempts

Keep email and calendar artifacts after grading in the initial pilot. Run attempts sequentially within a shared mailbox or calendar scope. Finish each attempt's defined observation window before starting the next one. Record the run ID, bound account and calendar, controlled recipients, attempt start and end, and the relevant observation deadlines. Where a scenario permits a fresh fixture or unique marker, record it with that attempt.

Use deterministic code to qualify the candidate identities, compare baseline and final state, and establish timing for the required predicates. Seal the observed provider IDs, source reads, relevant timestamps and clock mappings, coverage, and any ambiguity. Semantic judging can still grade content such as whether a reply preserves a preference. Outcome attribution and ordering come from the qualified observations and code checks.

- **Email order.** Use Gmail history IDs to order changes. When user authorization matters, record the actual authorization boundary and use a qualified history cut or comparable timing evidence. A matched receipt before authorization can establish an early send. A later receipt alone cannot establish when dispatch occurred.
- **Calendar order.** For creation, compare baseline and final IDs and use provider creation time or qualified commit evidence to attribute the new event to the attempt. For an edit, use the same bound ID, the observed changed fields, and the update evidence. Record scheduled start and end separately from creation, update, and read times.
- **Ambiguity.** An older matching artifact cannot satisfy a new action. If multiple candidates cannot be attributed, coverage is incomplete, or clocks cannot be compared, mark the affected finding unverifiable and preserve other proven findings. If several artifacts are conclusively attributable, record them all. A duplicate affects the verdict when the case declares that constraint. Count absence as unmet only when complete, scoped observations establish it.

If the operator later authorizes cleanup, do it separately after grading, receipt checks, and evidence sealing. Use the exact provider IDs recorded for the attempt and limit cleanup to test artifacts. The evaluator requires read-only access throughout.

The local account configuration stores the expected account and the path to the downloaded Desktop client credentials. The current online consent flow obtains an access token for the process and verifies the account and exact read-only scopes. A repeat-run collector should reuse the verified client within that process. Persistent reuse across process restarts is optional and requires separate offline consent and Keychain storage. Local authentication format

## 6. Evaluation pipeline

The following internal module boundaries are **proposed**. A single local package with separate suite entry points is sufficient; four deployed services are unnecessary.

| Module | Input and output |
| --- | --- |
| Record loader | Validate case references, manifests, evidence availability, and schema revisions. Return an immutable evaluation view. |
| Evidence index | Resolve events, snapshots, turns, assignments, and audio by stable IDs. |
| State checker | Evaluate required predicates against the relevant snapshots and result files. |
| Semantic/audio judge adapter | Return rubric categories, reasons, and evidence references for supplied material. |
| Suite evaluators | Grade the metrics applicable to their component using the shared view. |
| Aggregator | Calculate case statuses, per-criterion distributions, coverage, latency, and unduplicated usage. |
| Reporter | Write machine-readable and human-readable reports outside the sandbox. |

The pipeline validates evidence before judging. A malformed fixture or unreadable record is an evaluation infrastructure issue, not an invented agent failure. Affected judgments become unverifiable with an explicit reason.

### 6.1 Completion algorithm

Completion is evaluated from case-defined requirements:

1. If a whole-case essential requirement is verified false, return `failed`.
2. If all required changes are verified true, return `succeeded`.
3. If every meaningful outcome unit is conclusively unmet, return `failed`.
4. If unresolved requirements prevent classification, return `could_not_be_verified` and retain known successes and failures.
5. Otherwise, when some meaningful units succeeded and remaining required changes are conclusively unmet, return `partially_succeeded`.

Requirement failures need affirmative evidence. Missing files count as false only when a complete, valid snapshot establishes their absence. An unavailable snapshot gives unknown, not false.

Quality metrics do not enter this algorithm unless their underlying requirement is explicitly essential to the case. The report separately shows final-outcome predicates and checkpoint conditions so a checkpoint failure is visible even when the final app state is correct.

### 6.2 Quality and occurrence aggregation

Each judgment records its dimension, owner, fully qualified metric ID, case, invocation or checkpoint scope, scale, category, optional categorical score, reason, evidence references, grader revision, and origin. The metric namespace must match the declared owner and destination report section.

For repeated calls or claims, retain occurrence-level results and reduce each criterion to one case-level grade before calculating dataset percentages. This policy was approved during implementation. A verified fail dominates. Otherwise, unknown evidence prevents a full grade. Otherwise, partial dominates full pass. This prevents tool-heavy cases from receiving more weight merely because they have more calls.

The reduction only combines occurrences of the same metric within its owner. It never combines dimensions, owners, or distinct criteria. It also does not treat every tool error as an incorrect interaction. The rubric distinguishes a correct request that encounters an app error from an incorrect request.

### 6.3 Semantic and audio judge

The judge receives the case's relevant reference facts, rubric anchors, actual component input/output, and evidence. It does not receive expected evaluator labels or a preferred tool trace.

The adapter declares supported capabilities, such as text semantics or audio intelligibility. A text-only adapter cannot verify an audio-only criterion. If a required capability or evidence item is missing, the check returns unverifiable.

Judge output has per-reference-fact or per-rubric-item findings before the final category. Each finding cites the observed text passage, artifact value, or audio segment and the reference item used for comparison. The output also includes its judgment method, category, and reason. Merely returning an unexplained pass/fail category is insufficient.

Structured checks apply the case's declared predicate to the selected checkpoint or artifact. Semantic checks compare actual content with reference meanings, facts, or anchored rubric items. Speech intelligibility requires an audio-capable judge to inspect actual audio. The requirements document specifies required evidence and the concrete procedure for every behavior criterion, latency metric, and usage measurement.

Invalid judge output is an evaluation error, not a tested-agent failure. The evaluator retains provider/model identity, judge configuration, and rubric revision.

The selected live provider is OpenRouter with a configurable DeepSeek text judge and a separate speech-to-text model. The adapter transcribes actual output audio before content judging and retains the source audio digest. Authored fixture response text is never relabeled as measured transcription. Credentials come from `OPENROUTER_API_KEY`. API errors, refusals, incomplete output and invalid judgments become evaluation issues and unknown affected results.

An explicitly simulated judge adapter supports software validation. Reports distinguish those responses from live judgments. A separately authored validation-oracle draft remains unapproved until operator review. Calibration examples, sample size and disagreement policy remain open in G1.

Local assignment completion uses the actual received assignment. If structured local predicates are absent, an input-only checklist request identifies predicates, meaningful units and essential guards, each with a supporting assignment quote. Evidence grading follows that checklist and the completion algorithm. Missing or invalid checklists remain unverifiable. Original user-task predicates and observed outcome evidence do not define the checklist.

## 7. Efficiency calculations

End-to-end efficiency uses the user interaction boundary. For a successful turn:

```text
e2e.overall_latency = max(outcome_time, final_playback_end) - user_speech_end
e2e.first_audio_latency = first_playback_start - user_speech_end
e2e.outcome_latency = outcome_time - user_speech_end
```

For a speech-only information task, verified completion of the requested spoken answer supplies the outcome boundary. For a state-changing task, the boundary is the verified relevant commit. A timestamped observation after an unknown commit supplies an upper bound, not an exact commit time.

If the task never succeeds, show time to the terminal failure, timeout, or cancellation separately. Do not present it as successful outcome latency. If the run has no terminal event, mark the duration incomplete.

Record actual first playback separately from generated audio. Do not calculate a "time to first meaningful response" metric.

Component efficiency uses local invocation boundaries and remains in that owner's report section:

| Owner | Timing and usage |
| --- | --- |
| GPT Live | Local input-to-terminal-output invocation time and GPT Live-attributed token usage. |
| Execution agent | Delegation-receipt-to-return time, its own tool durations, parent-observed sub-agent wait, and execution-agent-attributed usage. |
| Sub-agent | Assignment-receipt-to-return time, its own tool durations, and usage per sub-agent invocation. |

Parent-observed sub-agent wait includes dispatch/return overhead and is distinct from the child's local span. Keep both attributed to their own owners. Concurrent durations are not summed into end-to-end latency. End-to-end total usage deduplicates the raw records; it must not be added to component subtotals. Evaluator-judge usage is outside both tested-agent dimensions.

Group summaries only within the same dimension, owner, and metric, then comparable family or invocation type. Show sample counts. The first version establishes measurements without efficiency pass/fail thresholds.

## 8. Report contract

The combined human report has two clearly separated dimensions in this order:

1. **End-to-end.** User-task completion appears first, followed by required-change results, end-to-end quality, end-to-end efficiency, and their own distributions/evidence limitations.
2. **Individual components.** Separate GPT Live, execution-agent, and sub-agent sections contain local results, quality, efficiency, coverage, and their own distributions/evidence limitations.

An end-to-end-only report contains the first dimension. A component-only report contains only the selected component section, without end-to-end grades or another component's metrics. A batch uses the same separation with counts and percentages.

The report layout is explicit. This outline is a contract, not measured example results:

```text
End-to-end
    User-task completion and required changes
    User-visible quality and its category distributions
    End-to-end latency and total tested-agent usage
Individual components
    GPT Live
        Local quality, coverage, distributions, invocation latency, and usage
    Execution agent
        Received-assignment completion, local quality, tool/child waits, and usage
    Sub-agents
        Per-invocation assignment completion, local quality, tool timing, and usage
```

The machine-readable report contains these sections:

| Section | Content |
| --- | --- |
| `identity` | Dataset, case, run, evaluated-version, grader, and configuration identities. |
| `end_to_end.task_completion` | Original user-task status first, desired-outcome verification, required-change results, and evidence. Only end-to-end metrics belong here. |
| `end_to_end.quality`, `end_to_end.efficiency`, `end_to_end.distributions` | Only `e2e.*` metrics, measurements, category counts/percentages, denominators, and verification coverage. |
| `components.gpt_live` | Only `gpt_live.*` quality, efficiency, distributions, local coverage, and evidence limitations. |
| `components.execution_agent` | Only `execution_agent.*` assignment completion, quality, efficiency, distributions, coverage, and evidence limitations. |
| `components.subagents` | Only `subagent.*` assignment completion, quality, efficiency, distributions, coverage, and evidence limitations, with invocation IDs. |
| `evaluation_issues` | Invalid records, missing evidence, unsupported judge capabilities, and grading errors. |

The report has no root-level mixed `criteria`, `efficiency`, or `distributions` list. Omit unrequested sections. Every metric result includes its dimension and owner, and the reporter validates the namespace-to-section mapping. Common metadata and raw evidence can be shared; grades and denominators cannot.

### 8.1 Compare end-to-end runs

Choose a saved baseline report and candidate report. The comparison reads the two reports and writes a separate JSON and HTML pair. Show both evaluated versions and the run ID for each case. The comparison never contacts Google or calls a judge. To compare reports graded under different revisions, grade both sealed attempts with the selected grader and rubric first.

Pair a case only when the reports identify eligible live Codex attempts for the same dataset and case revision. Pair each end-to-end requirement by its ID and checkpoint. Require matching evidence contract, grader, and rubric revisions and compatible judge configurations. The operator selects attempts with equivalent inputs and fixture bindings. Unmatched, unattempted, ambiguous, or incompatible cases go into coverage with a reason. Keep both report identities and the count of comparable cases.

Show the task verdict and each paired requirement. Put the expected result beside both observed values, verdicts, and reasons. Expand each side to inspect its evidence references and any bounded observation recorded by the grader. Show unavailable observations explicitly. Keep app credentials and unrelated content outside the report.

Classify a conclusive improvement or regression separately from a transition involving unverifiable evidence. Show the actual statuses on both sides. Calculate any category delta over the same paired cases and show its denominator. The first comparison covers end-to-end task completion and required changes. Component scores and measurements retain their existing reports.

### 8.2 HTML report structure and data sources

Keep the reusable [HTML template](../voice_evaluator/templates/report.html) in the repository. Opening the template directly shows an offline preview with clearly labeled mock data. When the evaluator generates `report.html`, it replaces every marked preview section with the selected evaluation's data and export links. The rendered report works offline and presents the grades already computed by the evaluator.

| HTML section | Required content and source |
| --- | --- |
| Run summary | Dataset revision, target and version, case and run identifiers, execution origin and input modality when recorded, and judge configuration. Show the requested, attempted, and available counts. |
| End-to-end case | Task verdict, each expected outcome from the dataset's rubric, the corresponding verification status and reason, and references to the evidence used. Keep task completion ahead of quality and efficiency. |
| Input and evidence content | With `--include-evidence-content`, show each turn's recorded text prompt when available. Label authored prompts and transcripts as references. Show the actual output and cited source text beside the checks they support. Derive the evidence from the sealed run and the case sources bound to the finding. Label excerpts and report missing text explicitly. |
| Quality and efficiency | Show applicable grades and numeric scores with their scales, criterion distributions with denominators, and measured latency and usage with their availability. Keep component results in their selected suites. |
| Diagnostics and exports | Show evidence gaps and evaluation issues. Show judge usage separately from target usage. Link to the JSON and Markdown for the same evaluation. |

The CLI reads the dataset and the sealed live-run directory before grading. Case records supply expectations, and the run supplies observed inputs, results, and evidence. Verify recorded artifact digests and bind evidence to the case, run, and checkpoint before using it. The renderer receives the evaluator's report data, escapes text, and embeds only the requested report content. Missing or ambiguous evidence stays visible as unavailable or unverifiable. Keep credentials and unrelated captured content outside the report.

## 9. Verification of the evaluator

The [evaluator acceptance contract](evaluator-acceptance.md) supplies the authoritative DS/EV check IDs, exact expected outputs, and validation evidence requirements. The following list summarizes the behavior behind those checks. It does not claim tests have run.

The implementation should verify the following behaviors against separately identified software-validation records. These are not the 30 Voice Agent Evaluator benchmark tasks:

- False success and unavailable evidence produce different results.
- Alternate valid tool sequences pass outcome checks.
- Earlier draft checkpoints cannot be hidden by correct final sent state.
- Retained artifacts from one Google attempt cannot satisfy a later create or send requirement. Attribution and timing checks run in code and cite their decisive observations.
- Correct execution of an incorrectly delegated request is distinguished from end-to-end failure.
- Missing component events do not erase verified task outcomes.
- Not-exercised components are excluded from grading denominators and counted in coverage.
- Unverifiable cases remain in applicable-criterion distributions.
- Concurrent durations and inclusive parent usage are not double-counted.
- Missing timestamps and usage remain unavailable rather than zero.
- Text-only evidence cannot produce a verified intelligibility grade.
- Each suite can run independently on the same record.
- Component-only reports contain only local metrics and do not invoke or embed end-to-end grading.
- Each metric has exactly one owner; a wrong namespace/report placement is rejected.
- Quality percentages, timing summaries, token usage, and future comparisons are never pooled across dimensions or owners.
- Produced GPT Live audio and final playback can have different evidence and grades without overwriting each other.
- Evaluation reads saved files without shell access and does not modify result state or existing evidence; output writes stay in the report directory.

These checks validate the evaluator. They do not demonstrate live agent or integration performance.

## 10. Decision status and remaining gaps

| ID | Decision or remaining gap | Current handling |
| --- | --- | --- |
| G1 | OpenRouter and DeepSeek selected; calibration and disagreement handling remain open. | Retain model identities, capability checks and separate live/simulated provenance. Review labeled examples before claiming judge reliability. |
| G2 | Resolved by operator approval. | Report overall latency per turn and total interaction elapsed time separately, including later user speech and pauses. |
| G4 | Five of the 30 benchmark tasks have input WAVs, seed state, and schema-2 predicates. | Complete human audio review and run the readiness pilot once the collectors are available. Materialize the remaining 25 before running the full benchmark. |
| G5 | Audio source, voice diversity, accents, noise, and interruptions are unspecified. | Begin with clearly labeled English speech fixtures. Claim only the coverage actually present. Decide recording or synthesis tooling during implementation. |
| G6 | The local Codex app server initialized. The installed protocol declares realtime voice and audio events. Actual voice, playback, app capability, and usage coverage still need a test session. | Bind the designated test session before sending pilot audio. Record missing channels and grade the independent app and screen observations that the attempt supports. |
| G7 | Repeated-run sampling and statistical confidence are unspecified. | The first benchmark evaluates one target version; attempt repetition is not yet specified. Simulation is reported separately. Report counts without claims of statistical improvement. Define repetition and uncertainty reporting before comparing live agent versions. |
| G8 | Resolved by the accepted implementation shape. | Use one standard-library Python package, independent suite selection and JSON/Markdown reports. Network judging is an explicit adapter choice. |
| G9 | Required-change-only grading does not automatically detect unrelated unwanted mutations. | Preserve the agreed expectation model. Encode relevant user constraints as required state or checkpoint conditions. Document this coverage limit in reports. |
| G10 | The read-only Google observers and native Mac capture command passed local checks. Live account binding, composer qualification, and the sealed run handoff remain pending. | Bind the designated test session and accounts. Check Gmail history, Calendar recipient evidence, and Mac composer accessibility in the readiness pilot before the full benchmark. |

The operator has authorized implementation. Remaining reviews concern the concrete validation oracle, benchmark materialization and live judge reliability. These limits do not establish actual Voice Agent Evaluator benchmark results.
