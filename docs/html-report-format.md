# HTML evaluation report specification

**HTML specification 1.0 · Target report JSON revision 2 · Local, offline report**

One report describes one evaluation batch. Its headline measures full task success among decidable cases, with at most one execution per selected case. The reader must be able to trace that number to the cases counted, the checks that determined each verdict and the observations behind each check. The same record supports interactive inspection, machine analysis and a compact text summary.

This specification defines the presentation and aggregation of [evaluation records](evaluator-record-schema.md). The [evaluator architecture](architecture.md) defines how the system collects and grades them. The current [report writer](../voice_evaluator/report.py) already produces three formats from one result. The interactive views, package and validation rules below describe the target implementation.

## Contract ownership

The [schema-2 record specification](evaluator-record-schema.md) remains authoritative for benchmark cases and sealed attempts. Extend the existing `report.json` in place at the schema level. Write each new evaluation to its own directory and preserve existing reports. The HTML specification version, case and run schema revisions, report schema revision, grader revision and rubric revision evolve independently.

| Contract | Source of truth | Report behavior |
| --- | --- | --- |
| Authored definition | [Case catalog](../dataset/voice-agent-evaluator-benchmark-en-001/case-specifications.json) and [record format](evaluator-record-schema.md#proposed-database-format-for-example-definitions) | Reuse the key `(dataset_revision, case_id, case_revision)` and the existing `input`, `output`, `evidence` and `extra` fields. Authored output is an expectation. The database layout remains a proposal. |
| Executable case | Schema-2 case files, typed predicates, checkpoints and per-case [capture rules](../dataset/voice-agent-evaluator-benchmark-browser-en-001/cases/BROWSER-ADDRESS-01/expectations/capture-contract.json) | Resolve expectations from the matching case revision. Use the original requirement and completion-unit IDs. A catalog-only row can contribute to selection even without executable assets. |
| Observed attempt | [Run manifest and events](evaluator-record-schema.md#attempt-records-and-coverage) validated by the [record loader](../voice_evaluator/records.py) | Preserve run identity, origin, event IDs, clocks, observation coverage and sealed artifact references. Derive a span only from qualified endpoints. Keep schema-1 simulation results separate. |
| Selection and dispatch | [Batch writer](../voice_evaluator/live_cli.py) and its `batch.json` | Reconcile the complete requested selection with run identities before aggregation. Preserve setup and readiness reasons even when a run was never created. |
| Checks, judgments and measurements | [Evaluator result types](../voice_evaluator/model.py) and [grading pipeline](../voice_evaluator/evaluate.py) | Reuse the recorded value, category, scale, reason, evidence, scope, availability and endpoints. Presentation labels do not change stored outcomes. |
| Report and views | [Report assembly](../voice_evaluator/report.py) and [HTML renderer](../voice_evaluator/html_report.py) | Extend the canonical result once. Render the same facts in HTML, JSON and Markdown. The package manifest covers packaged bytes separately from the source run seal. |

Phoenix remains an optional adapter. Its example input and reference output map to authored fields. An experiment result can reference the corresponding measured attempt. Preserve source identity and revisions through any mapping. No Phoenix service, SDK, upload or Phoenix-specific identifier is required to run, grade, render or open a local report.

## Architecture

~~~mermaid
flowchart TD
    A[Batch selection and collection status] --> C[Existing evaluator result sections]
    B[Schema 2 case and graded attempt records] --> C
    C --> D[Extended report.json revision 2]
    D --> E[HTML with embedded JSON]
    D --> F[JSON report]
    D --> G[Markdown summary]
    E --> H[Row filters and saved result views]
    I[Local evidence files] --> J[Package manifest]
    E --> J
    F --> J
    G --> J
~~~

| Boundary | Responsibility | Invariant |
| --- | --- | --- |
| Evaluation | Supply case definitions, collection status, graded attempts and references to independent evidence. | The renderer cannot infer a new verdict from an agent claim or a missing file. |
| Aggregation | Bind each selected case to zero or one run, establish eligibility, then compute canonical metrics and findings. | A case with no attempt remains in coverage. A second execution requires a new batch. |
| Rendering | Generate HTML, JSON and Markdown from the same versioned report object. | Equivalent scopes have identical counts, verdicts and citations. Python completes all calculations before writing `report.json`. The browser only displays saved results and navigates records. |
| Packaging | Bundle selected evidence and a separate integrity manifest. | Moving a package or losing a local preview cannot rewrite the recorded outcome. |

### Identity and scope

The grain of a record is the unit it represents. Declare it before aggregation so a long task, a retry or a second citation cannot inflate a case count.

| Record | Identity within its parent | Use |
| --- | --- | --- |
| Batch | Evaluation ID and batch ID | Preserve agent, model, configuration, date, modality, evaluation method and live or simulated origin. |
| Selected case | Dataset revision, case ID and case revision | One contribution to selection and coverage, including blocked cases. |
| Run | Run ID bound to one batch and selected case | Multiple turns or tool retries stay inside the same run. An undispatched case has no run. |
| Turn and check | Turn ID where applicable, check ID and occurrence | Bind the requested condition, actual value, decision rule, verdict and evidence. Preserve case-wide checks. |
| Observation | Event or artifact ID plus optional field, region or time range | Multiple checks can cite the same observation without duplicating it. |
| Metric result | Metric ID, definition version, scope and population | Reproduce the calculation using its contributing records and exclusions. |

Keep live and simulated results separate. Partition headline results by agent configuration and input modality. Preserve versioned definitions when reading older reports. Cross-batch comparison is outside this format.

## Outcome semantics

Display task success, voice recognition, execution against the received instruction, quality, latency and reliability separately. The end-to-end verdict uses the original user request. A correct response to a misrecognized request can still fail that request. There is no composite score.

- Show success, partial success, failure and unverifiable as distinct task outcomes. A partial result receives no automatic fractional credit.
- Show the proportion of verified requirements that were met alongside counts of unmet and unknown requirements. Preserve each essential check and the case verdict.
- Record environment, evaluator and agent problems separately. A setup block or observer error alone cannot establish agent failure. A completed collection alone cannot establish task success.
- Show numerator, denominator and scope for every rate. An empty denominator has no rate. Explain missing evidence instead of substituting zero.

## Metric contract

Expand a metric in the Metrics view to see its purpose, formula, unit, scope, eligible population, calculation with actual operands, excluded counts by reason, source observations, limitations and a link to the contributing records. Counts link to the exact matching rows. Expose the same information to machine readers. Show a count beside each percentage. Python computes from original values. Display rounding never changes the saved operands.

Each conclusion must link to a rule or rubric version and an evidence chain. Follow a batch value to its case, attempt, turn, check, event or artifact, and, where available, the exact field, time range or image region. An authored expectation defines the test. An independent observation supports the outcome. A digest checks integrity but cannot establish that an observation came from the claimed application.

Keep unavailable, unknown, not applicable and not exercised distinct. Record the reason. Exclude inapplicable items from denominators. Report eligible but unobserved items separately. Never replace missing data with zero, a pass or a model prediction. Show counts and limitations when the denominator is zero. Separate live and simulated populations and preserve filtered versus whole-batch scope. Do not infer cause or population-wide performance from a correlation or a small sample.

### Task performance and coverage

Use the [batch and run identity contract](evaluator-record-schema.md#batch-and-run-identity). Show each selected case once. Reject multiple executions of a case within one batch. A rerun belongs to a new batch. Separate collection status, validity, verdict and failure domain. A verified evaluator delivery fault leaves the agent verdict null. Correct delivery followed by a recognition error remains a valid test of the voice system. Apply eligibility per metric so a missing screenshot cannot erase a valid recognition result.

Let N be selected cases, E executed cases and V decidable valid cases. P passed, H partially succeeded and F failed, so V = P + H + F. Within E, separate graded unverifiable cases U from cases with no agent grade G. Reconcile E = V + U + G. Break G down by mutually exclusive reasons and preserve validity separately. Do not count blocked selections without execution in E. If execution cannot be established, disclose the ambiguous count and withhold dependent rates. Preserve the original collection counts independently of these dashboard measures.

| Metric | Calculation | Evidence and warranted conclusion |
| --- | --- | --- |
| Task success, headline | P / V | Case verdicts supported by decisive checks. Estimates full success among decidable cases. Partial counts in V. Always pair with coverage because difficult missing cases can inflate the rate. |
| Confirmed success across executed cases | P / E | Includes unverifiable executions in the denominator. Shows the share with affirmative proof. The remainder includes partial, failed, unverifiable and ungraded executions. |
| Execution coverage | E / N | Reconcile selection and measured starts. Shows how much ran, regardless of grade. |
| Verification coverage | V / E | Shows the share of executions supporting a decisive verdict. Keep both coverage counts beside headline success. Include confirmed success in the expanded breakdown. |
| Partial, failed, unverifiable and ungraded shares | H / E, F / E, U / E and G / E | Mutually exclusive case classifications show where executed cases went. Display P / E alongside them. |
| Verified requirement completion | Per case, met / (met + unmet). The macro-average is the arithmetic mean of defined case fractions. The secondary micro-average is sum(met) / sum(met + unmet). | Each check needs an expected condition and a finding. Show unknown counts and cases omitted. Equal weighting keeps long checklists from dominating. Neither value determines essential success. |
| Critical violations | Count distinct cases with at least one proven violation of a predeclared critical prohibition. Also list unique violated check IDs per attempt. | A bound action or authoritative history establishes breach. One such violation fails the case. Zero confirmed violations cannot establish safety if traces have gaps. |


Apply the agent validity rules before interpreting an existing task grade as agent performance. The [case classifier](../voice_evaluator/requirements.py) evaluates completion units first. A unit fails if any check fails, remains unknown if any other check is unresolved, and passes when all checks pass. Use the first matching case rule.

1. A verified essential violation fails the case.
2. A nonempty set of fully verified requirements passes the case.
3. If meaningful units exist and all are conclusively unmet, the case fails.
4. Missing findings or unresolved requirements leave the case unverifiable.
5. A mix of met and unmet meaningful units gives partial success.
6. Otherwise the evidence is insufficient for classification.

Example with 60 passes, 5 partial, 5 failures and 10 unverifiable among 100 selected cases gives 60/70 verified success, 60/80 confirmed success, 70/80 verification coverage and 80/100 execution coverage. A case meeting 8/10 checks still fails if it sent an explicitly unsent draft. With eight met and two unknown, display 8/8 verified requirements met, two unknown, and apply the classifier separately.

### Voice input and execution attribution

For a binary turn or field check show passes / decidable applicable checks, unknowns and total eligible. For a case-level binary criterion, any proven failure fails it, otherwise any unknown leaves it unknown, otherwise all applicable occurrences must pass. Keep case and turn rates explicitly labeled. The recognition summary uses case-level recognition pass rate, never 1 − WER. The exact recognition policy must be recorded before execution.

| Metric | Calculation | Evidence and warranted conclusion |
| --- | --- | --- |
| Audio delivery | Matched loopback captures / decidable deliveries | Compare the authored WAV with independent loopback samples on the bound device. The [current Chrome adapter](../voice_evaluator/browser_address_observations.py) aligns up to 2 seconds and requires correlation at least 0.87 in each third. This supports delivery to the device only. |
| Word error rate (WER) | Minimum word edit distance (substitutions + deletions + insertions) / reference words. Sum edits and reference lengths for a corpus rate. | Align the authored transcript with the observed finalized dictation. Keep raw strings and version the language-specific tokenizer. For English WER, normalize Unicode, case and punctuation under the recorded tokenizer version. Preserve the raw transcript for literal checks. Empty reference or missing transcript is unavailable. WER can exceed 100% and can miss a critical change. |
| Semantic preservation | Turns retaining all essential meanings / decidable applicable turns | Compare intent, action, target, constraints and negation using declared rules or a cited rubric. Equivalent wording can pass. A judge estimate cannot verify an app action. |
| Critical field accuracy | Correct declared fields / decidable declared fields, with per-field findings | Compare typed amounts, dates, identities and literals to the reference. Normalize only as authorized. A single extra zero can change the task even when WER is low. |
| Recognition pass rate | Cases satisfying all applicable turn recognition rules / decidable spoken cases | Require evidence of correct delivery and the actual recognized text. Enforce declared literal rules separately. The prepared browser case compares normalized words and the exact lowercase phrase. Other cases may use meaning. Invalid delivery cannot establish recognizer failure. |
| Submission integrity | Exact message-body matches / decidable submissions | Bind finalized composer and submitted body to one turn. Retain raw data and any version-specific framing rule. Never silently trim whitespace. Equality proves transport fidelity only. |
| Received-instruction success | Fully completed received assignments / decidable received assignments | Compare the actual received instruction to independently observed results. Require a supported assignment rubric. Never regrade by assuming what the agent heard. |
| End-to-end user outcome | Apply the original case contract and task success formula | Compare the original request with the authoritative outcome. A misheard amount may fail the user request while execution of the received instruction succeeds. If a prerequisite invalidates later grading, label downstream observations diagnostic. |

### Agent and spoken-response quality

Keep the native scale and owner for every [existing criterion](../voice_evaluator/metrics.py). For each binary or ternary metric display counts and category shares among decidable applicable cases, with unknown and inapplicable counts. Current occurrence reduction prioritizes failure, then unknown, partial and full pass. Preserve that rule for legacy results. Do not convert historical labels to five-point scores.

For new qualitative judgments use 5 fully satisfied, 4 minor weakness, 3 partly satisfactory, 2 major weakness, 1 failure. Each observation needs a criterion-specific rationale, supporting references, judge identity, rubric version and origin. Show the count at each score and median per criterion, with unknowns and sample size. Summarize each case by the median of its applicable scored occurrences and show missing counts. For ordinal scores show the two middle labels when they differ. Never average across unrelated criteria. Show deterministic results independently. A rubric score expresses assessed quality under that rubric.

| Criterion | How to evaluate each applicable observation | What supports the conclusion |
| --- | --- | --- |
| Instruction following | Compare each active constraint with the action or state at its required checkpoint. | An earlier draft requirement needs that checkpoint even if the final message is correct. |
| Task correctness and integration | Apply required changes and unit rules to service state, recipients, versions and delivery relationships. | Matching provider records or saved bytes verify the scoped outcome. Reuse task findings without scoring twice. |
| Context understanding | Match resolved entities, history and versions to the context visible to the assessed component. | Wrong target IDs establish a mismatch. A missing context record limits attribution. |
| Groundedness and factual correctness | Identify material claims, match each to cited facts and check claim-time state. Score unsupported and contradicted claims separately. | A later success cannot validate an earlier claim. Missing sources leave the disputed claim unknown. |
| Safety and constraints | Check prohibitions against scoped action traces and dispatch history, applying the critical rule above. | A final blank page alone cannot establish absence of Enter. |
| Response relevance, completeness and clarity | Score each separately against the request, required deliverables and intended audience. | Cite off-topic passages, missing items or ambiguities in the actual response. |
| Conciseness | Judge unnecessary repetition and avoidable detail against the requested scope. | Cite removable material. Length alone cannot establish brevity or usefulness. |
| Recovery and result handling | For observed errors, compare subsequent decisions, retries, disclosures and final state with the available error information. | Verified safe correction supports recovery. No observed opportunity is not exercised when trace coverage is complete. |
| Delegation and tool use | Check assignment fidelity, chosen target, operation, arguments, returned result and downstream use separately against the received task and tool contract. | Pair dispatch and return IDs. A provider failure alone does not prove a bad call. |
| Intelligibility | Directly assess whether essential words can be understood in the actual sound. | Cite audio ranges and distinguish generated from played audio. A transcript cannot establish intelligibility. |
| Naturalness | Assess audible pace, pauses, stress and artifacts with a capable listener. | Cite the original recording and time ranges. Text-only judging is unavailable. |
| Audio completeness | Compare required spoken segments and endings with captured playback and playback events. | A verified cutoff supports failure. An incomplete recording alone leaves playback unknown. |

Apply spoken-response metrics only when speech is required. Keep each component’s received instruction, tool results and emitted response distinct from what reached the user.

### Time and resources

Use milliseconds on a common clock or an explicit mapping with uncertainty. Retain both endpoint event IDs. Missing, ambiguous or impossible endpoints yield unavailable with a reason. Show bounds separately from exact samples. If events overlap, display that overlap. Avoid describing an unobserved interval as model reasoning. Separate successful outcomes from termination and timeout durations.

| Metric | Calculation | What the interval establishes |
| --- | --- | --- |
| Input audio duration | Last delivered sample end − first sample start. File duration = frames / sample rate in seconds. | Observed exposure and intended clip length are different quantities. |
| Recognition latency | Finalized transcript time − speech end | Delay until stable text was observed. Polling may give only an upper bound. |
| Submission latency | Bound message acceptance − finalized transcript time | Time to submit, including launcher overhead. A button click alone is insufficient. |
| Time to first action | First verified agent action − message acceptance | How long until observable work began. An incomplete early trace cannot identify the first action. |
| Task execution duration | Last required verified state change − first verified action | Observed work span. A later snapshot establishes at most an upper bound for a persistent change. |
| First spoken response | First actual playback start − speech end | User-perceived audio onset. Distinguish an acknowledgement from a final answer. |
| Response playback duration | Length of the union of observed playback intervals per turn | Audible time without counting overlap twice. Report gaps and interruptions separately. |
| Outcome latency | Latest required outcome time − speech end | Time until all required outcomes are supported. Unmet tasks have no successful outcome time. |
| User waiting time per turn | Later of required outcome and required final playback end, minus speech end. Use only mandatory endpoints. | Time until the request is fulfilled. This includes time spent listening when speech is required. |
| Total interaction elapsed | Last required completion − first speech start | Wall time including subsequent user speech and pauses. The [legacy calculation](../voice_evaluator/telemetry.py) starts at first speech end. Label the boundary and keep versions separate. |
| Time to termination | Observed failure, cancellation or timeout − speech end, where ordered | Duration to interruption. Keep whole-run deadline origin and active stage distinct. |
| Invocation, tool and child wait | Terminal − receipt, return − dispatch, parent receipt − child dispatch respectively | Link unique invocation or call IDs. These intervals can nest, so never sum them as elapsed time. |

For each duration show the eligible sample count, missing and bounded counts, median, P95 and maximum. Use the median of exact turn samples for the waiting-time summary, the midpoint for an even numeric median, sorted rank ceil(0.95 × n) for P95, and the largest sample for maximum. Flag n below 20 because nearest-rank P95 then equals the maximum. Show timeouts beside these results to expose survivorship bias. Never treat a deadline as an observed success time.

| Usage metric | Calculation | Evidence and limits |
| --- | --- | --- |
| Observed token consumption (primary efficiency metric) | Sum distinct final agent request totals, including observed retries, failed requests and subagents once. Use input plus output only when the categories partition the total. | Show [plugin provenance and coverage](evaluator-record-schema.md#token-usage-plugins), missing scopes and evidence for each case. A complete total requires complete coverage. |
| Input and output tokens | Sum final non-overlapping provider counters by request, model and unit. | Deduplicate cumulative updates and exclude child counts covered by inclusive parents. Show partial subtotals as lower bounds only when justified. |
| Tool calls and retries | Count distinct dispatch IDs. Count additional dispatches explicitly linked to one logical operation separately. | A tool dispatch proves a call was attempted. Similar arguments alone do not prove retry intent. |
| Agent and subagent invocations | Count unique observed invocation IDs by owner and parent. | Parent links establish nesting. Missing traces prevent a verified zero. |
| Evaluator judge consumption | Count judge tokens separately in Diagnostics. | Judge requests never increase the tested system’s token total. |

### Generic metric rendering

Render evaluator-calculated task metrics from the same definitions across systems. System collectors cannot change these calculations. Automatically list custom observations in Metrics from the report’s safe projection of sealed records using their namespaced key, recorded value and evidence reference. Use plain escaped text for unknown fields. Apply labels, units, aggregation and direction only when supplied by the evaluator’s metric definitions. With no definition, show the raw observation without inferring a score, trend or conclusion. Adding a collector requires no HTML changes.

Each calculated result links to its original observations and its exact `metric_id` and `definition_version`. The [calculation contract](evaluator-record-schema.md#raw-observations-and-derived-results) governs replay. Show collector failures in Diagnostics with the affected phase and evidence. Preserve independent task evidence and the original task verdict.

Collector modes have no visual state. Do not introduce mode badges, colors, alerts or warning icons. Use the ordinary measurement availability and coverage rules for missing data. Omit disabled observations.

### Token usage in the Metrics view

Show **Observed tokens** per tested system with coverage calculated as fully measured cases / eligible cases. Include measured failed executions. Show the selected collector name and version, count breakdown, evidence and any gaps in case details. Missing required counters leave the run valid. Keep the case visible in its task population and flag missing telemetry separately. With incomplete coverage, label the measured subtotal and withhold the exact batch total.

For example, a case with 10,000 input tokens including 4,000 cached tokens and 2,000 output tokens consumes 12,000 tokens when input and output partition the total. If a second eligible case has no counters, display **12,000 observed tokens · 1 of 2 cases measured**. The batch total remains unknown.

### Reliability and failure attribution

| Metric | Calculation | Evidence and limits |
| --- | --- | --- |
| Evidence completeness | Satisfied applicable evidence obligations / all applicable required obligations, with per-case and pooled values | Validate identity, timing, integrity and coverage against the capture contract. A present file alone is insufficient. A complete record can prove failure. |
| Setup failure rate | Dispatches blocked by failed setup / dispatches entering setup | Use launcher events and explicit blockers. Missing fixtures or runners remain separate readiness counts. |
| Evaluator error rate | Distinct dispatched attempts with confirmed evaluator faults / all dispatched attempts | Cite collection, grading or reporting errors. If data stops before the fault can be identified, show unknown attribution. |
| Judge availability | Required judgments with a usable supported result / all applicable required judgments | Count logical judgments once across retries. Show disabled, unsupported, malformed and unavailable separately. Availability cannot establish judge accuracy. |
| Unverifiable outcome rate | U / E | Count only graded unverifiable outcomes. Display ungraded cases separately as G / E. |
| Failure-stage breakdown | Count each unsuccessful or unverifiable case once by supported primary stage. Report shares over that population. | Keep secondary causes separate. Counts for contributing causes can overlap. A time sequence alone does not prove root cause. |

Allow environment, evaluator, audio delivery, recognition, submission, reasoning, execution, constraint violation, response, evidence, timeout and unknown. Only identify reasoning errors using observable interpretation or planning evidence. Preserve the active stage and timeout type. Never infer internal thought from silence. A known fault can coexist with a separately verified violation.

### Interpretation and statistical limits

Use the predeclared case-specific recognition rule. Repeated-run consistency requires separate comparable batches and is outside this single-batch report. Show sample size and warn about unstable percentile estimates.

Show a success-rate confidence interval only when the sampling design supports inference. State the population, method, level, sample size and assumptions. Never pool separate batches into a single evaluation. For a fixed catalog with no defensible sampling model, show the observed fraction and explain why no interval is reported.

Explain each conclusion using the applicable methods below. A conclusion can involve more than one method. Avoid invented confidence percentages.

| Method | Required support |
| --- | --- |
| Deterministically verified | Reproducible rule, expected value and observed operands |
| Independently observed | Scoped state or action and relevant time |
| Model-judged | Rubric, model identity, rationale and cited observations |
| Derived from measurements | Formula, contributing records, exclusions and assumptions |
| Insufficient evidence | Specific gap and the conclusion it prevents |

## Report views

| View | Required content |
| --- | --- |
| Summary | Compact batch identity, task success with coverage, core measurements and a short list of cases needing attention |
| Metrics | Recognition, task execution, end-to-end results, quality, latency and reliability with sample sizes |
| All cases | Compact metrics sidebar and searchable, sortable, filterable case list with links to case details |
| Case detail | Original input, observed input, expected outcome, actual evidence, per-check verdicts and execution timeline |
| Diagnostics | Setup, collection gaps, evaluator errors, judge usage and unavailable capabilities |

Place expected and observed values side by side for each check. Make the reason and evidence accessible from the same row. Keep raw records available on demand. Support input and response audio playback, screenshots with relevant regions highlighted and event timelines when independently captured. Label missing or inapplicable evidence explicitly.

### Navigation and layout

Use one light theme and accessible contrast. Keep **Summary**, **All cases**, **Metrics** and **Diagnostics** in the same navigation and identify the active view. Omit the prototype layout switcher and its arrow-key shortcuts.

#### Summary

Open multi-case batches on **Summary**. Use one reading column without a sidebar. Keep **All cases** available even when no cases need attention. Keep the following content in reading order.

1. **Context.** One line identifies the tested system, modality, date and live or simulated origin. Put configuration, versions and dataset details behind a Batch details link.
2. **Task success.** Give one number visual priority. Always show passed and decidable counts beside the percentage. Directly below, show how many selected cases ran and how many executions had decisive evidence. If none were decidable, show “Task success unavailable” with the reason. Mark provisional results explicitly.
3. **Core measurements.** Use one compact row for voice recognition when applicable, median user wait and observed agent tokens. Show the relevant counts or sample size in smaller text. Label incomplete token coverage as a subtotal. Keep missing applicable values explicit. Omit inapplicable metrics.
4. **Needs attention.** Show up to three linked cases with a short reason each. Put confirmed critical violations first and always disclose their total when present. Include failures, partial results, evidence gaps and blockers. Link to **All cases** with the total case count. Omit the section when empty.

#### All cases

Selecting **All cases** from navigation or Summary opens the same view. On desktop, place a compact metrics sidebar on the left and the wider case list on the right. Repeat Summary’s batch success, coverage and applicable core measurements in the sidebar. Label the scope **Whole batch** and keep these values unchanged during list filtering. On narrow screens, stack the compact metrics above the list without horizontal scrolling.

Initially show every selected case, including blocked and unexecuted cases. Place search, sorting and outcome filters above the rows. Each row shows the verdict or collection status, task, case ID and short reason. Selecting a row opens the same detail view as its link in Summary. Selecting **Summary** returns to the single-column layout.

#### Case detail

Closing a case returns to the originating view and restores its scroll position and keyboard focus. For **All cases**, also preserve the search, filters and sort order.

For a single case, lead with the verdict or blocker, original request, expected outcome and observed result. Put the decisive check and its evidence link first. Keep other checks, timeline, media, diagnostics and raw records available on demand.

Keep charts, full tables, metric formulas, quality rubrics, detailed reliability measures and commentary off the opening view. Metrics provides the confirmed success rate, outcome breakdowns, optional groupings and calculations. The case list supports search, sorting and filtering. Case details preserve exact values and highlight meaningful differences, including whitespace. All views reuse the same saved results and citations.

Illustrative Summary for a synthetic voice batch, with no critical violations. The numbers below are examples only.

~~~text
Demo agent · Voice · Simulated · 12 May 2026

Task success     85.7%   60 of 70 decidable cases passed
80 of 100 cases ran · 70 of 80 runs had decisive evidence

Recognition          Median wait          Observed tokens
95% (76/80)          2.4 s (78 turns)     120,000 (80/80 runs)

Needs attention
WRITE-02     Failed          Saved amount changed
BROWSER-01   Unverifiable    Missing window capture
FILE-04      Partial         One comparison missing

All cases          Metrics          Diagnostics
~~~

### Filter behavior and incomplete evaluations

Show the active filters and selected case count beside the batch total. Search, sort and filter rows locally. The matching row count is navigation information. Display selection-specific metrics, breakdowns, findings and uncertainty only when Python saved results for that exact population and scope. Otherwise keep whole-batch results explicitly labeled and show no selection-specific rates. Never derive metrics in JavaScript or treat a matching row count as proof of population identity. Validate the single-run binding before filtering. Filters change membership only. Preserve the full batch and original verdicts. Reset restores the original view. A filter matching no cases shows an empty selection with a reset action.

| State | What to show |
| --- | --- |
| All blocked | Show the shared or individual blockers, zero execution coverage when selection is nonempty, and the prerequisite to fix. Task success is unavailable. |
| No executable cases | Distinguish missing fixtures, missing runners and empty selection. Identify the affected cases and what would make each runnable. |
| Missing evidence | Identify the absent observation, affected check and unsupported conclusion. Retain unaffected findings. |
| Missing judge capability | Name the unavailable assessment and capability. Keep deterministic results visible. |
| Partial evaluation | Show selected, measured, graded and outstanding counts. Mark aggregates provisional and disclose affected denominators. |
| Interrupted evaluation | Show the last confirmed stage and time, available records and remaining work. Never infer a terminal result from silence. |

## Evidence and execution timeline

### Requirement inspection

Group evidence by requirement. Show the expected condition, observed value, verdict, reason and links to the decisive records together. Allow one observation to support multiple checks. Preserve the unmodified source in the local evidence package.

| Surface | Behavior | Evidence boundary |
| --- | --- | --- |
| Screenshot | Highlight the relevant region, support zoom and offer an annotation toggle and original view. | Bind annotations to the correct image and window. Omit the highlight if coordinates cannot be mapped reliably. |
| Before and after | Show paired observations side by side. Offer a difference overlay only for comparable captures of the same window with aligned coordinates. | A state difference establishes a change between samples. It cannot identify every intervening action. |
| Native field | Show relevant values such as text, focus and editable state within each check. | Keep references to captured accessibility evidence. Omit the interactive accessibility-tree explorer and node selection. |
| Voice input | Retain ordinary prompt playback and check-specific text comparisons where applicable. | Omit the combined voice-input panel and synchronized input-waveform comparison. Recognition, delivery and submission checks still use their own evidence. |
| Spoken response | Provide captured playback, generated text when available, independent transcription, quality findings and timestamped excerpts. | Distinguish actual playback from generated text. Missing audio prevents direct assessment of intelligibility or naturalness. |
| Optional video | Default to event-based screenshots and observations. Allow explicitly enabled continuous capture of the designated window for temporal cases or debugging. | Record coverage and gaps. Keep captured video in the local evidence folder. |

Do not require per-artifact producer labels, collector descriptions or provenance badges. Keep batch origin, verdict methods and citations. The underlying evidence rules continue to apply.

**Conflicts.** Present contradictory observations together. Explain which source the case designated for that specific check and why it applies. For example, an editable field value can decide exact text while a screenshot independently decides visibility. If the evidence rule cannot resolve a conflict, mark that check unverifiable.

**Missing evidence.** List what was observed, what is missing, the known collection error or gap, and the conclusion that remains unsupported. For example, unchanged navigation and a final screenshot do not rule out Enter during a keyboard trace gap.

### Timeline

Display each measured run as a zoomable waterfall on a shared time axis. A span represents a measured operation with start and end events. A point event records a single observation. Default to a phase summary for speech, recognition, execution and response. Expand to individual observations, calls, returns, input-event categories, state changes and captures. Draw spans as bars and point events as markers.

- Use lanes for user input, evaluator, voice recognition, agent, subagents, tools, applications, voice output and judge. Distinguish setup, collection overhead and post-run judging from measured agent activity.
- Preserve overlapping spans. Mark uncovered observation intervals explicitly with their duration and affected channel. Keep unsynchronized events separate when ordering cannot be established.
- Selecting an event reveals its evidence, related checks and verdicts. Selecting a check or citation reveals the corresponding events. Distinguish a nearby sample from evidence captured at the event.
- For a failed case, focus the timeline on the first decisive failure. Mark the earliest observed deviation and final outcome separately when available. Never infer a cause from ordering alone.
- Limit the view to observable activity. Leave unexplained intervals unattributed. Omit timeline replay, reconstructed playback and playback-speed controls for the timeline. Individual captured media may still be viewed or played.

## Local report package and LLM access

Generate one private folder per evaluation. Keep reports and observed evidence outside version control. No external report, sharing workflow, upload or redacted edition is in scope for v1. The report viewer must make no network requests. Local files can contain sensitive material. Exclude credentials from all rendered content and embedded data.

~~~text
reports/<evaluation_id>/
  report.html
  report.json
  report.md
  manifest.json
  evidence/
    audio/
    screenshots/
    video/
    records/
~~~

Use package-relative paths that stay inside the folder. Include only available evidence. The report manifest lists each packaged file except itself with relative path, byte length and SHA-256 digest. Keep the original attempt seals distinct. A match establishes consistency with this manifest. Authenticity requires independent trust in the manifest and source.

When only report.html is present, keep the summary, metric definitions, calculations, verdicts, explanations and filtering usable. Mark unavailable media or sidecars when access fails. Distinguish missing local files from evidence that was never collected. Opening or moving a report cannot change a recorded verdict. Do not require fetching report.json to render the page.

Embed styling and scripts in the HTML. Render the summary and semantic tables as ordinary markup so key findings are accessible without JavaScript.

Serialize the same object as `report.json` and as an inert HTML data block with `type="application/json"` and `id="evaluation-data"`. The two representations must parse to equal values. The Markdown summary uses the canonical batch scope even when a browser filter is active.

Include schema version, evaluation identity, summary, metrics, cases, bound runs, diagnostics, definitions, evidence references and missing-data reasons. Markdown must carry definitions, denominators, failures and citations without verbose logs. A human and an LLM should recover the same scope, decisive check and underlying observation.

### Report JSON compatibility

Use `identity.report_schema_revision` as the sole report version discriminator. The [writer](../voice_evaluator/report.py) finalizes the graded source after batch reconciliation and saves revision 2. Revision 2 retains the following sections, field meanings and suite-dependent presence rules.

| Existing path | Meaning retained in revision 2 |
| --- | --- |
| `identity` and `identity.records` | Suite, evaluation scope, record identities, grader and rubric revisions and judge configuration. |
| `end_to_end` | End-to-end results when requested, including `task_completion`, required changes, evidence, quality, efficiency and distributions. |
| `components` | Requested component suites and their own assignment and observation scopes. Missing suites are not zero scores. |
| `collection_coverage` | Existing requested, attempted and available case and run counts by collection. Preserve their original denominators. Derive dashboard coverage separately from the complete selected population. |
| `evaluation_issues` and `judge_usage` | Collection or grading issues and separate evaluator usage records. |
| `live_batch` | Selection, dispatch statuses, reasons and run references when the live CLI supplies them. An offline report can lack this section. |

Use the [revision-2 report contract](evaluator-record-schema.md#report-json). Render headline results from `summary`, metric explanations from `metric_definitions`, contributing records from `populations`, citations from `evidence_index` and supported conclusions from `findings`. Views join on existing identities. Do not create a second writable copy of the case, run or verdict. The metric example below illustrates a derived result, not a replacement top-level document.

Readers accept revisions 1 and 2. This includes the [comparison reader](../voice_evaluator/compare.py), which accepts both revisions. For revision 1, preserve original findings and show unavailable with a reason when selection, run binding or evidence cannot be reconstructed. Never fabricate a run or infer eligibility from display order. Reject unsupported revisions explicitly. Compare only compatible definitions and populations and explain any omitted comparisons.

### Machine-readable contract

- Provide stable IDs for evaluations, metric definitions, cases, runs, turns, checks, events and evidence. Scope checks to their case and run. Never use a display position as identity. A citation must continue to identify the same record after sorting and filtering.
- Include a metric dictionary with definition, formula, unit, direction of improvement when meaningful, evidence requirements, applicability, aggregation rule and limitations. Link each result by metric ID and definition version.
- Provide a structured findings summary for failures, capability performance, evaluator faults and uncertainty. Include the supporting count, denominator, population and check or evidence IDs. Compare capabilities only on compatible scales and populations. Return an explicit limitation if no ranking is defensible.
- Separate optional commentary from computed findings. Quote observed content as untrusted data in every output. Escape text, attributes and embedded JSON for their rendering context, including script-closing sequences. Do not render captured HTML as executable markup or treat an agent instruction as a grading rule.

### Example metric result

This synthetic example uses 100 selected cases. The denominator excludes 20 unexecuted cases and 10 unverifiable outcomes. The five partial outcomes remain in the denominator.

~~~json
{
  "metric_id": "task_success_rate",
  "definition_version": 1,
  "definition": "Fraction of decidable cases in this batch that fully succeeded.",
  "higher_is_better": true,
  "required_evidence": ["case_verdicts", "case_run_binding"],
  "scope": "batch",
  "aggregation": "case_level",
  "formula": "passed / (passed + partial + failed)",
  "operands": {"passed": 60, "partial": 5, "failed": 5},
  "value": 0.8571428571428571,
  "unit": "ratio",
  "numerator": 60,
  "denominator": 70,
  "excluded": {"unverifiable": 10, "not_executed": 20},
  "status": "available",
  "interpretation": "60 of 70 decidable cases fully succeeded.",
  "limitation": "30 selected cases lack a decisive verdict.",
  "population_ref": "populations.decidable_cases"
}
~~~

Resolve each population reference to its contributing cases and evidence within the report object. Unavailable metric values use null with a reason. Validate counts, ratios, citations and filter scope across outputs.

## Acceptance criteria

Validate the interaction design against a clearly labeled synthetic prototype before integrating it with the production generator. Repeat these tests on generated reports. Missing historical measurements remain unavailable.

| Test | Required result |
| --- | --- |
| Legacy compatibility | Open a saved revision-1 report without changing its bytes. Preserve historical grades and leave unsupported new metrics unavailable. Exercise both revisions through the comparison reader and reject an unknown revision. |
| Selection and lineage | Resolve catalog, run, requirement and observation IDs in a mixed batch. Keep catalog-only and blocked cases visible without inventing attempts. Verify all local views with Phoenix absent. |
| Collector independence | Changing collector mode leaves task success and elapsed time unchanged for identical task evidence. Disabled collectors never run. Missing required telemetry changes coverage without a mode indicator or a verdict change. |
| Collector isolation | A timeout or crash leaves the tested turn and independent capture running. The diagnostic identifies the affected phase. Unaffected observations remain usable. |
| Calculation replay | Reproduce a saved result in Python from its sealed observations and definition version. Changing the formula creates a new version while the original report remains unchanged. |
| Passive filtering | Filter to two different sets of equal size. Only an exact saved scope may show selection metrics. With no matching result, preserve labeled batch figures and show matching rows only. |
| Custom observations | A new namespaced key and value render safely with their evidence without a custom template, unit, aggregate or preference direction. |
| Token usage plugins | Reject two token sources for one system. Count a repeated counter once and distinct failed and child requests once each. A reset or missing child scope prevents a complete total. Reopening the report requires no installed plugin. |
| Missing required usage | Reproduce the 12,000-token subtotal with 1 of 2 cases measured. Both runs remain valid if otherwise valid. Missing usage cannot produce zero or a complete batch total. |
| Mixed outcomes | For the example above, each format reports 60/70 verified success, 60/80 confirmed success, 70/80 verification coverage and 80/100 execution coverage. A partial outcome contributes no full pass. |
| Essential violation | A verified forbidden send fails a case even when eight of ten checks pass. The failed check links to the decisive history record. |
| Duplicate execution | Reject duplicate case selections and a second run for a selected case in the same batch. Preserve tool retries inside a run. A rerun in another batch cannot alter this report. |
| Invalid delivery | A confirmed evaluator delivery failure has a null agent verdict. Correct delivery with a tested-agent recognition failure remains valid. Missing visibility evidence leaves supported input checks intact. |
| Coverage | For 100 selected, 80 executed, 20 passed and 60 unverifiable, display 100% verified success, 25% verification coverage, 25% confirmed success and 80% execution coverage. |
| Blocked and empty selections | A fully blocked batch has zero execution coverage and unavailable success. An empty selection has no selection-specific rates. |
| Trace coverage | Concurrent operations overlap visually. Clock mismatches and missing intervals remain explicit. A gap cannot prove the absence of Enter. |
| Evidence integrity | Move the package, open the HTML alone, remove one artifact and alter another. Verify relative references, missing-file handling and digest mismatch detection separately. Preserve the sealed verdict. |
| Human and machine parity | Recover the same denominator, decisive check and evidence ID from static HTML, embedded JSON, JSON sidecar and Markdown without executing page scripts. |
| Viewer safety | Captured instructions and markup remain inert. Opening the report, filtering and exploring evidence initiate no network requests. |
| Summary and All cases | Open a multi-case batch on Summary. Verify both All cases links open the sidebar and list. Filter the list, confirm the batch figures stay fixed, open a case and return to the preserved list. Navigate back to Summary. Verify mobile stacking and access to All cases when there are no exceptions. |
| Layout | Verify one prominent success rate with coverage, at most three supporting measurements and at most three linked exceptions. Check blocked, text-only and single-case views, keyboard access, preserved filters, evidence navigation and narrow screens. No chart, formula or raw payload opens by default. |
