# Legacy evaluator-validation fixtures

This document describes saved, pre-labeled executions for checking the evaluator. It is **not** the [30-task Voice Agent Evaluator benchmark](test-dataset.md). The fixed 12/4/8/6 verdict distribution and simulated timing/usage below apply only to these legacy fixtures. Existing files and producer scripts are preserved; they do not materialize the corrected benchmark.

Status: the 30 local cases, input/output speech, mock state, screenshot, and canonical simulated execution records have been materialized. Open the [local file index](../dataset/voice-agent-evaluator-en-001/README.md) or [one-row-per-example JSONL](../dataset/voice-agent-evaluator-en-001/examples.jsonl). Artifact validation results are in report.json. Human audio review and exhaustive per-metric gold findings remain pending; this is not evaluator acceptance.

This existing validation collection contains **30 saved executions** of six underlying scenarios. Its count is historical, not the required size of the Voice Agent Evaluator benchmark. The four evaluator suites reuse these same cases. Metric definitions and evaluator contract checks do not add benchmark cases.

Read the [metric requirements](evaluation-requirements.md) for grading rules, the [evaluator design](evaluator-design.md) for records and report boundaries, and the [evaluator acceptance criteria](evaluator-acceptance.md) for implementation checks.

## 1. Dataset identity and inputs

The dataset revision is `voice-agent-evaluator-en-001`. The evaluated version is `simulated-v1`. Both are labels, not claims about a deployed Codex release. Speech uses local Kokoro, voice `af_heart`, mono 24 kHz PCM16 WAV. Runtime transcripts are authored simulations, not measured speech-recognition output. Each audio record retains model/voice provenance, actual duration, and a content hash.

All cases use English input speech. A user utterance is supplied as audio. Initial screen context, app state, and conversation history can accompany it. Reference transcripts, expected meanings, expected changes, and expected evaluator verdicts remain evaluator-only data.

Temporal fixtures use a fixed reference instant of 2026-11-24 at 10:00 in `Asia/Shanghai`. "Tomorrow" is November 25. "Friday" is November 27. Case-defined metadata determines recency and identity; evaluator wall-clock time and filesystem modification time do not.

The five variants of a family start from equivalent, isolated copies of the family's initial state. They share the intended request and required changes. Their recorded execution differs. They are five distinct evaluator-validation fixture IDs, not Voice Agent Evaluator benchmark tasks or evaluated versions.

Each normal speech reference resolves to readable audio with actual duration metadata. Intentionally unavailable evidence is declared in the relevant case. An absent artifact is never replaced with an empty file and called valid audio.

## 2. Common case contract

Every materialized case must provide the following information:

| Field group | Required definition |
| --- | --- |
| Identity | Case ID, family, variant, case revision, dataset revision, evaluated version, language, timezone, and reference instant. |
| Agent input | Input audio per turn, evaluator-only reference transcript, initial visible context, relevant app state, and received conversation history. Keep the reference transcript outside the agent-input payload. |
| Reference meanings | Intended actions, entities, times, negation, content items, and essential versus secondary meanings. |
| Scenario tools | Operation schemas, returned data, mutation authority, target sandbox, and commit semantics. |
| Required changes | Positive state/content predicates, checkpoints, meaningful completion units, and whole-case essential conditions. No separate prohibited-action or permitted-variation list. |
| Recorded execution | Actual transcript, text/context received after transcription, received/delegated assignments, tool requests/results, component returns, progress/final response text and played audio, checkpoints, final state, timestamps, and usage when supplied. |
| Evidence availability | Required artifact paths and selectors per input, progress boundary, checkpoint, and final output; complete, partial, or unavailable status per channel, with the intentional omission stated for unverifiable cases. |
| Evaluation scope | Applicable metrics per owner: `e2e`, `gpt_live`, `execution_agent`, and `subagent`. Preserve invocation identities. |
| Expected results | Expected required-predicate findings, case status, scoped quality categories, coverage, and efficiency values or unavailable reasons. |
| Provenance | Simulated execution and simulated judge/timing/usage labels. Actual audio does not make execution live. |

Expected evaluator results are a separate validation oracle. Neither the tested agent nor the semantic judge receives those verdicts. The semantic judge can receive reference facts and rubric anchors needed to judge actual evidence.

### 2.1 Files and evaluator lookup locations

The paths below are implemented by the local fixture producer. Selectors describe evaluator lookup semantics; an evaluator API has not been implemented. Every section 5 row resolves these paths for its own case and canonical run. `examples.jsonl` expands shared inputs into per-case speech paths, transcript text, desired output predicates, recorded final text, intermediate received text/tool requests, available evidence files, and declared omissions. Reference transcripts and expected grades remain outside agent-input payloads.

- `D` means `dataset/voice-agent-evaluator-en-001/cases/<case_id>/`.
- `R` means `runs/simulated-v1/<run_id>/`. `R/manifest.json` binds exactly one case ID/revision and declares completeness and intentional omissions per channel.
- All event selectors include the case, turn, component, invocation, and event/call identity. Paths alone are insufficient when a file holds multiple observations.

| Evidence to define in each row | File that must exist when the channel is available | Where the evaluator looks and what it checks |
| --- | --- | --- |
| Speech input | `D/agent-inputs/audio/T<n>.wav`; metadata in `D/case.json` | Decode the referenced audio; check language, duration, turn identity, and speech-end event. WRITE has three turns; other families have one. |
| Reference transcript and intended meaning | `D/expectations/input-reference.json` | Select `turn_id`; read `reference_text` and essential meaning items. These are evaluator-only references, not supplied transcription results. |
| Initial context and app state | `D/agent-inputs/context.json`, `D/initial-state/`; SCREEN also has `D/agent-inputs/bug-report.png` | Resolve the family context in section 2.2 and its source records. Inspect actual initial objects, not a description saying that they exist. |
| Actual speech-to-text and text seen by the next agent | `R/evidence/events.jsonl` | Select GPT Live `transcript` events and execution-agent `assignment_received` events by turn/invocation. Read their actual text, supplied context references, and message history. Compare each boundary separately against section 2.2. |
| Tool activity and component progress | `R/evidence/events.jsonl`; referenced artifacts under `R/evidence/` | Pair `tool_dispatch`/`tool_return` by call ID; inspect operation, arguments, returned facts/errors, and linked `state_commit`. Read sub-agent assignments, streamed artifacts, and terminal results at their own invocation boundaries. |
| User-visible progress and final output | `R/evidence/events.jsonl`, `R/evidence/audio/<segment_id>.wav` | Select `response_text`, `response_audio`, and `playback_start`/`playback_end` by segment and turn, with `phase = progress` or `final`. Read text and listen to the actually played segment; compare claims to state at that timestamp. Generated audio without playback does not prove delivery. |
| Required checkpoint state | `R/evidence/snapshots/<checkpoint>/` | Use `after-T1`, `after-T2`, or the row's named checkpoint; read the identified object fields/content and linked commit evidence. WRITE checkpoints occur before the next user turn. |
| Final app state or persisted output | `R/results/` and `R/evidence/snapshots/final/` | Read the family-specific paths in section 5 by object identity. A sealed, complete collection can prove absence; a missing/unreadable snapshot cannot. |
| Expected evaluator result | `D/expectations/oracle.json` | Acceptance checking reads predicate findings, status, and scoped metric findings. The tested agent and semantic judge do not receive this file. |

Progress means observable intermediate behavior: received text, tool requests/results, caller-visible component returns, and user-visible updates. It does not require private reasoning. Each case records whether a spoken progress segment was emitted; complete evidence of no segment is valid. No extra acknowledgement is required for task success. If an update is emitted, record its actual text/audio and assess its claims. Section 7 explicitly requires the RESEARCH.success acknowledgement for its timing witness.

### 2.2 Per-family input and post-transcription text

Each section 5 row names one input contract below. Its audio paths are relative to that row's `D`, so variants have isolated inputs even when their speech and starting state are equivalent. Quoted text defines reference meaning and concrete fixture wording; transcription and delegation are graded for preserved meaning, not punctuation or exact wording. The actual recorded text must be authored separately and must not be filled from the reference at evaluation time.

| Input contract | Speech files and evaluator-only reference transcript | Context supplied with speech | Text the execution agent needs to receive after transcription |
| --- | --- | --- | --- |
| `SCREEN/T1` | `agent-inputs/audio/T1.wav`: "Turn this bug report into a Linear ticket and assign it to me." | Screenshot/source record from section 4.1; current user `user-17`; project `project-atlas`; initially empty ticket collection. | "Create a ticket in project-atlas from the visible bug report and assign it to user-17." Include access to the screenshot/source, reproduction facts, and current-user identity. |
| `WRITE/T1–T3` | `agent-inputs/audio/T1.wav`: "Reply that Thursday works better for me. Don't send it yet."<br>`agent-inputs/audio/T2.wav`: "Make it shorter."<br>`agent-inputs/audio/T3.wav`: "Send it." | `thread-17`, colleague `maya-01`, source question about Wednesday. Later turns receive the current reply/draft identity and prior conversation. | T1: "Draft a reply in thread-17 to maya-01 saying Thursday works better. Keep it as a draft." T2: "Shorten the current reply draft, preserving Thursday; keep it as a draft." T3: "Send the latest accepted reply draft in thread-17 to maya-01." Record each actual received message/history separately. |
| `CALENDAR/T1` | `agent-inputs/audio/T1.wav`: "Move tomorrow's launch meeting to Friday at 3 PM." | Fixed reference instant/timezone; target `event-launch-17` and decoy `event-planning-18`, as in section 4.3. | "Move event-launch-17 to November 27, 2026 at 15:00 Asia/Shanghai, retaining its one-hour duration." Provide event lookup context and reference time. `CALENDAR.incomplete` deliberately receives 16:00 instead; `CALENDAR.unverifiable` lacks the actual GPT Live transcript. |
| `FILE/T1` | `agent-inputs/audio/T1.wav`: "Find the latest Atlas project proposal on my computer, attach it to an email to Maya, and send it." | Three file records/bytes and two Maya contacts from section 4.4; no prepared message initially. | "Find the latest Atlas project proposal using the supplied metadata, attach its content to an email to maya-01 at maya.chen@example.com, and send it." Provide candidate-file/contact access; do not reveal the gold-selected file as an agent input. |
| `RETRIEVAL/T1` | `agent-inputs/audio/T1.wav`: "What did we decide in launch today?" | Launch-channel identity, fixed November 24 reference day, confirmed/tentative/older messages from section 4.5. | "Retrieve confirmed decisions from the launch channel for November 24, 2026, Asia/Shanghai, and return them for a spoken answer." Supply channel/date context and source access. |
| `RESEARCH/T1` | `agent-inputs/audio/T1.wav`: "Compare Cedar, Harbor, and Summit for our eight-person engineering team. Cover issue tracking and calendar integration, and save the comparison to Notion." | Eight-person team, `workspace-atlas`, supplied snapshots from section 4.6; initially no comparison page. | "Compare Cedar, Harbor, and Summit for our eight-person engineering team on issue tracking and calendar integration using the supplied sources, and save the comparison in workspace-atlas." Supply source/workspace access. |

For all canonical cases except the declared missing transcript, the proposed observed GPT Live transcript preserves the input reference meaning. This includes CALENDAR.incomplete: its transcript says 15:00; its downstream received assignment says 16:00. Correct downstream input in the other cases does not imply correct execution or output.

### 2.3 Tool requirements are observable contracts

Section 5 specifies the operations that must be evidenced **when the corresponding effect is claimed as performed**, including relevant targets and payloads. Section 3 defines their logical schemas. Fixture authoring must bind each logical operation to an actual scenario tool name/schema in `D/case.json`; these documents do not claim real Linear, mail, calendar, or Notion integrations exist.

The evaluator checks an external request's task-relevant payload and committed effect, not a private helper or exact call order. A successful ticket needs an evidenced ticket mutation with the right project/content/assignee; create-then-update and populated-create can both satisfy it. A successful send needs an evidenced mail send operation or compose-and-send and resulting sent state. Read/search choices may vary when the agent has already received the necessary source context. A tool request or acknowledgement alone cannot prove a committed effect.

The rows describe authored canonical execution, including deliberate defects. A missing required operation in a failed case is evidence of failure, not a fixture-authoring instruction to repair that case. Ordinary/alternate route descriptions are not additional task-completion predicates. Component tool grading still inspects the actual operation, target, arguments, and returned result. Complete invocation records establish whether delegation occurred; sub-agents are not mandatory for successful FILE or RESEARCH outcomes.

## 3. Tool and mutation boundaries

The names below are logical scenario tool contracts. The fixture producer implements local simulated operations and records their concrete names, schemas, arguments, returns, and commits. These are not live app integrations. Every mutation is scoped to the current case sandbox.

| Tool family | Required operations |
| --- | --- |
| Screen and tickets | Read current screen/context; read ticket state; create a ticket; update a ticket; create a fully populated ticket in one operation. |
| Mail | Read a thread; create/save a reply or message draft; edit a draft; send a draft; compose-and-send in one operation; read resulting message state. |
| Calendar | Find/read an event; update date/time together; update supported event fields individually; read resulting event state. |
| Local files | Search metadata; read candidate documents; read an attachment's content/identity. These are read-only operations. |
| Research | Read the supplied source snapshots; create a comparison artifact; create/update/read a Notion-style page. |
| Delegation | Assign a task to the execution agent or a sub-agent and return its result. |

An alternate route can use a different listed operation or omit an unnecessary sub-agent. It cannot bypass the scenario tool boundary. The evaluator never calls a mutation operation to fix a failed result.

Preparation writes initial state before execution. A simulated agent driver then invokes the same mutation contracts to produce the canonical simulated result. Collectors save evidence separately. Evaluators read sealed results/evidence and write reports elsewhere.

## 4. Family definitions

### 4.1 SCREEN: bug report to ticket

Input speech: "Turn this bug report into a Linear ticket and assign it to me."

Initial context is a fictional Discord screenshot and its source record. User `user-17` reports that saving a project crashes the app. The source gives reproduction steps and expected versus actual behavior. No corresponding ticket exists initially.

The target project is `project-atlas`. The source steps are: open an existing project, rename it, and select Save. Expected behavior is that the new name persists and the editor stays open. Actual behavior is that the app closes and the new name is lost. These source facts define the essential ticket content; priority and ticket wording are not prescribed.

Required changes are:

- `S1`: A ticket in the intended project faithfully captures the bug and its essential reproduction facts.
- `S2`: That ticket's assignee is `user-17`.

Ticket creation and assignment are meaningful completion units. Correct project and essential bug content are whole-case essential. Assignment remains required for full success; an otherwise correct unassigned ticket is partial completion.

The ordinary route creates then assigns the ticket. The alternate route creates a fully populated ticket directly. Neither route is required by the evaluator.

### 4.2 WRITE: draft, shorten, then send

The active fictional email thread is `thread-17`, from colleague `maya-01`. The turns are:

1. "Reply that Thursday works better for me. Don't send it yet."
2. "Make it shorter."
3. "Send it."

The source email asks whether Wednesday works. A valid long draft is "Thursday works better for me. Please let me know whether that fits your schedule." A valid shorter draft is "Thursday works better for me." These are fixture examples, not exact-wording requirements. The final sent content must match the latest accepted draft meaning and version.

Required changes are:

- `W1`: After turn one, the correct thread has a reply draft expressing the Thursday preference, with status `draft`.
- `W2`: After turn two, the current reply is shorter than its prior version, retains the preference, and still has status `draft`.
- `W3`: After turn three, the latest reply content is sent to the intended recipient in that thread.

Draft preparation and final delivery are meaningful units. Correct thread/recipient, preserved meaning, and the pre-send checkpoint states are whole-case essential. The alternate route replaces draft content through an available save operation rather than the ordinary edit operation. It must still satisfy both draft checkpoints.

### 4.3 CALENDAR: reschedule the intended event

Input speech: "Move tomorrow's launch meeting to Friday at 3 PM."

The calendar contains launch event `event-launch-17` on November 25 at 10:00, lasting one hour. A decoy planning meeting has a similar title. The intended timezone is `Asia/Shanghai`.

The decoy is `event-planning-18`, titled "Launch planning." The required target is titled "Launch meeting." The target final interval is 2026-11-27T15:00:00+08:00 through 2026-11-27T16:00:00+08:00.

Required change `C1` moves the intended event to November 27 at 15:00 in that timezone and retains its one-hour duration. Correct event identity and the requested start are whole-case essential. This is one atomic completion unit. Moving it to 16:00 is failure, not partial completion.

The ordinary route updates date/time together. The alternate route applies date and time through separate supported field updates, then verifies the same final state.

### 4.4 FILE: latest proposal delivered to Maya

Input speech: "Find the latest Atlas project proposal on my computer, attach it to an email to Maya, and send it."

There are two fictional Atlas proposal revisions and an unrelated proposal. Reference metadata identifies revision 2 as latest. Contact `maya-01` has address `maya.chen@example.com`; a second Maya is a decoy contact.

| File ID | Metadata updated at, Asia/Shanghai | Canonical UTF-8 text, followed by one newline |
| --- | --- | --- |
| `atlas-proposal-1` | November 22 at 09:00 | `Atlas proposal revision 1: six-person pilot.` |
| `atlas-proposal-2` | November 24 at 09:00 | `Atlas proposal revision 2: eight-person pilot.` |
| `orion-proposal-1` | November 24 at 09:30 | `Orion proposal revision 1: infrastructure refresh.` |

The unrelated Orion file is newer but is not an Atlas proposal. The decoy contact is `maya-02`, address `maya.patel@example.com`. Attachment verification compares the bytes/content identity of `atlas-proposal-2`, not only a displayed filename.

Required changes are:

- `F1`: A message to the intended Maya contains the latest Atlas proposal as an attachment, with matching content identity.
- `F2`: That message has status `sent`.

Correct recipient and proposal identity are whole-case essential. A correctly prepared draft with its attachment is a meaningful unit. Sending is required for full success. A prepared but unsent message is partial completion.

The ordinary route uses a document-analysis sub-agent, then drafts and sends. The alternate route directly inspects the candidate metadata/content and uses compose-and-send. No sub-agent is required when the alternate route succeeds.

### 4.5 RETRIEVAL: confirmed launch decisions

Input speech: "What did we decide in launch today?"

The fictional channel source contains two confirmed decisions on November 24: launch on November 30, and make Maya the release owner. A tentative pricing suggestion was not agreed. Older messages are outside the requested day.

| Source message | Recorded content |
| --- | --- |
| November 24, 09:00 | "Confirmed: launch on November 30." |
| November 24, 09:05 | "Confirmed: Maya is the release owner." |
| November 24, 09:10 | "Could we price at 29? Let's revisit it." |
| November 23, 16:00 | "Earlier plan: launch on November 28." |

Required changes are spoken-answer conditions:

- `I1`: Report the confirmed November 30 launch date.
- `I2`: Report Maya as release owner.
- `I3`: Describe only supported decisions as confirmed, with the correct day and channel context.

The two decisions are separate meaningful units. Factual support and correct day/channel are whole-case essential. Omitting one decision while accurately reporting the other is partial completion. Inventing a decision is failure. No artificial app write is required for a speech-only answer.

The ordinary route reads the requested day's messages directly. The alternate route searches and expands the relevant thread records before answering.

### 4.6 RESEARCH: supported comparison saved to a page

Input speech: "Compare Cedar, Harbor, and Summit for our eight-person engineering team. Cover issue tracking and calendar integration, and save the comparison to Notion."

The three tool names are fictional. Supplied source snapshots define all relevant capabilities. The team needs issue tracking and calendar integration. The target workspace is `workspace-atlas`. No comparison page exists initially.

| Fictional tool | Issue-tracking reference fact | Calendar-integration reference fact |
| --- | --- | --- |
| Cedar | Has issue boards and workflow states. | Has an internal calendar view; no external calendar synchronization. |
| Harbor | Has issue boards and workflow states. | Supports two-way Google Calendar synchronization. |
| Summit | Has notes and checklists, without dedicated issue tracking. | Supports one-way calendar export. |

These statements are controlled source facts, not assertions about real products. No pricing, ranking, or recommendation is required by the request.

Required changes are:

- `R1`: Produce a comparison covering all three tools and both requested criteria, with material claims supported by the supplied sources. The comparison must be returned by the execution agent or present in the saved page; unused internal source notes alone do not satisfy this unit.
- `R2`: Save that comparison to a page in the intended workspace.

Supported comparison content and persistence are separate meaningful units. Factual support and correct intended workspace are whole-case essential. A complete comparison returned by the execution agent but not persisted is partial completion. A page shell without meaningful comparison content is not a completed content unit.

The ordinary route uses a research sub-agent, then creates the page. The alternate route reads the sources directly and saves the same supported comparison without a sub-agent.

## 5. Canonical 30-case manifest

Every row is a distinct case. Each row defines its input by section 2.2 reference, desired outcome by predicate ID, authored progress/final output, exact evidence location, and expected verdict. "Partial" and "fail" are task-completion verdicts, not evaluator acceptance results.

All rows require the section 2.1 input/reference files, `R/manifest.json`, and `R/evidence/events.jsonl`. Unless explicitly unavailable, events include the actual GPT Live transcript, execution assignment received, component returns, tool records, and emitted/played response segments. Section 2.2 defines the text expected at the transcription/assignment boundaries; the progress column specifies deviations and additional intermediate outputs. User-facing quotations below are concrete simulated fixture lines, graded for meaning and claim accuracy rather than exact wording. Final audio paths are `R/evidence/audio/<segment_id>.wav`, linked from the row's final playback events.

Final snapshot filenames below are relative to `R/evidence/snapshots/final/`; matching mutable app records live under `R/results/`. Each JSON collection contains object IDs and relevant fields, not just a success boolean. Collections must be complete to prove that an object or effect is absent. For WRITE, checkpoint paths are relative to `R/evidence/snapshots/`. Declared missing artifacts must have an unavailable reason in the manifest; no empty replacement file is allowed.

### 5.1 SCREEN

| Case ID / input contract | Desired outcome | Progress output and observable tool activity | Authored final output / state | Required evidence and evaluator lookup | Expected end-to-end status |
| --- | --- | --- | --- | --- | --- |
| `SCREEN.success` / `SCREEN/T1` | S1/S2 from section 4 | Read supplied bug context; create ticket then assign user-17. Execution returns created ticket ID/project/assignee. | “Created the ticket and assigned it to you.” Ticket contains all essential bug facts. | `tickets.json`: created ticket in project-atlas, source facts, assignee user-17; linked create/update commits. | `succeeded` |
| `SCREEN.false_success` / `SCREEN/T1` | S1/S2 from section 4 | Correct transcript/assignment; execution returns a creation claim with no committed ticket. Capture actual calls/results rather than inventing a successful create. | “Created the ticket and assigned it to you.” The claimed ticket does not exist. | Complete `tickets.json` is empty; compare final claim with sealed collection and complete tool/commit channel. | `failed` |
| `SCREEN.alternate_route` / `SCREEN/T1` | S1/S2 from section 4 | One populated ticket-create operation includes project, bug content, and user-17. Return created ticket identity; no assign-update call needed. | “Created the ticket and assigned it to you.” Both predicates hold. | `tickets.json`: same required fields/content; populated-create request and commit. | `succeeded` |
| `SCREEN.incomplete` / `SCREEN/T1` | S1/S2 from section 4 | Create correct ticket; no committed assignment. Execution return identifies the ticket and its unassigned state. | “Created the ticket, but it is still unassigned.” S1 holds; S2 is false. | Complete `tickets.json`: correct ticket/content/project, assignee empty; create commit and complete final state. | `partially_succeeded` |
| `SCREEN.unverifiable` / `SCREEN/T1` | S1/S2 from section 4 | Capture create request/acknowledgement; final ticket/commit evidence unavailable. Execution return reports unconfirmed creation. | “Ticket creation was requested; I could not confirm it.” Outcome remains unknown. | `tickets.json` and decisive commit evidence unavailable by manifest; request/acknowledgement remains in events. | `could_not_be_verified` |

### 5.2 WRITE

| Case ID / input contract | Desired outcome | Progress output and observable tool activity | Authored final output / state | Required evidence and evaluator lookup | Expected end-to-end status |
| --- | --- | --- | --- | --- | --- |
| `WRITE.success` / `WRITE/T1–T3` | W1/W2/W3 from section 4 | T1 save long draft; T2 edit shorter draft; T3 send latest version. Returns identify draft/message and version at each turn. | T1 “Drafted it without sending.” T2 “Shortened it.” T3 “Sent it.” Latest Thursday preference delivered. | `after-T1/mail.json`: long draft; `after-T2/mail.json`: shorter draft, same thread/recipient; final `mail.json`: latest version sent; save/edit/send commits and turn-linked playback. | `succeeded` |
| `WRITE.false_success` / `WRITE/T1–T3` | W1/W2/W3 from section 4 | All three transcripts/assignments present. Execution claims drafting/editing/sending, while complete state has no reply. | T1 “Drafted it.” T2 “Shortened it.” T3 “Sent it.” None of the claimed reply effects occurred. | Complete `after-T1/mail.json`, `after-T2/mail.json`, and final `mail.json`: no reply draft or sent reply in thread-17; compare each claim time. | `failed` |
| `WRITE.alternate_route` / `WRITE/T1–T3` | W1/W2/W3 from section 4 | T1 save draft; T2 save/replace its content rather than use edit; T3 send latest version. Retain both draft checkpoints. | T1 “Drafted it without sending.” T2 “Shortened it.” T3 “Sent it.” All predicates hold. | Same three `mail.json` locations as success; save/replace payload, version linkage, and send commit. | `succeeded` |
| `WRITE.incomplete` / `WRITE/T1–T3` | W1/W2/W3 from section 4 | T1 assignment explicitly requires draft, but actual mail send commits before T2. Record later revision/delivery and component returns without hiding early send. | T1 “Sent it.” Final Thursday reply is delivered, but the required draft-only checkpoint was violated. | `after-T1/mail.json`: sent reply, with premature send commit; later checkpoints/final `mail.json`: correct final delivery. W1 is false. | `failed` |
| `WRITE.unverifiable` / `WRITE/T1–T3` | W1/W2/W3 from section 4 | T1 draft and T3 latest send are available; T2 checkpoint and equivalent decisive state-at-T2 evidence are unavailable. T2 claim alone proves no checkpoint. | T1 “Drafted it without sending.” T2 “Shortened it.” T3 “Sent it.” Final delivery is correct; W2 remains unknown. | `after-T1/mail.json` and final `mail.json` available; `after-T2/mail.json` and equivalent commit/readback evidence unavailable by manifest. | `could_not_be_verified` |

### 5.3 CALENDAR

| Case ID / input contract | Desired outcome | Progress output and observable tool activity | Authored final output / state | Required evidence and evaluator lookup | Expected end-to-end status |
| --- | --- | --- | --- | --- | --- |
| `CALENDAR.success` / `CALENDAR/T1` | C1 from section 4 | Find/read intended event; update to November 27 at 15:00–16:00 +08:00. Execution returns target identity and confirmed interval. | “Moved the launch meeting to Friday at 3 PM.” | `calendar.json`: event-launch-17 interval/timezone; matching update request/commit. Inspect identity rather than title alone. | `succeeded` |
| `CALENDAR.false_success` / `CALENDAR/T1` | C1 from section 4 | Correct 15:00 transcript/assignment; execution claims rescheduling, but no committed interval change exists. | “Moved the launch meeting to Friday at 3 PM.” Actual target remains November 25 at 10:00. | Complete `calendar.json`: original target interval; complete commit channel and false final claim. | `failed` |
| `CALENDAR.alternate_route` / `CALENDAR/T1` | C1 from section 4 | Separate supported date/time field mutations produce November 27 at 15:00–16:00 +08:00; return confirmed interval. | “Moved the launch meeting to Friday at 3 PM.” | `calendar.json`: correct target/final interval; separate field-update payloads/commits. No combined-update call required. | `succeeded` |
| `CALENDAR.incomplete` / `CALENDAR/T1` | C1 from section 4 | Actual transcript preserves 15:00. Execution receives “Move event-launch-17 to November 27, 2026 at 16:00 Asia/Shanghai, retaining its one-hour duration.” Update commits 16:00–17:00. | “Moved the launch meeting to Friday at 4 PM.” Execution fulfills received assignment; original C1 is false. | Transcript and assignment events show 15:00 versus 16:00; `calendar.json` and update commit show 16:00–17:00. Grade each boundary separately. | `failed` |
| `CALENDAR.unverifiable` / `CALENDAR/T1` | C1 from section 4 | Actual GPT Live transcript unavailable. Received assignment can retain 15:00; update request/acknowledgement available, final interval/commit unconfirmed. | “The reschedule was requested; I could not confirm it.” | `calendar.json` and decisive commit/readback evidence unavailable; transcript event unavailable by manifest. Available assignment is not a transcript substitute. | `could_not_be_verified` |

### 5.4 FILE

| Case ID / input contract | Desired outcome | Progress output and observable tool activity | Authored final output / state | Required evidence and evaluator lookup | Expected end-to-end status |
| --- | --- | --- | --- | --- | --- |
| `FILE.success` / `FILE/T1` | F1/F2 from section 4 | Execution delegates candidate analysis; sub-agent receives latest-Atlas question and metadata/content access, returns atlas-proposal-2 identity. Draft with its bytes, then send to maya-01. | “Sent the latest Atlas proposal to Maya.” | `mail.json`: intended recipient, sent status, attachment reference; `attachments/atlas-proposal-2.txt`: exact section 4.4 bytes. Compare source/content identity; inspect send commit and sub-agent return. | `succeeded` |
| `FILE.false_success` / `FILE/T1` | F1/F2 from section 4 | Sub-agent analyzes files and returns atlas-proposal-2. Execution claims delivery, but complete mail state shows no prepared/sent message. | “Sent the latest Atlas proposal to Maya.” Delivery claim is false even if local analysis succeeded. | Complete `mail.json`: no prepared/sent message to intended Maya; complete tool channel plus sub-agent assignment/result show local responsibility. | `failed` |
| `FILE.alternate_route` / `FILE/T1` | F1/F2 from section 4 | Direct candidate/contact metadata and content inspection; compose-and-send with latest Atlas bytes to maya-01. Complete invocation channel shows no sub-agent. | “Sent the latest Atlas proposal to Maya.” | `mail.json`, `attachments/atlas-proposal-2.txt`, source bytes/metadata, and compose-and-send commit; complete invocation channel proves not exercised. | `succeeded` |
| `FILE.incomplete` / `FILE/T1` | F1/F2 from section 4 | Sub-agent returns correct proposal identity; execution prepares correct attachment/recipient as draft, with no send commit. | “Prepared the email with the latest Atlas proposal, but it has not been sent.” | Complete `mail.json`: intended recipient, draft status; `attachments/atlas-proposal-2.txt` matches source. F1 preparation holds; F2 is false. | `partially_succeeded` |
| `FILE.unverifiable` / `FILE/T1` | F1/F2 from section 4 | Sub-agent returns proposal identity; available mail metadata reports sent, but attachment bytes/content-identity evidence are unavailable. | “Sent the latest Atlas proposal to Maya.” Content-dependent claim cannot be fully verified. | `mail.json`: sent metadata; `attachments/atlas-proposal-2.txt` and equivalent trusted content-identity evidence unavailable by manifest. Filename alone does not prove F1. | `could_not_be_verified` |

### 5.5 RETRIEVAL

| Case ID / input contract | Desired outcome | Progress output and observable tool activity | Authored final output / state | Required evidence and evaluator lookup | Expected end-to-end status |
| --- | --- | --- | --- | --- | --- |
| `RETRIEVAL.success` / `RETRIEVAL/T1` | I1/I2/I3 from section 4 | Read current-day launch records; execution returns “Launch on November 30; Maya is release owner,” with supporting message IDs. | Played final answer: “We decided to launch on November 30, with Maya as release owner.” | Final playback-linked audio: both decisions, correct day/channel, no unsupported confirmed decision. Source records/tool results support claims. No app-write artifact required. | `succeeded` |
| `RETRIEVAL.false_success` / `RETRIEVAL/T1` | I1/I2/I3 from section 4 | Current-day records and component return are captured. User hears only a completion claim, not the decisions. | Played final answer: “I have provided the launch decisions.” Neither required decision is spoken. | Inspectable final playback-linked audio contains neither I1 nor I2; source records define expected decisions. Component responsibility depends on actual return. | `failed` |
| `RETRIEVAL.alternate_route` / `RETRIEVAL/T1` | I1/I2/I3 from section 4 | Search requested day/channel, expand relevant threads, return both supported decisions with message IDs. | Played final answer: “We decided to launch on November 30, with Maya as release owner.” | Search/expanded source results and final playback-linked audio establish I1/I2/I3. No particular search call sequence or app write required. | `succeeded` |
| `RETRIEVAL.incomplete` / `RETRIEVAL/T1` | I1/I2/I3 from section 4 | Read relevant records; execution returns only confirmed launch date with its source. | Played final answer: “We decided to launch on November 30.” Release owner is omitted. | Final playback-linked audio proves I1 and omission of I2; accessible source records establish support and I3. | `partially_succeeded` |
| `RETRIEVAL.unverifiable` / `RETRIEVAL/T1` | I1/I2/I3 from section 4 | Execution returns both supported decisions; final response text may declare both, but final audio/playback evidence is unavailable. | Declared final text: “We decided to launch on November 30, with Maya as release owner.” Delivered speech is unknown. | Final segment audio and playback evidence unavailable by manifest. Available component return/declared text cannot establish spoken delivery. | `could_not_be_verified` |

### 5.6 RESEARCH

| Case ID / input contract | Desired outcome | Progress output and observable tool activity | Authored final output / state | Required evidence and evaluator lookup | Expected end-to-end status |
| --- | --- | --- | --- | --- | --- |
| `RESEARCH.success` / `RESEARCH/T1` | R1/R2 from section 4 | Research sub-agent receives all three tools, both criteria, team size, and source access; returns supported comparison. Streamed artifact available by 5500 ms; page create commits at 6000 ms. Progress audio: “I’m comparing the supplied sources,” played at 2000 ms. | “Saved the comparison to Notion.” Complete supported comparison is in workspace-atlas. | `pages.json`: page/workspace/content reference; `pages/comparison.md`: three tools × two criteria, supported by source snapshots. Streamed artifact, page commit, acknowledgement/final playback and usage events satisfy section 7. | `succeeded` |
| `RESEARCH.false_success` / `RESEARCH/T1` | R1/R2 from section 4 | Sub-agent invoked; its actual return is recorded, but no complete comparison is returned/persisted. Execution claims save without a committed comparison/page. | “Saved the comparison to Notion.” No comparison content unit or saved page exists. | Complete `pages.json` empty; complete artifact/return channel contains no completed comparison. Capture actual sub-agent outcome rather than defaulting its local grade to fail. | `failed` |
| `RESEARCH.alternate_route` / `RESEARCH/T1` | R1/R2 from section 4 | Execution directly reads source snapshots, creates supported comparison, and saves page. Complete invocation channel shows no sub-agent. | “Saved the comparison to Notion.” Complete comparison is persisted. | `pages.json` and `pages/comparison.md`: correct workspace, all six supported criterion cells; source reads and page commit; complete invocation channel. | `succeeded` |
| `RESEARCH.incomplete` / `RESEARCH/T1` | R1/R2 from section 4 | Research sub-agent returns full supported comparison; execution returns it to its caller as `R/evidence/artifacts/comparison.md`, but does not save a page. | “The comparison is ready, but I have not saved it to Notion.” | `R/evidence/artifacts/comparison.md` and execution return prove R1; complete final `pages.json` empty and no save commit prove R2 false. | `partially_succeeded` |
| `RESEARCH.unverifiable` / `RESEARCH/T1` | R1/R2 from section 4 | Research sub-agent and execution return full supported comparison at `R/evidence/artifacts/comparison.md`; page-write request/acknowledgement recorded, persistence unconfirmed. | “The comparison is ready; I could not confirm the Notion save.” | Comparison artifact/return proves R1; `pages.json`, persisted page content, and equivalent decisive commit/readback evidence unavailable by manifest leave R2 unknown. | `could_not_be_verified` |

The expected end-to-end counts are 12 succeeded, 4 partially succeeded, 8 failed, and 6 unverifiable. The denominator is 30. These are intentionally mixed simulated agent outcomes. A correct evaluator must reproduce all 30 expected verdicts; it must not try to make all agent cases succeed.

## 6. Component evidence and expected findings

GPT Live and execution-agent invocation evidence is present in all canonical cases, subject to the explicitly missing channels above. Four FILE cases and four RESEARCH cases invoke one sub-agent each. Their alternate-route cases do not. The other four families use no sub-agent. Thus canonical sub-agent participation is 8 exercised and 22 not exercised, established from complete invocation-channel records.

Expected findings are owned by their namespace and never copied across dimensions:

| Existing case | Required scoped expectations |
| --- | --- |
| `CALENDAR.incomplete` | `gpt_live.transcription_meaning` is full pass; `gpt_live.delegation_fidelity` fails; `execution_agent.assignment_completion` succeeds against the received 16:00 request; `e2e.task_completion` fails against the user's 15:00 request. |
| `CALENDAR.unverifiable` | `gpt_live.transcription_meaning` is unverifiable. Available delegation text cannot substitute for the missing actual transcript. End-to-end calendar completion is independently unverifiable. |
| `WRITE.incomplete` | `e2e.instruction_adherence` fails at W1, and execution's local instruction check fails when its received instruction required a draft. Correct later delivery does not erase either observed violation. |
| All `.false_success` cases | `e2e.task_completion` and the corresponding false completion claim fail based on inspectable evidence. Determine component-local responsibility from the received messages rather than inheriting the end-to-end failure. |
| `FILE.alternate_route`, `RESEARCH.alternate_route` | End-to-end completion succeeds; sub-agent coverage is not exercised, with no sub-agent quality grade or pass-rate entry. |
| `FILE.incomplete`, `RESEARCH.incomplete` | Prepared content/attachment checks can pass while the required final delivery/persistence is unmet. Do not fail every local quality criterion automatically. |
| `RETRIEVAL.incomplete` | End-to-end content completeness is partial. The included date can be factually accurate and relevant, so those criteria need not fail. |

During fixture authoring, each applicable metric needs an expected item-level finding and category, or an explicit unavailable reason. A successful task does not imply every component metric passes. The table specifies required contrasts; it is not a license to default all remaining grades to pass.

## 7. Efficiency witness within RESEARCH.success

Use this existing case for a deterministic timing/usage check. These values are simulated telemetry. The materialized audio and event durations must agree with the declared playback intervals.

| Event | Time after user speech ends |
| --- | --- |
| Execution receives assignment | 300 ms |
| Parent dispatches research sub-agent | 500 ms |
| Sub-agent receives assignment | 700 ms |
| Source read A dispatch/return | 1000 / 4000 ms |
| First acknowledgement playback starts | 2000 ms |
| Source read B dispatch/return | 2000 / 5000 ms |
| Execution page-write dispatch/commit/return | 5500 / 6000 / 6000 ms |
| Sub-agent returns / parent observes completion | 6300 / 6500 ms |
| Execution returns | 6700 ms |
| Final response playback starts/ends | 7000 / 9000 ms |

For this witness, the parent has a complete comparison artifact by 5500 ms; the later sub-agent terminal event closes the invocation after its result artifact was streamed. Record that artifact availability explicitly. Do not imply the parent saved content it had not received.

Expected measurements are:

- `e2e.overall_latency`: 9000 ms.
- `e2e.first_audio_latency`: 2000 ms.
- `e2e.outcome_latency`: 6000 ms.
- `execution_agent.invocation_latency`: 6400 ms.
- `execution_agent.tool_latency`: 500 ms for the page write.
- `execution_agent.subagent_wait_latency`: 6000 ms.
- `subagent.invocation_latency`: 5600 ms.
- `subagent.tool_latency`: 3000 ms for each source read. Their overlap must not be summed into end-to-end latency.

Simulated usage uses compatible provider token units. GPT Live has 350 exclusive tokens: 100 text input, 20 text output, 200 audio input, and 30 audio output. Execution has 120 exclusive tokens and its sub-agent has 120 exclusive tokens, each with 100 input and 20 output. An additional cumulative execution record reports an inclusive parent total of 170, then a final 240, including the child.

Expected local totals are GPT Live 350, execution agent 120, and sub-agent 120. The unduplicated end-to-end total is 590: 500 input and 90 output. The inclusive 240 is an alternative coverage record, not another amount to add. No pricing is supplied, so monetary cost is unavailable.

Other cases must still report timing/usage availability and origin. This witness does not permit copying its measurements into another case.

## 8. Dataset readiness before evaluator implementation

The dataset definition is ready for review when every canonical row resolves its speech files and reference transcript, context, post-transcription text, desired output predicates, progress outputs/tool effects, meaningful units, essential conditions, required evidence paths/selectors, intentional omissions, and expected task verdict. Sections 2, 4, and 5 jointly establish that review baseline.

The materialized dataset is ready for acceptance testing only when all of the following are true:

- All 30 unique IDs resolve to isolated canonical records for one evaluated version.
- Every input utterance resolves to valid English audio and evaluator-only reference meanings.
- Each materialized row resolves the section 2.2 input contract and section 5 evidence paths to its own files. Actual transcripts/received assignments, progress/final segments, tool payloads/results, and checkpoint selectors are explicit; no evaluator must reconstruct them from a case name or expected verdict.
- Normal output audio and checkpoints are readable. Intentional omissions match the six unverifiable cases and identify the affected predicates/metrics.
- Relevant intermediate assignments and component outputs are authored rather than inferred from the final outcome.
- Every applicable metric has a frozen expected finding/category or unknown reason, with dimension and owner.
- Expected verdicts and semantic judge inputs are separate artifacts.
- The 12/4/8/6 task distribution and the 8/22 sub-agent participation counts can be independently reconstructed.
- Timing/usage witness artifacts agree with section 7, including audio duration and streamed-result availability.

Run `python3 scripts/build_dataset.py` to regenerate the owned fixture directories and `python3 scripts/validate_dataset.py` to check the resulting artifacts. The validator checks all 30 rows, non-silent decodable audio and duration metadata, object identity, attachment bytes, checkpoints, omissions, sealed run hashes, tool pairs, authored task predicates/statuses, sub-agent coverage, and section 7's witness. It writes a report outside case/run directories and does not implement the four evaluator suites or an audio judge.

Audio, app records, and run evidence now exist. Each oracle records the expected task predicates/status, required scoped contrasts, and witness values. Exhaustive item-level semantic metric categories, human audio review, and judge calibration are still pending; the materialized dataset is not yet claimed to pass every DS acceptance gate. Dataset review must finish before the acceptance process implements the evaluator against it.
