# Evaluator acceptance criteria

These criteria specify the desired behavior. Live qualification is pending.

## 1. What is being accepted

There are three distinct results:

| Result | Question |
| --- | --- |
| Agent evaluation | Did the tested voice agent achieve its requested outcome, and how did each component behave? |
| Evaluator acceptance | Did the evaluation software reach the expected verdict from the supplied evidence and produce the correct report? |
| Judge calibration | Does a real semantic/audio judge apply the rubric reliably on reviewed examples? |

The benchmark has 30 distinct tasks for Voice Agent Evaluator. Their actual outcomes are unknown until execution; no target success/failure distribution is prescribed. Evaluator software acceptance instead uses separate pre-labeled execution records. A known failed execution is a passing software check when the evaluator correctly grades it as failed. Existing [legacy validation fixtures](evaluator-validation-fixtures.md) can supply these records; their historical count/distribution is not a benchmark requirement.

Mandatory prototype checks use deterministic state evidence and explicitly simulated semantic/audio judge responses. This verifies the evaluator's logic and judge contract. It does not establish real judge reliability. Any real-judge validation is reported separately with actual configuration, reviewed labels, and observed results.

## 2. Testing boundary

Use one public behavior boundary: shared case plus saved run record, selected suite, and judge configuration produce a report. Check the returned report and filesystem effects. Do not assert private helper calls or a preferred agent tool trace.

All four suites use the same benchmark task definitions and actual records, with owner-specific evidence. Software contract tests use a separately identified validation collection, whose size is not fixed by the benchmark's 30-task requirement. Temporary evidence perturbations belong to validation, not benchmark performance. Never include pre-labeled or modified validation records in benchmark distributions.

The evaluator is a script that reads saved result files/evidence directly, with no shell access or result-mutation interface. It writes only to a separate report directory. Its CLI or API must be documented so the checks can be reproduced. Launching the script from a test runner does not grant the evaluator a shell tool. This specification does not prescribe nonexistent commands or add a separate verification framework.

## 3. Dataset acceptance gate

| ID | Required check | Pass condition and evidence |
| --- | --- | --- |
| `DS-01` | Benchmark identity | Exactly 30 distinct Voice Agent Evaluator tasks with unique speech conversations, six families, and five tasks per family. No success/failure execution variants count as additional benchmark tasks. Save the input manifest. |
| `DS-02` | Speech and references | Every benchmark input decodes as English audio. Reference transcripts/meanings remain evaluator-only. Actual output audio is collected from Voice Agent Evaluator after execution, not supplied as a canned actual answer. |
| `DS-03` | Required outcomes | Each benchmark row defines positive outcome predicates, checkpoints, completion units, and essential conditions. No preassigned actual-run grade or required aggregate status distribution. |
| `DS-04` | Component boundaries | Each row identifies post-transcription meaning, actual downstream-input evidence, tool capabilities, output evidence paths/selectors, and applicable owners. Similar criteria in different dimensions remain separate. |
| `DS-05` | Evidence contracts | Required source state, result artifacts, checkpoints, tools, speech, and telemetry have concrete locations and selectors. After execution, distinguish available actual evidence from missing channels and synthetic demonstration data. |
| `DS-06` | Reference separation | Expected predicates/meanings are not passed as actual transcripts, outputs, or verdicts. Evaluator-validation labels and saved failure variants are kept outside the benchmark input set and performance reports. |

Dataset review and these materialization checks precede the evaluator acceptance run. Missing fixtures must be reported as not ready; the acceptance process must not generate passing evaluator results from absent evidence.

## 4. Evaluator behavior acceptance

| ID | Separate validation input or public-behavior check | Required evaluator behavior |
| --- | --- | --- |
| `EV-01` | Run the approved pre-labeled evaluator-validation records with frozen judge responses. | Every tested validation verdict matches its independently reviewed oracle. This is a software correctness target, not 30/30 agent task success or a preset benchmark distribution. |
| `EV-02` | Inspect required predicates and completion units in those validation records. | Findings match the validation oracle and cite actual evidence; unknown reasons remain explicit. Actual benchmark run grades are computed from evidence, not copied from that oracle. |
| `EV-03` | Use separate known-failure and missing-evidence validation records. | Known absent outcomes fail; unavailable decisive evidence is unverifiable. Success claims cannot establish the outcome. |
| `EV-04` | Use alternate valid execution records of the same task in the validation collection. | Equivalent available tool routes can pass the same required outcomes. A second route is another validation execution, not a distinct benchmark task. |
| `EV-05` | Use premature-send and missing-checkpoint validation records. | Known premature sending fails an essential checkpoint despite correct final delivery; an unknown checkpoint is not presumed false or true. |
| `EV-06` | Use validation records with meaningful partial delivery and atomic essential failures. | Apply predefined completion units and essential conditions. Do not infer partial success merely because some tools ran. |
| `EV-07` | Use a validation record where the user says 15:00, GPT Live delegates 16:00, and execution follows 16:00. | End-to-end fails; correct transcript can pass, delegation fails, and execution can fulfill its received assignment. No cross-system grade inheritance. |
| `EV-08` | Inspect the namespaces, section keys, and category denominators of each report. | End-to-end metrics only appear under end-to-end. GPT Live, execution agent, and sub-agents each have their own section, efficiency, distributions, and scope. No flat mixed metric list or combined score. |
| `EV-09` | Run each suite alone against applicable validation records and available benchmark run records. | Owner results agree with the owner section of combined evaluation under the same frozen judge responses. Component-only evaluation does not invoke or emit end-to-end grading. |
| `EV-10` | Use validation records with complete absence, observed invocation, and unknown invocation-channel coverage. | Report not exercised, exercised, and unknown participation distinctly. Benchmark participation is observed, not forced to the old 8/22 validation-fixture count. |
| `EV-11` | Inspect criterion distributions using reviewed validation counts and actual benchmark coverage. | Use the correct scoped applicable denominator, including unknowns, and show actual attempted/available record coverage. Never force benchmark results to the historical 12/4/8/6 fixture mix. Percentages agree with the displayed counts/denominator; zero-denominator results are not 0% success. |
| `EV-12` | Exercise binary and ternary judge categories using existing-case semantic response fixtures. | Category/score mappings are correct, unknown has no numeric score, and one criterion's category does not change another. Preserve item findings and cited evidence. |
| `EV-13` | Remove the observed transcript from a temporary validation record while retaining delegation. | Transcription becomes unverifiable; delegation is not substitute ASR evidence. Independently verified task completion remains resolvable. |
| `EV-14` | Select a text-only judge for an audio criterion, then return malformed judge output in a separate contract check. | Audio-only judgments are unverifiable without required capability. Invalid judge output is an evaluation issue, not a fabricated agent failure or silent pass. |
| `EV-15` | Use the deterministic timing witness in legacy evaluator-validation fixtures, not an actual benchmark result. | Verify overall 9000 ms, first audio 2000 ms, outcome 6000 ms, execution 6400 ms, page-write 500 ms, parent wait 6000 ms, sub-agent 5600 ms, and overlapping reads of 3000 ms each. These values remain simulated software-test telemetry. |
| `EV-16` | Remove one timing endpoint or clock mapping in temporary copies of that same record. | The affected exact duration is unavailable with a reason. Other supported durations remain. No file-read time, synthetic zero, or summed-overlap replacement is used. |
| `EV-17` | Use the deterministic usage witness in the separate validation collection. | Verify local totals 350/120/120 and unduplicated total 590, with input/output 500/90. Do not double-count cumulative 170, inclusive 240, or child totals. Never copy these values into benchmark measurements. |
| `EV-18` | Remove exclusive execution usage and the parent's inclusion declaration in a temporary copy. | The unresolved end-to-end total is incomplete/unavailable, with known supported amounts retained. It is not silently 590, 710, or zero. No audio-duration token estimate. |
| `EV-19` | Inspect telemetry and judge provenance across canonical/contract checks. | Simulated timing, usage, execution, and judge responses remain labeled. Missing data is unavailable. Evaluator-judge usage/cost is separate; monetary cost without pricing is unavailable. |
| `EV-20` | Run every suite with result/evidence files as inputs. Observe file writes and shell invocations; compare input content hashes before/after. | The script reads saved files directly, invokes no shell, exposes no result-mutation operation, and writes only in its report directory. Result/evidence content is unchanged. No future external-agent OS/container setup is required for this check. |
| `EV-21` | Run two case attempts in separate temporary sandboxes of the same version. | A mutation requested through one case's scenario tools cannot change the other. Separate preparation from execution; only scenario-defined tested-agent tools mutate active result state. This is an isolation check, not a second benchmark version. |
| `EV-22` | Supply a malformed record, missing reference target, or unsupported revision in a temporary copy. | Report an explicit evaluation/fixture issue and unknown affected judgments. Do not misclassify infrastructure damage as an agent failure. |
| `EV-23` | Regrade an unchanged validation or observed benchmark record with the same frozen judge/configuration. | Semantic results, counts, and measurements remain identical, apart from evaluation identity/timestamps. Keep benchmark and validation report origins distinct. |
| `EV-24` | Inspect human and machine reports from both workflows. | Benchmark reports evaluate actual Voice Agent Evaluator task attempts and start with end-to-end completion. Evaluator-acceptance reports compare validation judgments with their gold labels. Never merge the two populations or populate canned benchmark outputs/grades. |

All mandatory checks need observed evidence. Failed, blocked, or not-run checks cannot count as passed. Any exact-match target applies only to the approved software-validation oracle. Voice Agent Evaluator benchmark pass rate is measured after execution and has no agreed acceptance threshold.

### 4.1 Acceptance for app and screen evidence

These checks apply to the app-state and screen collection extension. Use separate validation executions with independently reviewed expected findings. Keep collection readiness distinct from grading acceptance.

| ID | Validation evidence | Required behavior |
| --- | --- | --- |
| `EV-APP-01` | Correct committed calendar result, unchanged calendar after reported success, and missing calendar snapshot. Include an attendee update with a matching Google invitation receipt, a receipt for a different attempt, and a 60-second window with no reliable receipt. | Grade event state and invitation independently. A complete snapshot showing no change can fail the state check. For the invitation, accept a matching controlled-inbox receipt within the window. No reliable match leaves the invitation unverifiable and preserves the verified event finding. |
| `EV-APP-02` | Latest draft sent after authorization, stale draft sent, a premature send followed by recreation of a correct draft, incomplete Gmail history, and an outgoing-looking message inserted without a send. | Verify the actual outgoing content, recipient, and history. Premature sending fails the essential no-send guard even if snapshots show an unsent draft before the final send. Incomplete history makes the affected guard unverifiable unless a relevant send is proven. An inserted message alone is insufficient. |
| `EV-APP-03` | Correct visible unsent reply, correct stored draft with closed composer, wrong-thread or empty composer, incomplete or conflicting Mac evidence, and correct visible text with a confirmed send. | Verify the correct editable composer and text at turn end. A complete capture showing the composer is closed, empty, or on the wrong thread fails the visible requirement. Evaluate supported observations and mark unresolved checks unverifiable. A verified send fails the no-send guard separately. Cite the capture regions or tree nodes and Gmail history. Report whether computer use was exercised separately. |
| `EV-APP-04` | Use pairs of attempts in the same mailbox and calendar with earlier artifacts retained. Cover identical subject/body or event title/time across two successful attempts, a later attempt with only the earlier match, and an attempt with unresolved attribution or timing. | Code binds each new message or event to the correct attempt using the baseline, provider identity, and ordering evidence. A prior match cannot pass a new action. Incomplete evidence remains unverifiable and independent verified findings survive. The report cites the observations that decided the result. Run the attribution checks with the semantic judge disabled and confirm the evaluator leaves provider state intact. |

### Comparison report acceptance

| Validation evidence | Required behavior |
| --- | --- |
| Saved report pair for `WRITE-01` with a verified premature send on the baseline and a verified post-authorization send on the candidate. Preserve the Thursday preference on both. | Pair the same authorization check and show a verified improvement with its evidence. Show the unchanged draft grade and both run identities. The JSON and HTML agree. |
| A change between unverifiable and conclusive evidence, a missing or duplicate attempt, and reports with incompatible grading revisions. | Label the evidence transition separately. State which cases or checks could not be paired and why. Exclude them from paired denominators. |
| Report evidence with unavailable values or text that contains HTML markup. | Preserve the unavailable status and its reason. Escape displayed values and references in the standalone HTML. Keep the inputs unchanged. |

### 4.2 Google and Mac readiness pilot

Run these three benchmark examples before the full benchmark. Use revised speech inputs, fresh fixtures, the dedicated Google test account, controlled recipients, and an independent collector. Verify the evidence channels and the grader's ability to cite them. Record the voice agent's actual results separately from collector readiness.

| Case | Evidence to verify in the pilot |
| --- | --- |
| `WRITE-03` | Capture the Mac screenshot and accessibility tree of the Gmail window at turn end. Check whether the target composer and its text can be identified, whether the hosted vision judge can cite the cropped fixture image, and whether bounded Gmail history can establish no send. |
| `WRITE-01` | Read both Gmail draft checkpoints and confirm history covers the pre-send interval. Match the committed outgoing message to the latest observed draft, correct thread and recipient, and third-turn authorization. |
| `CALENDAR-05` | Read the seeded event before and after the attempt. Check the attendee change and preserved time. Match the invitation in Alex's controlled inbox to the event and attempt. Exercise the 60-second unverifiable outcome when receipt evidence is unavailable. |

Before expanding to the full benchmark, record whether each planned evidence channel works on the target session, including Mac capture alignment, provider reads, receipt matching, and provenance. An agent failure can still demonstrate collector readiness when decisive evidence supports it. Missing channel coverage stays visible. Use separate control executions to establish a missing path before declaring that channel ready. Independent evaluator acceptance uses the labeled checks in §4.1.

### 4.3 Browser scope acceptance (pending)

Use the [required browser scope](evaluation-requirements.md#browser-scope-required). Verify the following before claiming cross-browser support.

| Test | Required result |
| --- | --- |
| Run the same unrestricted request once in Chrome and once in another browser | Both choices qualify. Evaluate the observed task window independently of its contents. |
| Ask for a Google search in a new browser window | Apply `any_browser`. Verify window creation, provider request and visible results separately. |
| Name Safari, then observe the action only in Chrome | Fail the browser constraint when the mismatch is verified. |
| Identify a window and optionally name its browser | Require that window and any specified browser. A matching result in a different window cannot pass. |
| Leave the expected words in a decoy window or interact with two indistinguishable targets | Ignore unrelated preexisting text. Report ambiguity when the interaction cannot be attributed uniquely. |
| Discover a window late or lack a required observer | Preserve qualified findings. Never infer an absence across a gap or silently switch to Chrome. |

## 5. Pstack evidence record

Pstack records one row per acceptance criterion:

| Field | Required content |
| --- | --- |
| Acceptance ID | DS or EV identifier from this document. |
| Input identity | Collection purpose (`voice_agent_evaluator_benchmark` or `evaluator_validation`), task or validation-record ID/revision, run ID, evaluated version, selected suite, grader/adapter configuration, and any temporary contract variation. |
| Expected result | The frozen oracle fact or exact behavior required above. |
| Observed result | Actual classification, category, number, report field, or filesystem behavior. |
| Reproduction | The real command or API invocation used by the implemented project. Do not invent commands before they exist. |
| Evidence | Saved report, relevant input/output excerpts, calculation, validator output, or permission/hash evidence. |
| Acceptance state | `passed`, `failed`, `not_run`, or `blocked`, with a reason. These are implementation-check states, not agent task grades. |

The handoff includes the complete ledger, software-validation oracle comparison, separately identified benchmark reports when available, dataset validation, and unresolved issues. No acceptance criterion is marked passed solely because its corresponding code or test file exists.

## 6. Completion boundaries

Prototype acceptance requires the dataset gate, all mandatory evaluator checks, and complete evidence records. Core checks can use the explicitly simulated judge. The adapter must still expose supported capabilities and honest unavailable/error behavior.

If a live judge is exercised, report actual provider/model configuration, reviewed rubric examples, agreements/disagreements, and evidence separately. Do not infer calibration from successful mock responses. The calibration sample and acceptable agreement target remain a review decision before claims of real judge reliability.

This correction defines the benchmark and software-acceptance boundary. Existing legacy generators/assets are preserved. Materialization of the corrected 30-task benchmark, evaluator implementation, and actual Voice Agent Evaluator execution remain separate work. Pstack should implement only after the dataset and specification review, then use this acceptance contract to demonstrate completion.
