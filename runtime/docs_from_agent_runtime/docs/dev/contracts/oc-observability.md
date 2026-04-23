# OpenClaw Observability Model

This document defines the canonical observability model for the advanced
`openclaw` preset.

It focuses on runtime evidence, not on product UI.

## Design goal

The runtime must support three progressively richer observability levels
without forcing the same cost, sensitivity, or storage behavior on every run.

The OpenClaw-compatible requirement is not full forensic export everywhere.

It is:

1. stable runtime evidence surfaces
2. typed context and provenance metadata
3. explicit routing and retention choices

## Three observability levels

### Level 1 — Observe

Goal: record runtime operations and provenance of effects.

Questions answered:

- which runtime step happened
- which model or tool call ran
- what entered or left the context
- who triggered the operation

Required material:

- Mealy state and DP phase markers
- hook-time operation boundaries
- timestamps, identifiers, and latencies
- chunk provenance without heavy semantic enrichment

This is the minimum production level.

### Level 2 — Interpret

Goal: reconstruct the typed operational story.

Questions answered:

- whether a chunk was memory, ontology, instruction, tool result, or shared context
- whether it came from runtime policy, DP intent, plugin mutation, or post-tool insertion
- what semantic role and mechanism it carried

Required material:

- all Level 1 data
- typed `ContextPart` roles and placements
- provenance fields such as mechanism, trigger, actor, source type, and source ID
- stable parent/child event links

This is the minimum level for runtime-level explainability.

### Level 3 — Cognitive

Goal: support IoC and higher-order failure analysis.

Questions answered:

- what was chosen by the LLM versus injected deterministically
- whether evidence was missing, stale, contradictory, or policy-forced
- whether the failure is plausibly about routing, memory, verification, or context selection

Required material:

- all Level 2 data
- validation outcomes and guardrail results
- enough working-memory metadata to explain retention, compaction, and freshness decisions
- phase alignment between execution state, DP phase, and context operations

This is the minimum level for cognitive challenge analysis.

## Metadata plane

Each event or context segment should be classifiable by observability metadata.

The canonical fields are:

| Field | Purpose |
| --- | --- |
| `observability_level` | Distinguishes Level 1, 2, or 3 material |
| `sensitivity` | Controls export and retention policy |
| `routing_scope` | Distinguishes local, specialist-agent, or platform routing |
| `retention_class` | Distinguishes ephemeral, session, incident, or long-term storage |
| `latency_class` | Distinguishes inline, near-realtime, or offline consumers |
| `cost_class` | Distinguishes cheap, moderate, or expensive downstream processing |
| `consumer` | Names the primary downstream consumer such as guardrail, operator, evaluator, or IoC metric pipeline |

These fields do not all need to be emitted in the same way today, but they are
the canonical schema for future routing and export policy.

## Routing model

Observability data does not have a single required destination.

### Local runtime

Use for:

- inline policy decisions
- sensitive material that should not leave the worker
- cheap guards such as tool-loop detection, redaction, or sandbox denial

### Specialist analysis agent

Use for:

- session- or incident-scoped interpretation
- contradiction analysis
- evidence-completeness checks
- cognitive-failure triage without burdening the hot path

### Platform sink

Use for:

- OTel or JSONL trace export
- fleet-level quality, cost, and policy trends
- benchmark storage and offline evaluation

The intended direction is selective promotion:

```text
local -> specialist agent -> platform
```

not mandatory export of all runtime evidence.

## Current runtime support

The current runtime already provides the following observability foundations.

| Capability | Status | Runtime anchor |
| --- | --- | --- |
| Operation boundaries for model/tool/memory/user I/O | Implemented | hooks plus runtime wrappers |
| Structured `context_assembled` event | Implemented | `ObservabilityPlugin` |
| Segment provenance export | Implemented | `ContextPart.to_observability_dict()` |
| Context-assembly interception events | Implemented | `pre_context_assembly` / `post_context_assembly` |
| Memory-read lifecycle events | Implemented | `memory_read_start` / `memory_read_end` |
| User input/output events | Implemented | observability plugin |

## Current MAS-Lab alignment

`mas-lab` can already consume runtime traces for:

- benchmark runs
- trajectory reconstruction
- IoC metric computation where the current trace is sufficient
- experiment-level comparison between profiles or overlays

This means the current stack already supports a meaningful Level 1 to Level 2
bridge for many scenarios.

## Remaining gaps

All previously identified gaps have been resolved as of v0.2.0:

| Gap | Status | Implementation |
| --- | --- | --- |
| Explicit observability routing metadata in the recorder path | ✅ Done | `TraceEvent.routing` dict + `ObservabilityRouter` + `ExportPolicy` (GV7) |
| Working-memory retention and drop reasons | ✅ Done | `RetentionPolicy` + `WorkingMemoryAnnotation` (M6); `MemoryContextPlugin` tracks per-item verdicts |
| Validation outcome linkage into the same evidence chain | ✅ Done | `TraceEvent.event_id` + `cause_id` causal chains (O7/D6); `GV6` standardized metadata |
| Specialist-agent or platform-directed observability export policy | ✅ Done | `ObservabilityRouter` with `ExportPolicy` — 3-tier routing (local/specialist/platform) |

### Level 3 implementation

L3 cognitive observability is now available via:

- `ObservabilityLevel` enum (`L1_OBSERVE`, `L2_INTERPRET`, `L3_COGNITIVE`)
- `classify_event_level()` — auto-classifies every `TraceEventKind`
- L3 event kinds: `WORKING_MEMORY_ANNOTATION`, `COGNITIVE_ASSESSMENT`
- `TraceEvent.to_dict()` auto-includes `observability_level` field
- `ExportPolicy.default()` routes L3 events to local sink (cognitive analysis)

## MAS-Lab comparison

| Surface | MAS-Lab current state |
| --- | --- |
| Runtime trace ingestion | Consumes JSONL and runtime traces with full routing and observability-level metadata |
| IoC metrics from trace-only evidence | Strong for monotone checks; compaction, freshness, and working-memory metadata now emitted |
| Cross-run comparison | Present through benchmarks and trace analysis; retention/drop explanations available for context diff analysis |
| Specialist or platform observability routing | First-class analysis path via `ObservabilityRouter` + `ExportPolicy` three-tier routing |

## Practical rule

The `openclaw` preset should enable richer observability by adding metadata and
policies around the same recorder and hook surfaces.

It should not create a separate hidden trace model that bypasses the runtime.

Companion documents:

- [oc-architecture.md](oc-architecture.md)
- [oc-validation-and-governance.md](oc-validation-and-governance.md)
- [oc-preset-checklist.md](oc-preset-checklist.md)
