# Offline evaluator

## Context

Voice Agent Evaluator needs repeatable evaluation of saved interactions. A run records user speech, component messages, actions, state, playback and optional provider telemetry. Each suite needs the evidence from its own boundary.

## Decision

Use a standard-library Python evaluator with four independently selectable suites. A read-only loader validates schema-1 evidence. Retain the schema-1 handlers for the legacy validation requirements. Use five typed schema-2 predicates for the distinct benchmark tasks. A family identifies a scenario group and does not determine its expected outcomes. Case declarations select known structured and grounded content operations. An owner-scoped metric registry controls quality and timing procedures. A reporter publishes JSON, Markdown, and standalone HTML outside the input roots.

Semantic judges receive reference items and projected observations under request-local evidence IDs. Replays bind to the request digest. The OpenRouter adapter uses Voxtral to convert output audio to a derived transcript and DeepSeek for structured text judging. Direct OpenAI endpoints are also available. Both adapters retain the source WAV digest with each transcript. Intelligibility requires a direct audio judgment and has its own capability.

## Consequences

The same sealed record can be evaluated without replaying the tested agent. Component reports can disagree with task completion when components receive different instructions or information. Incomplete evidence yields explicit unknowns, supported subtotals, or timing bounds. Replay verifies the grading interface under simulation. Live judge calibration needs separately reviewed labels and provider results.

[Evaluator design](../evaluator-design.md) · [Record schema](../evaluator-record-schema.md) · [Evaluator usage](../evaluator-usage.md)
