# OpenClaw Validation and Governance Planes

This document defines the canonical validation and governance model for the
advanced `openclaw` preset.

The key principle is that validation and governance are orthogonal planes over
the runtime, not private logic hidden inside a design pattern.

## Design goal

OpenClaw-style behavior depends on more than tool hooks.

It requires explicit planes for:

1. tool-call guardrails
2. compaction quality checks
3. sandbox and environment policy
4. session-memory freshness and visibility controls

Each plane should map to stable runtime surfaces rather than to ad hoc prompt
instructions.

## Plane 1 — Tool-call guard plane

This plane governs what happens immediately before and after a tool call.

Typical concerns:

- allow or deny a tool call
- rewrite parameters when policy requires it
- detect loops or repeated unsafe retries
- attach outcome and guard metadata to the trace

Current runtime anchors:

- `pre_tool_call`
- `post_tool_call`
- `ToolContract`
- `BudgetContract`
- `SandboxContract`
- `TBACContract`

Current status: partially implemented as generic governance surfaces. The
advanced preset still needs an explicit policy bundle that makes OpenClaw-like
tool control a documented composition rather than an implicit custom setup.

## Plane 2 — Compaction safeguard plane

This plane governs whether compaction, summarization, or context reduction is
acceptable before the transformed state becomes authoritative.

Typical concerns:

- preserve identifiers or recent turns
- block unsafe summaries
- retry compaction when quality is unacceptable
- flush or synchronize working-memory state around compaction

Current runtime anchors:

- `ContextManagerContract`
- context assembly chokepoints
- provenance-rich `context_assembled` events

Current status: partial. The runtime has the right structure for context
assembly and observability, but not yet a fully explicit compaction safeguard
service with quality policy and replay-friendly semantics.

## Plane 3 — Sandbox and environment policy plane

This plane governs filesystem, shell, network, and other environment-sensitive
actions.

Typical concerns:

- filesystem allowlists
- command restrictions
- egress checks
- SSRF-like restrictions for remote services

Current runtime anchors:

- `SandboxContract`
- `pre_tool_call`
- tool-level policy plugins

Current status: implemented at the generic governance level. The advanced
preset mainly needs a documented OpenClaw-style policy bundle and compatibility
tests rather than a new runtime boundary.

## Plane 4 — Session-memory freshness plane

This plane governs whether recalled or propagated state is still acceptable for
use in the current reasoning step.

Typical concerns:

- whether a recalled item is stale
- whether session-derived context should be visible outside its scope
- whether compaction and recall remain synchronized
- whether old evidence is reused beyond its freshness window

Current runtime anchors:

- `MemoryContract`
- `pre_memory_read` / `post_memory_read`
- `ContextPart.provenance`
- context assembly and retention policies

Current status: partial. The runtime now exposes the needed chokepoints and
provenance fields, but freshness policy itself is still mostly a preset-level
or future plugin concern.

## Governance versus validation

These planes are related but not identical.

| Concern | Role |
| --- | --- |
| Governance | Decides what is allowed, denied, or scoped |
| Validation | Checks whether the produced or transformed artifact remains acceptable |
| Observability | Records enough evidence to explain those decisions later |

Examples:

- blocking a tool call is governance
- checking whether a compaction result preserved required identifiers is validation
- recording both outcomes for later analysis is observability

## Current runtime support

| Capability | Status | Runtime anchor |
| --- | --- | --- |
| Tool-call governance surfaces | Implemented | governance contracts plus tool hooks |
| Context-assembly interception | Implemented | `pre_context_assembly` / `post_context_assembly` |
| Provenance-rich context emission | Implemented | `ContextPart` and observability plugin |
| Memory-read visibility | Implemented | memory-read hooks and events |
| Fully explicit compaction safeguard service | Partial | future dedicated policy and validation layer |
| Session freshness validation bundle | Partial | future preset/plugin layer |

## MAS-Lab comparison

| Surface | MAS-Lab current state | MAS-Lab future state after extensions |
| --- | --- | --- |
| Governance regression checks | Can validate many runtime and trace-level properties once emitted | Same, with more direct checks for compaction and freshness policy outcomes |
| Compaction comparison | Possible only when the runtime exposes enough before/after evidence | Stronger once compaction safeguards and quality results are emitted as first-class events |
| Verification-plane benchmarking | Partially possible through scenario design and trace analysis | Stronger once validation outcomes are standardized across runs |
| Session-memory freshness experiments | Limited by current freshness metadata | Becomes direct once freshness windows and stale-use outcomes are emitted |

## Practical implication for the `openclaw` preset

The advanced preset should be a documented bundle of governance and validation
plugins over the existing runtime planes.

It should include:

- tool-call guard policies
- sandbox policy profiles
- compaction safeguard policy
- session-memory freshness checks
- observability linking those outcomes back to runtime evidence

It should not move these decisions into prompt-only logic.

Companion documents:

- [oc-architecture.md](oc-architecture.md)
- [oc-observability.md](oc-observability.md)
- [oc-preset-checklist.md](oc-preset-checklist.md)
