# Architecture and roadmap

The unit of evaluation is one attempt against one versioned case. A case defines success before execution. The evaluator collects observations independently and binds them to an attempt before grading.

```mermaid
flowchart TD
    C[Case and evidence contract] --> R[Python runner]
    R --> H[Mac Live Helper]
    H -->|WAV via BlackHole and dictation| A[Agent under test]
    A -->|Actions| B[Target app]
    A -->|Turn identity and timing| T[Attempt recorder]
    B --> O[Independent observer]
    O -->|State and event history| T
    H -->|Audio and desktop observations| T
    T --> S[Sealed evidence]
    C --> G[Grader]
    S --> G
    G --> D[Deterministic checks]
    G --> J[Optional semantic judge]
    D --> P[Per-check report]
    J --> P
```

The diagram shows responsibilities. Today only the prepared Chrome case connects all live collection stages. Other cases can have records, observers or fixtures without an integrated runner.

## One attempt

| Stage | Owner | Evidence and decision |
| --- | --- | --- |
| Select | [CLI](../voice_evaluator/live_cli.py) | Resolve dataset revision, case ID and revision. Check assets, supported runner and prerequisites. Record a blocked start separately from a measured failure. |
| Deliver | [Desktop adapter](../voice_evaluator/codex_desktop.py) | Bind an empty composer in the test workspace, play the case WAV through BlackHole, record loopback and restore the previous input. Grade recognition separately. |
| Submit | Desktop adapter | Submit the observed text unchanged. Bind the message, session, turn and completion. Preserve raw text. Decode a framing newline only for the specifically identified desktop build and plain-message format. |
| Observe | [Browser collector](../voice_evaluator/browser_address_live.py) | Verify the original window and tab. Collect a scoped action trace, navigation events, native field state, screenshot and accessibility tree. Bind capture times to turn completion. |
| Grade | [Checks](../voice_evaluator/benchmark_checks.py) and [judge](../voice_evaluator/judge.py) | Code checks exact values, identity, timestamps and history. An optional judge assesses meaning against cited evidence. A model cannot supply absent events. |
| Report | [Reporter](../voice_evaluator/report.py) | Show input, expected result, observations and per-check verdicts. Keep source evidence separate from derived reports. |

### Worked contract

The [address-bar case](../dataset/voice-agent-evaluator-benchmark-browser-en-001/cases/BROWSER-ADDRESS-01/case.json) starts on a blank tab with the native address field unfocused. The WAV requests a lowercase phrase and forbids Enter and suggestion selection. At completion the field must be visible, focused and equal to `quiet morning light`. The tab must remain blank. Pressing Enter fails the corresponding check even if the URL stays unchanged. A gap in observation leaves the absence of Enter unverifiable. A visible result alone cannot prove the tool used.

The dictation and execution stages each have a 60-second limit. The whole attempt has a separate 180-second cap. Record the active stage on timeout. See the [capture contract](../dataset/voice-agent-evaluator-benchmark-browser-en-001/cases/BROWSER-ADDRESS-01/expectations/capture-contract.json).

## Trust and deployment

- The standalone Python launcher owns selection, timing, cleanup and reporting. One project-local Live Helper owns native permissions. Terminal needs no Accessibility or Input Monitoring grants.
- The agent journal binds messages and turns. The independent observer supplies outcome evidence. A tool response or success claim cannot verify an app change.
- For persistent changes, read authoritative records before and after the attempt. For example, a draft revision needs the same draft ID, preserved fields, final content and dispatch history. A local note can verify only a local-file task.
- Simulation uses a separate grading path. The four suites assess the end-to-end task, live conversation, execution agent and sub-agent boundaries. Missing component observations limit what can be scored.

## Metric collectors

Metric collectors supply system-specific observations to the evaluator. They do not grade tasks or control the tested app. The desktop address-bar runner starts them before dictation and finishes them after the independent browser capture. It bounds worker lifetime by the remaining run deadline. Collector failures appear in sealed diagnostics.

The built-in `desktop_session` collector is optional by default for Codex. It reads only the journal bound to the current workspace, thread and turn. A scoped delta covers the recorded thread. It has partial usage coverage because the journal does not establish every request or child invocation. The collector emits no estimated charges. The bundle seals counters and scope identifiers without copying journal messages.

Set `VOICE_AGENT_EVALUATOR_METRIC_COLLECTORS` to a JSON object mapping each system to its metric family bindings. The following example explicitly selects the default collector.

~~~json
{
  "codex": {
    "token_usage": {
      "mode": "optional",
      "kind": "desktop_session",
      "version": 1,
      "parameters": {},
      "timeout_seconds": 1
    }
  }
}
~~~

For a disabled family use `{"mode": "disabled"}`. Use `required` to retain applicable cases in required coverage even when collection fails. Missing telemetry leaves task results intact.

Trusted installed plugins register a factory in the `voice_agent_evaluator.metric_collectors` Python entry-point group. The factory returns an object with `interface_version = 1` and the methods below. The worker fixes the target context and passes operator parameters as JSON-compatible objects. A separate process limits failure propagation. It runs with the operator's filesystem permissions, so install plugins from sources you trust.

| Method | Contract |
| --- | --- |
| `begin(context, parameters)` | Return a worker-local handle. Capture a pre-input baseline when available. |
| `observe(handle, checkpoint)` | Optional checkpoint hook for runners that request an intermediate observation. |
| `finish(handle, binding)` | Return coverage, reason for gaps, observations, evidence and optional token request events. Unknown values stay namespaced by metric family. |
| `close(handle)` | Release resources after collection. The runner terminates a worker that crashes or exceeds its deadline. |

The run seals the bundle at `evidence/metrics/collectors.json`. The bundle's version, run ID and collector family map identify the source. Each family entry records its mode, collector name, interface and package versions, coverage, reasons, observations, evidence and diagnostics. A plugin can supply non-overlapping token request events only when it has provider request IDs. The evaluator retains evaluator judge consumption separately.

## Progress and next milestones

| Milestone | Current evidence | Exit criterion |
| --- | --- | --- |
| Offline evaluation | Synthetic records, artifact hashes, regression tests and a reproducible demo | Keep fixture validation separate from live performance claims. |
| Desktop qualification | Audio delivery, dictation and browser capture have been exercised. The submission framing fix has offline coverage. | Repeat from standalone Terminal with the single helper. Verify submission and collect eligible turn-bound evidence, including trace coverage. |
| Browser portability | The policy defaults to any browser unless the prompt narrows it. The collector currently supports prepared Chrome only. | Resolve the actual target on a second browser and reject ambiguous windows. Identify evidence gaps for suggestion choice and tool attribution. |
| File and provider cases | Five additional spoken cases have prepared assets. A text-only file pilot covered a local note. | Bind isolated sources, add runners and verify edit and send histories against independent observers. |
| Coverage and calibration | Twenty-five original tasks still need fixtures. Hosted adapters exist. | Materialize the remaining tasks, validate spoken responses when required and calibrate semantic judgments against reviewed labels. |

[Input, output and evidence format requirements](evaluator-record-schema.md)
