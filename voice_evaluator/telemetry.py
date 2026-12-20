from collections import defaultdict
from dataclasses import dataclass
from typing import Mapping

from .model import Measurement, origins
from .records import is_text


def _one(events):
    return events[0] if len(events) == 1 else None


def _extreme(record, events, choose):
    if not events or any(record.time(event) is None for event in events):
        return None
    return choose(events, key=record.time)


def _endpoints(record, events):
    return tuple({
        "event_id": event.event_id, "kind": event.kind, "clock_id": event.clock_id,
        "timestamp_ms": event.timestamp_ms, "mapped_timestamp_ms": record.time(event),
    } for event in events if event is not None)


def span(record, owner, name, scope, start, end, details=None, bound=False, incomplete=False):
    events = tuple(event for event in (start, end) if event is not None)
    refs = tuple(event.evidence.ref for event in events)
    endpoints = _endpoints(record, events)
    pair = None
    if start and end and start.clock_id is not None and start.clock_id == end.clock_id and (
        start.timestamp_ms is not None and end.timestamp_ms is not None
    ):
        pair = (start.timestamp_ms, end.timestamp_ms)
    elif start and end and record.time(start) is not None and record.time(end) is not None:
        pair = (record.time(start), record.time(end))
    metric_id = f"{owner}.{name}"
    if not record.eligible or pair is None or pair[1] < pair[0]:
        if not record.eligible:
            reason = "record is invalid"
        elif start is None or end is None:
            reason = "required timing endpoint is missing or ambiguous"
        elif pair is None:
            reason = "required timestamp or common clock mapping is unavailable"
        else:
            reason = "timing endpoints are out of order"
        return Measurement(
            owner, metric_id, scope, "incomplete" if incomplete else "unavailable", reason,
            unit="ms", evidence=refs, endpoints=endpoints, details=details or {},
        )
    return Measurement(
        owner, metric_id, scope, "bounded" if bound else "known",
        "upper bound from timestamped observation" if bound else "recorded endpoint difference",
        pair[1] - pair[0], "ms", origins(refs), refs, endpoints, details or {},
    )


def _turn_checks(record, checks, turn_id):
    latest = record.turns[-1]["turn_id"]
    return tuple(
        check for check in checks
        if check.finding.requirement.checkpoint == "after-" + turn_id or (
            check.finding.requirement.checkpoint == "final" and turn_id == latest
        )
    )


def _playback(record, turn_id, kind, phase=None):
    return tuple(
        event for event in record.select(kind, component="playback", turn=turn_id)
        if phase is None or event.payload.get("phase") == phase
    )


def e2e_timings(record, checks):
    results, overall_boundaries = [], []
    for turn in record.turns:
        turn_id = turn["turn_id"]
        scope = {"turn_id": turn_id}
        speech = _one(record.select("speech_end", component="user", turn=turn_id))
        playback_starts = _playback(record, turn_id, "playback_start")
        play_end = _extreme(record, _playback(record, turn_id, "playback_end", "final"), max)
        if not record.complete("playback_audio"):
            first = play_end = None
        else:
            first = _extreme(record, playback_starts, min)
        results.append(span(record, "e2e", "first_audio_latency", scope, speech, first))
        relevant = _turn_checks(record, checks, turn_id)
        outcome, overall = None, None
        bound = False
        if relevant and all(check.finding.value is True and check.event is not None for check in relevant):
            outcome = _extreme(record, tuple(check.event for check in relevant), max)
            bound = any(check.bound for check in relevant)
        if outcome is not None and play_end is not None:
            overall = _extreme(record, (outcome, play_end), max)
        results.append(span(record, "e2e", "outcome_latency", scope, speech, outcome, bound=bound))
        outcome_bound_controls_overall = (
            bound and overall is not None and record.time(outcome) > record.time(play_end)
        )
        results.append(span(
            record, "e2e", "overall_latency", scope, speech, overall, bound=outcome_bound_controls_overall,
        ))
        overall_boundaries.append((overall, outcome_bound_controls_overall))
        if not relevant or any(check.finding.value is not True for check in relevant):
            terminal = _extreme(record, tuple(
                event for event in record.select("execution_terminal", "run_terminal", "component_terminal", turn=turn_id)
                if event.payload.get("status") in ("failed", "timeout", "timed_out", "cancelled")
            ), max)
            results.append(span(
                record, "e2e", "termination_latency", scope, speech, terminal, incomplete=terminal is None,
                details={"terminal_status": terminal.payload.get("status") if terminal else None},
            ))
    if len(record.turns) > 1:
        first = _one(record.select("speech_end", component="user", turn=record.turns[0]["turn_id"]))
        last, bound = overall_boundaries[-1]
        if last is None and record.complete("playback_audio"):
            last = _extreme(record, _playback(record, record.turns[-1]["turn_id"], "playback_end", "final"), max)
            bound = False
        results.append(span(
            record, "e2e", "interaction_elapsed", {"scope": "interaction"}, first, last, bound=bound,
            details={"includes": "later user speech and pauses"},
        ))
    if not record.turns:
        for name in ("first_audio_latency", "outcome_latency", "overall_latency"):
            results.append(span(record, "e2e", name, {}, None, None))
    return results


def component_timings(record, owner, invocation_id):
    scope = {"invocation_id": invocation_id}
    enter = "input_received" if owner == "gpt_live" else "assignment_received"
    terminal = record.select("component_terminal", component=owner, invocation=invocation_id)
    if not terminal and owner != "gpt_live":
        terminal = record.select("component_result", component=owner, invocation=invocation_id)
    results = [span(
        record, owner, "invocation_latency", scope,
        _one(record.select(enter, component=owner, invocation=invocation_id)), _one(terminal),
        details={"waits": "included in observed invocation wall time"},
    )]
    if owner != "gpt_live":
        calls = defaultdict(list)
        for event in record.select("tool_dispatch", "tool_return", component=owner, invocation=invocation_id):
            calls[event.call_id].append(event)
        for call_id, events in calls.items():
            dispatch = _one(tuple(event for event in events if event.kind == "tool_dispatch"))
            returned = _one(tuple(event for event in events if event.kind == "tool_return"))
            results.append(span(
                record, owner, "tool_latency",
                dict(scope, call_id=call_id), dispatch, returned,
                details={
                    "operation": dispatch.payload.get("operation") if dispatch else None,
                    "terminal_status": returned.payload.get("status") if returned else None,
                },
            ))
        if not calls:
            results.append(span(record, owner, "tool_latency", scope, None, None))
    if owner == "execution_agent":
        dispatches = record.select("assignment_dispatched", component=owner, invocation=invocation_id)
        receipts = record.select("child_result_received", component=owner, invocation=invocation_id)
        for dispatch in dispatches:
            child = dispatch.payload.get("child_invocation_id")
            matched = tuple(event for event in receipts if event.payload.get("child_invocation_id") == child and child)
            if not matched and len(dispatches) == 1 and len(receipts) == 1 and (
                receipts[0].payload.get("child_invocation_id") is None
            ):
                terminal_events = record.select("component_result", component="subagent", invocation=child)
                if child and len(terminal_events) == 1 and terminal_events[0].parent_invocation_id == invocation_id:
                    matched = receipts
            results.append(span(
                record, owner, "subagent_wait_latency", dict(scope, child_invocation_id=child),
                dispatch, _one(matched), details={"boundary": "parent-observed dispatch and return"},
            ))
        if not dispatches:
            results.append(span(record, owner, "subagent_wait_latency", scope, None, None))
    return results


@dataclass(frozen=True)
class Usage:
    event: object
    request: tuple
    provider: str
    model: str
    unit: str
    mode: str
    covered: frozenset
    amounts: Mapping
    final: bool


def _usage_event(event):
    data = event.payload
    fields = ("request_id", "provider", "model", "unit")
    if not all(is_text(data.get(field)) for field in fields):
        return None
    amounts = data.get("amounts")
    if not isinstance(amounts, Mapping) or not amounts or any(
        not is_text(key) or type(amount) is not int or amount < 0 for key, amount in amounts.items()
    ) or type(data.get("is_final")) is not bool:
        return None
    provider, model, unit = (data[field] for field in ("provider", "model", "unit"))
    request = (provider, model, unit, data["request_id"])
    mode = data.get("inclusion_scope")
    cover = data.get("coverage_requests")
    if mode == "exclusive" and (
        cover is None or cover == (data["request_id"],)
    ):
        covered = frozenset((request,))
    elif mode == "inclusive" and isinstance(cover, tuple) and cover and all(is_text(item) for item in cover):
        covered = frozenset((provider, model, unit, item) for item in cover)
    else:
        covered = frozenset()
        mode = "unknown"
    return Usage(event, request, provider, model, unit, mode, covered, amounts, data["is_final"])


def _normalize_usage_totals(amounts):
    values = dict(amounts)
    normalized = {}
    for category in ("input", "output"):
        modality_amounts = [values.get(f"text_{category}"), values.get(f"audio_{category}")]
        observed_modalities = [amount for amount in modality_amounts if amount is not None]
        recorded_total = values.get(category)
        if recorded_total is not None and sum(observed_modalities) > recorded_total:
            return None
        if recorded_total is not None or observed_modalities:
            normalized[category] = recorded_total if recorded_total is not None else sum(observed_modalities)
    cache = values.get("cached_input", values.get("cache_read_input"))
    if cache is not None and ("input" not in normalized or cache > normalized["input"]):
        return None
    total = values.get("total")
    subtotal = sum(normalized.values())
    if total is not None and total < subtotal:
        return None
    if total is None and "input" in normalized and "output" in normalized:
        total = subtotal
    if total is not None:
        normalized["total"] = total
    if not normalized:
        return None
    return normalized


def usage(record, owner, invocation_id=None):
    scope = {"invocation_id": invocation_id} if invocation_id is not None else {}
    name = f"{owner}.token_usage"
    events = tuple(
        event for event in record.select("usage", invocation=invocation_id)
        if event.component in ("gpt_live", "execution_agent", "subagent")
        and (owner == "e2e" or event.component == owner)
    )
    if not record.eligible or not events:
        return Measurement(owner, name, scope, "unavailable", "no eligible provider usage records")
    groups = defaultdict(list)
    reasons = []
    for event in events:
        parsed = _usage_event(event)
        if parsed is None:
            reasons.append("malformed provider usage record")
        else:
            groups[parsed.request].append(parsed)
    if not record.complete("usage"):
        reasons.append("provider usage channel is incomplete")
    candidates = []
    for records in groups.values():
        records_final = [entry for entry in records if entry.final]
        if not records_final:
            reasons.append("request has no authoritative final usage")
            continue
        entry = records_final[0]
        if any((other.mode, other.covered, other.amounts) != (entry.mode, entry.covered, entry.amounts)
               for other in records_final[1:]):
            reasons.append("conflicting final usage for one request")
            continue
        normalized = _normalize_usage_totals(entry.amounts)
        if normalized is None:
            reasons.append("provider categories cannot be combined safely")
            continue
        if "total" not in normalized:
            reasons.append("provider record does not establish a complete total")
        candidates.append((entry, normalized))
    global_exclusive = set()
    for event in record.select("usage"):
        entry = _usage_event(event)
        if entry and entry.final and entry.mode == "exclusive" and event.component != owner:
            global_exclusive.update(entry.covered)
    selected, coverage = [], set()
    for entry, amounts in sorted(candidates, key=lambda pair: (len(pair[0].covered), pair[0].request)):
        if not entry.covered:
            reasons.append("request inclusion is unresolved")
        elif entry.mode == "inclusive" and owner != "e2e":
            if not entry.covered.issubset(coverage | global_exclusive):
                reasons.append("inclusive record cannot be allocated to this component")
        elif entry.covered.isdisjoint(coverage):
            selected.append((entry, amounts))
            coverage.update(entry.covered)
        elif entry.mode == "inclusive":
            overlaps = [(part, values) for part, values in selected if not part.covered.isdisjoint(entry.covered)]
            if any(not part.covered.issubset(entry.covered) for part, _ in overlaps):
                if not entry.covered.issubset(coverage):
                    reasons.append("provider usage scopes partially overlap")
                continue
            known_total = sum(values.get("total", 0) for _, values in overlaps)
            if "total" in amounts and known_total > amounts["total"]:
                reasons.append("inclusive final usage is smaller than an observed included amount")
            elif not entry.covered.issubset(coverage) and "total" in amounts:
                selected = [(part, values) for part, values in selected if part.covered.isdisjoint(entry.covered)]
                selected.append((entry, amounts))
                coverage.update(entry.covered)
            elif entry.covered.issubset(coverage) and "total" in amounts and (
                all("total" in values for _, values in overlaps) and known_total != amounts["total"]
            ):
                reasons.append("inclusive final usage contradicts exclusive usage for the same scope")
    per_group = defaultdict(lambda: defaultdict(int))
    for entry, amounts in selected:
        for category, amount in amounts.items():
            per_group[(entry.provider, entry.model, entry.unit)][category] += amount
    units = {unit for _, _, unit in per_group}
    if len(units) > 1:
        reasons.append("provider usage units are incompatible")
    subtotal = defaultdict(int)
    if len(units) == 1:
        for _, amounts in selected:
            for category, amount in amounts.items():
                subtotal[category] += amount
    if not selected and not reasons:
        reasons.append("provider usage has no non-overlapping final scope")
    choice = tuple(entry for entry, _ in selected)
    details = {
        "known_subtotals": dict(subtotal) if subtotal else None,
        "provider_subtotals": [
            {"provider": provider, "model": model, "unit": unit, "amounts": dict(amounts)}
            for (provider, model, unit), amounts in sorted(per_group.items())
        ],
        "included": [
            {"request_id": entry.request[-1], "inclusion_scope": entry.mode,
             "covered_request_ids": sorted(request[-1] for request in entry.covered),
             "evidence": entry.event.evidence.ref.report()}
            for entry in choice
        ],
        "issues": list(dict.fromkeys(reasons)),
        "cost_eligible": all(entry.mode == "exclusive" for entry in choice),
    }
    refs = tuple(event.evidence.ref for event in events)
    return Measurement(
        owner, name, scope, ("incomplete" if reasons else "known"),
        "; ".join(details["issues"]) if reasons else "authoritative final non-overlapping provider usage",
        dict(subtotal) if subtotal and not reasons else None,
        next(iter(units)) if len(units) == 1 else None,
        origins(refs), refs, details=details,
    )


def optional_cost(usage_measurement):
    return Measurement(
        "e2e", "e2e.optional_cost", {}, "unavailable",
        "schema-1 run has no applicable provider price and currency schedule",
        evidence=usage_measurement.evidence,
    )
