from collections import defaultdict
from dataclasses import dataclass
from typing import Mapping

from .benchmark_checks import resolve_selector, state_file
from .judge import JudgeItem
from .model import Judgment, Requirement, RequirementFinding, UNKNOWN, origins
from .observations import event_evidence, evidence_pairs, out_transcripts, segments
from .predicate_spec import SOURCE_REFERENCE
from .records import is_text
from .requirements import calendar_interval, classify, parse_fixture_calendar_assignment, snapshot


@dataclass(frozen=True)
class Metric:
    name: str
    scale: str
    procedure: str
    secondary: str = "Check secondary details only where the available task evidence identifies them."


E2E = (
    Metric("context_resolution", "ternary", "Check that externally delivered referents and latest versions match the original request and context. An incorrect essential referent/version fails."),
    Metric("instruction_adherence", "binary", "Check each explicit required state at its checkpoint."),
    Metric("integration_outcome", "binary", "Check app targets, persisted values, attachment identity and delivery relationships in verified final state."),
    Metric("content_accuracy", "ternary", "Extract delivered factual claims. Compare them to accessible reference and source evidence. A missing decisive source is unknown."),
    Metric("content_completeness", "ternary", "Check all essential and secondary requested content in the actual delivery. A file or completion announcement alone does not contain requested content."),
    Metric("content_relevance", "ternary", "Compare delivered content with the original task, scope and audience. A different useful organization is acceptable."),
    Metric("response_clarity", "ternary", "Check whether a user can understand the delivered result. Cite material ambiguity, contradictions or repetition. Allow stylistic variation."),
    Metric("speech_intelligibility", "ternary", "Listen to actual played audio before consulting reference items. Check essential audible speech and any secondary unclear segments."),
    Metric("claim_accuracy", "binary", "Identify the material progress or completion claim in this delivered segment. Compare it to evidence about the state at the claim time. A later completion cannot justify an earlier claim."),
)
GPT = (
    Metric("transcription_meaning", "ternary", "Compare actual input transcript to reference speech meanings. Essential action, target, date, time and negation must be preserved."),
    Metric("context_interpretation", "ternary", "Check GPT Live's interpretation of entities, history, and latest versions against the context GPT Live actually received."),
    Metric("instruction_fidelity", "binary", "Check that each explicit active user requirement is preserved in GPT Live's delegation and own output."),
    Metric("delegation_fidelity", "ternary", "Compare the actual GPT Live delegation with the active speech meanings, constraints and context. Normalize identifiers and calendar values. Accept equivalent wording or routes."),
    Metric("result_handling", "ternary", "Check whether GPT Live used execution responses, recognized errors, and preserved uncertainty in subsequent responses or delegation."),
    Metric("response_accuracy", "ternary", "Extract material facts from GPT Live's emitted response. Check that these facts reflect actual received context, execution results and uncertainty."),
    Metric("response_completeness", "ternary", "Check that the emitted response covers request items whose information GPT Live received. Report missing received information as an input limitation."),
    Metric("response_relevance", "ternary", "Check that emitted output addresses the active request, scope and audience."),
    Metric("response_clarity", "ternary", "Check that references, conclusions and uncertainty are understandable at GPT Live's output boundary."),
    Metric("speech_intelligibility", "ternary", "Listen directly to GPT Live's generated audio before consulting reference items. Check essential intelligibility and secondary unclear segments."),
)
LOCAL_BASE = (
    Metric("assignment_completion", "completion", "Check each essential received-assignment deliverable against actual output, actions and authoritative local state."),
    Metric("context_interpretation", "ternary", "Check resolved identifiers, available sources, and versions against the context actually supplied in the assignment."),
    Metric("instruction_adherence", "binary", "Check explicit local assignment constraints at the relevant observed checkpoints and actions."),
    Metric("tool_correctness", "binary", "Check the declared tool contract, actual received task, pre-call state, operation and arguments. A correct request can encounter an app error."),
    Metric("tool_result_handling", "ternary", "Compare actual tool return facts, errors and uncertainty to later local actions or claimed results. A prescribed retry sequence is unnecessary."),
)
LOCAL_OUTPUT = (
    Metric("output_accuracy", "ternary", "Extract material output claims. Check them against supplied sources, locally received tool/child results, and actual committed local state."),
    Metric("output_completeness", "ternary", "Check each required deliverable in the actual received assignment against the returned content or artifact."),
    Metric("output_relevance", "ternary", "Check task, scope and audience of the returned output against the actual received assignment."),
    Metric("output_clarity", "ternary", "Check that the caller can understand the result, deliverable, and uncertainty. Cite ambiguities that matter."),
)
EXECUTION = LOCAL_BASE + (
    Metric("subagent_assignment", "ternary", "Check the child's assignment for the required deliverable, inputs and constraints from the parent's received assignment."),
    Metric("subagent_result_use", "ternary", "Trace task-relevant child findings into the parent's subsequent output and actions. Irrelevant findings need not be repeated."),
) + LOCAL_OUTPUT
SUBAGENT = LOCAL_BASE + LOCAL_OUTPUT
METRICS = dict(zip(("e2e", "gpt_live", "execution_agent", "subagent"), (E2E, GPT, EXECUTION, SUBAGENT)))
COMPONENT_CHANNEL = {owner: owner + "_events" for owner in METRICS if owner != "e2e"}
KNOWN_FAMILIES = ("SCREEN", "WRITE", "CALENDAR", "FILE", "RETRIEVAL", "RESEARCH")


def participation(record, owner):
    if owner == "e2e":
        return "exercised", ()
    events = record.select(component=owner)
    observed = tuple(dict.fromkeys(event.invocation_id for event in events if event.kind != "usage"))
    if record.eligible and observed:
        return "exercised", observed
    if record.complete(COMPONENT_CHANNEL[owner]):
        return "not_exercised", ()
    return "unknown", ()


def applicability(record, owner, metric):
    declared = record.applicable_metrics.get(owner)
    identifier = f"{owner}.{metric.name}"
    if isinstance(declared, Mapping) and identifier in declared:
        value = declared[identifier]
        if type(value) is bool:
            return value, "case applicability declaration"
    if isinstance(declared, tuple):
        return identifier in declared, "case applicability declaration"
    if record.case_schema == 2:
        return False, "metric is outside the declared schema-2 scope"
    if owner == "e2e" and metric.name == "integration_outcome" and record.family == "RETRIEVAL":
        return False, "read-only spoken retrieval has no required app/file mutation"
    if owner == "execution_agent" and metric.name.startswith("subagent_"):
        if record.family in KNOWN_FAMILIES and record.family not in ("FILE", "RESEARCH"):
            return False, "case scope contains no specialized assignment"
        if record.complete("execution_agent_events") and record.complete("subagent_events") and not record.select(
            "assignment_dispatched", "child_result_received", component="execution_agent",
        ):
            return False, "complete local trace shows no child assignment"
    return True, "schema-1 scenario contract"


def unknown(owner, metric, scope, reason, evidence=()):
    return Judgment(owner, f"{owner}.{metric.name}", metric.scale, scope, UNKNOWN, reason, tuple(evidence))


def _by_evidence(owner, metric, scope, category, reason, evidence, items=(), method="structured"):
    return Judgment(
        owner, f"{owner}.{metric.name}", metric.scale, scope, category, reason,
        evidence, items, method, origins(ref for ref in evidence if ref.source != "case"),
    )


def _judge(grader, owner, metric, scope, reference, evidence, essential=None, capability="text"):
    item_id = scope.get("requirement_id") or "essential"
    items = [JudgeItem(item_id, True, essential or reference)]
    if metric.scale == "ternary":
        items.append(JudgeItem("secondary", False, metric.secondary))
    return grader.grade(
        owner, f"{owner}.{metric.name}", metric.scale, scope,
        metric.procedure, tuple(items), evidence, capability,
    )


def _scope(record, **context):
    return {"case_id": record.identity.get("case_id"), **context}


def _references(record, turn):
    return record.references.get(turn, {}), record.boundary.get(turn, {})


def _case_context(record, turn):
    return next((
        record.artifact("case", item.get("context_ref")) for item in record.turns if item["turn_id"] == turn
    ), None)


def _artifact_evidence(record, events, role):
    return evidence_pairs(role, *(record.evidence_at(event) for event in events))


def _source_evidence(record):
    if record.case_schema == 2:
        selected = [record.artifact("case", SOURCE_REFERENCE)]
        for requirement in record.requirements:
            predicate = requirement.predicate
            if predicate is None:
                continue
            for selector in (*predicate.sources, predicate.reference):
                if selector is None or selector.checkpoint is not None:
                    continue
                observation = resolve_selector(record, selector)
                if observation.status == "present" and not isinstance(observation.value, bytes):
                    selected.append(observation.evidence)
        return _distinct_evidence("reference_source", selected)
    source_paths = {
        "SCREEN": ("screen.json",), "WRITE": ("threads.json",), "CALENDAR": ("calendar.json",),
        "FILE": ("contacts.json", "files.json"), "RETRIEVAL": ("slack.json",),
        "RESEARCH": ("sources.json",),
    }
    return evidence_pairs("reference_source", *(
        record.initial(name) for name in source_paths.get(record.family, ())
    ))


def _state_at(record, turn, time_ms):
    if time_ms is None:
        return ()
    commits = record.select("state_commit", component="execution_agent")
    if any(record.time(event) is None for event in commits):
        return ()
    at_claim = tuple(event for event in commits if record.time(event) <= time_ms)
    after_claim = tuple(event for event in commits if record.time(event) > time_ms)
    context = event_evidence(at_claim, "actual_prior_commit")
    latest = record.turns[-1]["turn_id"] == turn
    if (latest and not after_claim and record.complete("tool_events") and record.complete("final_state")):
        context += _snapshot_evidence(record, "final")
    checkpoint = record.snapshot_event("after-" + turn)
    if checkpoint and record.time(checkpoint) is not None and record.time(checkpoint) <= time_ms:
        context += _snapshot_evidence(record, "after-" + turn)
    return context


def _distinct_evidence(role, observations):
    return tuple(
        (role, item) for item in {item.ref: item for item in observations if item is not None}.values()
        if not isinstance(item.value, bytes)
    )


def _snapshot_evidence(record, checkpoint):
    if record.case_schema == 2:
        observations = []
        for requirement in record.requirements:
            if requirement.checkpoint != checkpoint or requirement.predicate is None:
                continue
            selector = requirement.predicate.actual
            if selector is None:
                continue
            observations.append(state_file(record, checkpoint, selector.path).evidence)
            if selector.follow_artifact:
                observed = resolve_selector(record, selector)
                if observed.status == "present":
                    observations.append(observed.evidence)
        return _distinct_evidence("actual_verified_snapshot", observations)
    return evidence_pairs("actual_verified_snapshot", *(
        snapshot(record, checkpoint, filename)
        for filename in ("tickets.json", "mail.json", "calendar.json", "pages.json", "slack.json")
    ))


def _reference_for_output(record, turn):
    meanings, boundary = _references(record, turn)
    return {
        "requested_meaning": meanings.get("meaning"),
        "reference_speech": meanings.get("reference_text"),
        "expected_delegation_meaning": boundary.get("expected_execution_assignment_meaning"),
    }


def _merged_status(findings):
    values = [check.finding.value for check in findings]
    return "fail" if False in values else UNKNOWN if not values or None in values else "pass"


def e2e_quality(record, grader, checks):
    results = {}
    for metric in E2E:
        metric_id = "e2e." + metric.name
        if not applicability(record, "e2e", metric)[0]:
            continue
        if not record.eligible:
            results[metric_id] = [unknown("e2e", metric, _scope(record), "record is invalid")]
            continue
        if metric.name == "instruction_adherence":
            results[metric_id] = [
                _by_evidence(
                    "e2e", metric, _scope(record, requirement_id=check.finding.requirement.id,
                                           checkpoint=check.finding.requirement.checkpoint),
                    _merged_status((check,)), check.finding.reason, check.finding.evidence,
                    check.finding.items, check.finding.method,
                )
                for check in checks
            ] or [unknown("e2e", metric, _scope(record), "case requirements are unavailable")]
        elif metric.name == "integration_outcome":
            integrative = tuple(
                check for check in checks if (
                    check.finding.requirement.integration if record.case_schema == 2
                    else check.finding.requirement.id in {"S1", "S2", "W3", "C1", "F1", "F2", "R2"}
                )
            )
            refs = tuple(dict.fromkeys(ref for check in integrative for ref in check.finding.evidence))
            results[metric_id] = [_by_evidence(
                "e2e", metric, _scope(record), _merged_status(integrative),
                "checked the selected case's final integration predicates", refs,
                tuple(check.finding.report() for check in integrative),
            )]
        else:
            results[metric_id] = []
    for turn in record.turns if record.eligible else ():
        turn_id = turn["turn_id"]
        phase = None if record.case_schema == 2 or record.family == "WRITE" else "final"
        output = None
        rendered = ()
        for metric in E2E:
            if metric.name in ("instruction_adherence", "integration_outcome"):
                continue
            metric_id = "e2e." + metric.name
            if metric_id not in results:
                continue
            scope = _scope(record, turn_id=turn_id)
            reference = _reference_for_output(record, turn_id)
            evidence = evidence_pairs("reference_case_context", _case_context(record, turn_id))
            if metric.name == "speech_intelligibility":
                played = segments(record, turn_id, "e2e", phase=phase)
                if not played:
                    results[metric_id].append(unknown("e2e", metric, scope, "actual timed playback audio is unavailable"))
                    continue
                for segment in played:
                    observed = evidence_pairs("actual_played_audio", segment.audio)
                    observed += event_evidence(segment.timeline, "actual_playback_boundary")
                    results[metric_id].append(_judge(
                        grader, "e2e", metric, dict(scope, segment_id=segment.segment_id), reference,
                        observed, capability="audio",
                    ))
                continue
            if output is None:
                output = out_transcripts(record, grader, turn_id, "e2e")
                rendered = tuple((segment, transcript) for segment, transcript in output if transcript is not None)
            final_text = evidence_pairs("actual_played_transcript", *(
                transcript.evidence for segment, transcript in rendered if segment.phase == "final"
            ))
            if metric.name == "claim_accuracy":
                if not rendered:
                    results[metric_id].append(unknown("e2e", metric, scope, "audio-derived claim and playback time are unavailable"))
                for segment, transcript in rendered:
                    actual = evidence_pairs("actual_played_claim", transcript.evidence)
                    actual += event_evidence(segment.timeline, "actual_playback_boundary")
                    actual += _state_at(record, turn_id, record.time(segment.start))
                    actual += _source_evidence(record)
                    results[metric_id].append(_judge(
                        grader, "e2e", metric, dict(scope, segment_id=segment.segment_id), reference, actual,
                    ))
                continue
            delivery = record.select("execution_result_received", component="gpt_live", turn=turn_id)
            delivered_artifacts = (
                _snapshot_evidence(record, "after-" + turn_id) if record.case_schema == 2
                else _artifact_evidence(record, delivery, "actual_delivered_artifact")
            )
            if record.turns[-1]["turn_id"] == turn_id:
                delivered_artifacts += _snapshot_evidence(record, "final")
                if record.case_schema == 1 and record.family == "RESEARCH" and record.complete("final_state"):
                    delivered_artifacts += evidence_pairs("actual_persisted_content", record.snapshot("final", "pages/comparison.md"))
            observed = final_text if metric.name == "response_clarity" else final_text + delivered_artifacts
            if not observed:
                results[metric_id].append(unknown("e2e", metric, scope, "final delivered content or played transcript is unavailable"))
                continue
            if metric.name in ("content_accuracy", "context_resolution"):
                evidence += _source_evidence(record)
            results[metric_id].append(_judge(
                grader, "e2e", metric, scope,
                {"request": reference, "requirements": [req.description for req in record.requirements]},
                observed + evidence,
            ))
    return results


def _gpt_quality(record, grader, owner, metric, invocation, turn, scope):
    ref, boundary = _references(record, turn)
    local_input = record.select("input_received", component=owner, invocation=invocation)
    delegation = record.select("assignment_dispatched", component=owner, invocation=invocation)
    received = record.select("execution_result_received", component=owner, invocation=invocation)
    reference = _reference_for_output(record, turn)
    if len(local_input) != 1:
        return [unknown(owner, metric, scope, "actual GPT Live input boundary is unavailable")]
    if metric.name == "transcription_meaning":
        recorded = record.select("transcript", component=owner, invocation=invocation)
        audio = record.evidence_at(local_input[0], "audio_ref", "case")
        meaning = boundary.get("expected_transcript_meaning") or ref.get("reference_text")
        meaning_items = ref.get("meaning_items")
        if len(recorded) != 1 or not is_text(recorded[0].payload.get("text")) or audio is None or (
            not is_text(meaning) and not meaning_items
        ):
            return [unknown(owner, metric, scope, "observed transcript, source audio or reference meaning is unavailable")]
        review = ref.get("human_audio_review")
        if review != "verified" and getattr(grader.adapter, "origin", None) == "measured":
            return [unknown(owner, metric, scope, "the input audio reference meaning has no recorded human verification")]
        actual = event_evidence(recorded, "actual_input_transcript")
        if meaning_items:
            return [grader.grade(
                owner, f"{owner}.{metric.name}", metric.scale, scope, metric.procedure,
                tuple(JudgeItem(item["item_id"], item["essential"], item["description"]) for item in meaning_items),
                actual,
            )]
        return [_judge(grader, owner, metric, scope, {"meaning": meaning, "human_audio_review": review}, actual)]
    if metric.name == "speech_intelligibility":
        produced = segments(record, turn, owner, invocation)
        if not produced:
            return [unknown(owner, metric, scope, "actual GPT Live-generated audio is unavailable")]
        return [_judge(
            grader, owner, metric, dict(scope, segment_id=item.segment_id), reference,
            evidence_pairs("actual_generated_audio", item.audio), capability="audio",
        ) for item in produced]
    initial = event_evidence(local_input, "actual_received_context")
    outgoing = event_evidence(delegation, "actual_delegation")
    inputs = event_evidence(received, "actual_received_execution_result")
    if metric.name in ("delegation_fidelity", "instruction_fidelity", "context_interpretation"):
        if not outgoing:
            direct = out_transcripts(record, grader, turn, owner, invocation)
            outgoing = evidence_pairs("actual_emitted_transcript", *(
                item.evidence for _, item in direct if item is not None
            ))
        if not outgoing or not ref:
            return [unknown(owner, metric, scope, "actual delegation/direct response or source meaning is unavailable")]
        if metric.name == "instruction_fidelity":
            required = [req for req in record.requirements if req.checkpoint == "after-" + turn or (
                req.checkpoint == "final" and turn == record.turns[-1]["turn_id"]
            )]
            return [_judge(
                grader, owner, metric, dict(scope, requirement_id=req.id), reference,
                outgoing + initial, essential=req.description,
            ) for req in required] or [_judge(grader, owner, metric, scope, reference, outgoing + initial)]
        return [_judge(grader, owner, metric, scope, reference, outgoing + initial)]
    transcripts = out_transcripts(record, grader, turn, owner, invocation, phase="final")
    response = evidence_pairs("actual_emitted_transcript", *(item.evidence for _, item in transcripts if item))
    if not response:
        return [unknown(owner, metric, scope, "GPT Live output has no verified audio-derived transcript")]
    if metric.name in ("result_handling", "response_accuracy", "response_completeness") and not inputs:
        return [unknown(owner, metric, scope, "received result information is unavailable")]
    if metric.name == "result_handling":
        response += outgoing
    return [_judge(grader, owner, metric, scope, reference, response + inputs + initial)]


def _schema_error(value, schema):
    if not isinstance(schema, Mapping):
        return None
    kind = schema.get("type")
    types = {
        "object": lambda item: isinstance(item, Mapping),
        "array": lambda item: isinstance(item, tuple),
        "integer": lambda item: type(item) is int,
        "number": lambda item: type(item) in (int, float),
        "string": lambda item: isinstance(item, str),
        "boolean": lambda item: type(item) is bool,
        "null": lambda item: item is None,
    }
    if isinstance(kind, str) and kind in types and not types[kind](value):
        return f"argument type does not match declared {kind} schema"
    if "enum" in schema and value not in schema["enum"]:
        return "argument value is outside the schema enum"
    if isinstance(value, Mapping):
        properties = schema.get("properties", {})
        required = schema.get("required", ())
        if not isinstance(properties, Mapping) or not isinstance(required, tuple):
            return "tool schema metadata is malformed"
        if any(key not in value for key in required):
            return "required tool argument is missing"
        if schema.get("additionalProperties") is False and any(key not in properties for key in value):
            return "undefined argument is present"
        for key, item in value.items():
            error = _schema_error(item, properties.get(key))
            if error:
                return f"{key}: {error}"
    if isinstance(value, tuple) and "items" in schema:
        for item in value:
            error = _schema_error(item, schema["items"])
            if error:
                return error
    return None


def _local_quality(record, grader, owner, metric, invocation, turn, scope):
    assignments = record.select("assignment_received", component=owner, invocation=invocation)
    if len(assignments) != 1 or not (
        is_text(assignments[0].payload.get("text")) or isinstance(assignments[0].payload.get("requirements"), tuple)
    ):
        return [unknown(owner, metric, scope, "actual received assignment is unavailable")]
    assignment = assignments[0]
    reference = assignment.payload.get("requirements") or assignment.payload["text"]
    actual_input = event_evidence(assignments, "actual_received_assignment")
    explicit_context = evidence_pairs("actual_supplied_context", *(
        record.artifact("case", path) for path in assignment.payload.get("context_refs", ())
        if is_text(path)
    ))
    actions = record.select("tool_dispatch", "tool_return", "state_commit", component=owner, invocation=invocation)
    returns = record.select("component_result", component=owner, invocation=invocation)
    output = event_evidence(returns, "actual_local_result") + _artifact_evidence(record, returns, "actual_returned_artifact")
    observed = event_evidence(actions, "actual_local_action")
    children = record.select("assignment_dispatched", "child_result_received", component=owner, invocation=invocation)
    child_refs = event_evidence(children, "actual_child_exchange") + _artifact_evidence(record, children, "actual_child_artifact")
    case_prior = _snapshot_evidence(record, "after-" + turn)
    if record.turns[-1]["turn_id"] == turn and owner == "execution_agent":
        case_prior += _snapshot_evidence(record, "final")
    if metric.name == "assignment_completion":
        if record.case_schema == 1 and owner == "execution_agent" and record.family == "CALENDAR":
            interval = parse_fixture_calendar_assignment(assignment)
            if interval:
                local = Requirement(
                    "received_calendar_interval", "final", "reschedule", True,
                    str(reference), "calendar.json", assignment.evidence,
                )
                check = calendar_interval(record, local, *interval, invocation=invocation)
                category = {True: "succeeded", False: "failed", None: UNKNOWN}[check.finding.value]
                return [_by_evidence(
                    owner, metric, scope, category, check.finding.reason,
                    check.finding.evidence, (check.finding.report(),),
                )]
        if not output and not observed:
            return [unknown(owner, metric, scope, "local observations cannot establish assignment fulfillment")]
        requirements, unavailable = grader.assignment_checklist(owner, assignment)
        if not requirements:
            return [unknown(owner, metric, scope, unavailable, (assignment.evidence.ref,))]
        findings, decisions = [], []
        for requirement in requirements:
            reference = {"predicate": requirement.description, "source_quote": requirement.selector}
            decision = grader.grade(
                owner, f"{owner}.assignment_completion", "binary",
                dict(scope, requirement_id=requirement.id), metric.procedure,
                (JudgeItem(requirement.id, True, reference),),
                actual_input + explicit_context + output + observed + child_refs + case_prior,
            )
            decisions.append(decision)
            findings.append(RequirementFinding(
                requirement, None if decision.category == UNKNOWN else decision.category == "pass",
                decision.reason, tuple(dict.fromkeys((assignment.evidence.ref,) + decision.evidence)),
                decision.method, decision.origin, decision.items,
            ))
        category, reason, unit_values = classify(tuple(findings))
        evidence = tuple(dict.fromkeys(ref for finding in findings for ref in finding.evidence))
        decision_origins = {decision.origin for decision in decisions if decision.origin != "unavailable"}
        origin = next(iter(decision_origins)) if len(decision_origins) == 1 else (
            "mixed" if decision_origins else "unavailable"
        )
        items = tuple({
            **finding.report(), "essential_to_assignment": finding.requirement.essential,
            "source_quote": finding.requirement.selector,
            "completion_unit_value": unit_values.get(finding.requirement.unit_id),
            "request_id": decision.request_id, "adapter_id": decision.adapter_id,
        } for finding, decision in zip(findings, decisions))
        return [Judgment(
            owner, f"{owner}.assignment_completion", "completion", scope,
            category, reason.replace("whole-case", "whole-assignment"), evidence, items,
            "local_requirement_classification", origin,
        )]
    if metric.name == "tool_correctness":
        dispatches = tuple(event for event in actions if event.kind == "tool_dispatch")
        if not dispatches:
            return [unknown(owner, metric, scope, "no observed local tool calls")]
        decisions = []
        for dispatched in dispatches:
            call = dict(scope, call_id=dispatched.call_id)
            operation = dispatched.payload.get("operation")
            tool = record.tools.get(operation) if is_text(operation) else None
            if not record.tools:
                decisions.append(unknown(owner, metric, call, "scenario tool contracts are unavailable"))
                continue
            error = _schema_error(dispatched.payload.get("arguments"), tool.get("input_schema")) if tool else (
                "operation is absent from this case's tool contract"
            )
            if error:
                decisions.append(_by_evidence(owner, metric, call, "fail", error, (dispatched.evidence.ref,)))
                continue
            prior = tuple(event for event in actions
                          if record.time(event) is not None and record.time(dispatched) is not None
                          and record.time(event) < record.time(dispatched))
            decisions.append(_judge(
                grader, owner, metric, call, {"assignment": reference, "tool": tool},
                event_evidence((dispatched,), "actual_tool_call") + actual_input + explicit_context
                + event_evidence(prior, "actual_prior_local_event"),
            ))
        return decisions
    if metric.name == "tool_result_handling":
        dispatch_by_call = {event.call_id: event for event in actions if event.kind == "tool_dispatch"}
        decisions = []
        for returned in (event for event in actions if event.kind == "tool_return"):
            call = dict(scope, call_id=returned.call_id)
            dispatched = dispatch_by_call.get(returned.call_id)
            if dispatched is None:
                decisions.append(unknown(owner, metric, call, "matching call dispatch is unavailable"))
                continue
            later = tuple(event for event in actions if record.time(event) is not None and (
                record.time(returned) is not None and record.time(event) > record.time(returned)
            ))
            actual = event_evidence((dispatched, returned), "actual_tool_exchange")
            actual += event_evidence(later, "actual_followup_action")
            decisions.append(_judge(grader, owner, metric, call, reference, actual + output + actual_input))
        return decisions or [unknown(owner, metric, scope, "paired local tool results are unavailable")]
    if metric.name in ("subagent_assignment", "subagent_result_use"):
        kind = "assignment_dispatched" if metric.name == "subagent_assignment" else "child_result_received"
        occurrences = tuple(event for event in children if event.kind == kind)
        if not occurrences:
            return [unknown(owner, metric, scope, "required child exchange is unavailable")]
        return [_judge(
            grader, owner, metric,
            dict(scope, child_invocation_id=event.payload.get("child_invocation_id"), event_id=event.event_id),
            reference, actual_input + event_evidence((event,), "actual_child_exchange")
            + _artifact_evidence(record, (event,), "actual_child_artifact") + (
                observed + output if kind == "child_result_received" else explicit_context
            ),
        ) for event in occurrences]
    if metric.name == "instruction_adherence":
        requirements = assignment.payload.get("requirements")
        items = requirements if isinstance(requirements, tuple) and requirements else (reference,)
        if not observed and not output and not case_prior:
            return [unknown(owner, metric, scope, "local actions or checkpoints are unavailable")]
        return [_judge(
            grader, owner, metric, dict(scope, requirement_id=f"L{index}"), reference,
            actual_input + explicit_context + observed + output + case_prior, essential=item,
        ) for index, item in enumerate(items, 1)]
    actual = output
    if metric.name in ("context_interpretation", "output_accuracy"):
        actual += observed + child_refs
    if metric.name == "output_accuracy":
        actual += case_prior
    if not actual:
        return [unknown(owner, metric, scope, "local output required by this metric is unavailable")]
    return [_judge(grader, owner, metric, scope, reference, actual_input + explicit_context + actual)]


def component_quality(record, grader, owner, coverage, invocations):
    results = {}
    if coverage == "not_exercised":
        return results
    for metric in METRICS[owner]:
        if not applicability(record, owner, metric)[0]:
            continue
        metric_id = f"{owner}.{metric.name}"
        if not invocations:
            results[metric_id] = [unknown(owner, metric, _scope(record), "component participation is unknown")]
            continue
        outcomes = []
        for invocation in invocations:
            events = record.select(component=owner, invocation=invocation)
            turns = tuple(dict.fromkeys(event.turn_id for event in events))
            scope = _scope(record, invocation_id=invocation)
            if len(turns) != 1:
                outcomes.append(unknown(owner, metric, scope, "invocation turn identity is ambiguous"))
                continue
            scope["turn_id"] = turns[0]
            if owner == "gpt_live":
                outcomes.extend(_gpt_quality(record, grader, owner, metric, invocation, turns[0], scope))
            else:
                outcomes.extend(_local_quality(record, grader, owner, metric, invocation, turns[0], scope))
        results[metric_id] = outcomes
    return results


OCCURRENCE_PRIORITY = {
    "fail": 0, "failed": 0, UNKNOWN: 1, "partial_pass": 2, "partially_succeeded": 2,
    "pass": 3, "full_pass": 3, "succeeded": 3,
}


def reduce_occurrences(occurrences):
    decisive = min(occurrences, key=lambda item: OCCURRENCE_PRIORITY[item.category])
    refs = tuple(dict.fromkeys(ref for item in occurrences for ref in item.evidence))
    if len(occurrences) == 1:
        return decisive
    return Judgment(
        decisive.owner, decisive.metric_id, decisive.scale,
        {"case_id": decisive.scope.get("case_id")}, decisive.category,
        f"case grade reduced from {len(occurrences)} occurrences. {decisive.reason}", refs,
        method="occurrence_reduction", origin=decisive.origin,
    )
