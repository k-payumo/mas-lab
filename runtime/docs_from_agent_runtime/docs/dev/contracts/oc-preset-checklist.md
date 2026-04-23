# OpenClaw Preset Implementation Checklist

This checklist is the canonical implementation tracker for the advanced
`openclaw` preset.

It is grouped by the five workstreams that matter most for the preset:

- observability
- working memory
- governance
- compaction
- validation

Status values:

- `implemented`
- `partial`
- `future`

## Observability

| Item | Status | Notes |
| --- | --- | --- |
| Canonical operation boundaries for model, tool, memory, and user I/O | implemented | Present through hooks and runtime wrappers |
| Structured `context_assembled` event with segment export | implemented | Present in `ObservabilityPlugin` |
| Context provenance fields separating semantics, mechanism, trigger, and actor | implemented | Present in `ContextPart.provenance` |
| Progressive observability model Levels 1, 2, and 3 | documented | Canonical in [oc-observability.md](oc-observability.md) |
| Recorder-level routing metadata for local vs specialist vs platform sinks | partial | Architecture is defined; export policy is not yet fully implemented |
| Working-memory retention or drop reasons in the trace | future | Needed for stronger Level 3 interpretation |

## Working memory

| Item | Status | Notes |
| --- | --- | --- |
| Memory-read chokepoints | implemented | `pre_memory_read` / `post_memory_read` |
| Typed prompt contribution via `ContextContract` | implemented | Stable runtime surface |
| Context assembly as the sole final prompt writer | implemented | `ContextAssemblerPlugin` |
| Provenance on each exported context segment | implemented | Already emitted in context events |
| Rich working-memory annotations beyond segment provenance | partial | Architecture is ready, but the annotated-store semantics are still incomplete |
| Session-memory freshness policy | future | Requires explicit freshness metadata and validation plugins |

## Governance

| Item | Status | Notes |
| --- | --- | --- |
| Budget checks on tool and LLM calls | implemented | `BudgetContract` |
| Sandbox checks on tool calls | implemented | `SandboxContract` |
| Task-scoped access control | implemented | `TBACContract` |
| OpenClaw-style tool guard bundle | partial | Generic governance exists; preset-specific bundle still needs explicit packaging |
| Routed observability export policy by sensitivity and consumer | future | Needed to operationalize local vs specialist vs platform split |

## Compaction

| Item | Status | Notes |
| --- | --- | --- |
| Context trimming and summarization hook point | partial | Present through `ContextManagerContract`, but not yet a dedicated compaction service |
| Before/after context assembly evidence | implemented | Context assembly events are already emitted |
| Compaction safeguard policy | future | Needs identifier preservation, retry, and quality semantics |
| Compaction-specific validation outcomes in the trace | future | Needed for MAS-Lab benchmarking and replay-friendly analysis |

## Validation

| Item | Status | Notes |
| --- | --- | --- |
| Tool-call validation boundary | implemented | Tool hooks and governance contracts |
| Context insertion validation boundary | implemented | `pre_context_assembly` / `post_context_assembly` |
| Validation as a plane separate from design-pattern logic | documented | Canonical in [oc-validation-and-governance.md](oc-validation-and-governance.md) |
| Session freshness validation | partial | Surfaces exist; policy layer still incomplete |
| Compaction quality validation | future | Requires dedicated validation and emitted outcomes |
| Full OpenClaw verification bundle | future | Final preset composition still needs concrete plugin packaging |

## Recommended implementation order

1. Finish preset-level observability routing metadata.
2. Add working-memory freshness metadata and stale-use checks.
3. Package OpenClaw-style governance as an explicit preset bundle.
4. Introduce compaction safeguards with emitted validation outcomes.
5. Benchmark the resulting preset in MAS-Lab against current traces.

## Companion documents

- [oc-architecture.md](oc-architecture.md)
- [openclaw-preset-requirements.md](openclaw-preset-requirements.md)
- [oc-observability.md](oc-observability.md)
- [oc-validation-and-governance.md](oc-validation-and-governance.md)
