# OpenClaw-Compatible Runtime Architecture

This document is the canonical developer-facing design for OpenClaw-style
behavior in `agent-runtime`.

It defines the stable vocabulary, the minimum runtime surfaces that must exist,
and the architectural constraints for the advanced `openclaw` preset.

It does not define a separate runtime kernel.

The `openclaw` preset is an assembly built on the same generic runtime bricks
documented in [runtime-presets.md](runtime-presets.md).

## Scope

The goal is to support OpenClaw-like behavior without hiding core control logic
inside a design-pattern plugin or product-specific facade.

This implies:

1. the Mealy machine remains the execution semantics
2. hooks remain the interception plane
3. contracts remain the typed semantic plane
4. validation and governance remain orthogonal to design-pattern logic
5. observability remains explicit and progressive rather than implicit and monolithic

## Stable vocabulary

These terms are normative for the OpenClaw-compatible design.

| Term | Meaning |
| --- | --- |
| Control plane | Sequence, authorize, block, transform, and steer runtime operations |
| Operation plane | Atomic runtime actions such as `llm_call()`, `tool_call()`, `memory_read()`, `memory_write()`, and `send_message()` |
| Resource plane | Typed resources that participate in the run such as tools, memory, shared context, and typed prompt segments |
| Validation plane | Checks whether an action, transformed context, or state transition remains acceptable |
| Governance plane | Decides what is allowed and what boundaries apply |
| Observability plane | Emits structured runtime evidence for operators, evaluators, and downstream analysis |
| Working memory | The session-scoped, annotated material from which context is selected, summarized, retained, or dropped |
| Context segment | A typed `ContextPart` eligible for prompt assembly |
| Provenance | Structured metadata that separates semantics, mechanism, trigger path, actor, and source identity |

The last two terms are especially important. OpenClaw-style behavior depends on
context and evidence being explicit units rather than opaque prompt blobs.

## Architectural invariant

OpenClaw-style behavior must emerge from composition, not from a private loop.

That means:

- no direct prompt mutation outside the context-assembly chokepoint
- no direct side channel around runtime operations
- no collapsing of validation into prompt instructions alone
- no special runtime path that bypasses contracts and hooks

This is the core compatibility rule. The advanced preset may add policy,
working-memory behavior, retrieval, or validation, but it must not fork the
runtime substrate.

## Minimum required runtime surfaces

An OpenClaw-compatible preset requires the following surfaces to exist as
stable runtime boundaries.

| Surface | Why it is required | Current anchor |
| --- | --- | --- |
| `pre_context_assembly` / `post_context_assembly` | Context insertion must be inspectable, modifiable, and blockable before reaching the LLM | Hook basis |
| `pre_llm_call` / `post_llm_call` | Prompt assembly, model execution, and response observability must stay canonical | Hook basis + `ModelAccessContract` |
| `pre_tool_call` / `post_tool_call` | Tool policy, loop detection, and result provenance need one stable tool boundary | Hook basis + `ToolContract` |
| `pre_memory_read` / `post_memory_read` | Memory recall must be independently observable from prompt assembly and tool execution | Hook basis + `MemoryContract` |
| user input / output surfaces | External ingress and egress must remain visible to policy and observability | Runtime chokepoints |
| `ContextContract` + `ContextPart` | Typed context units and provenance are required for evidence-level interpretation | Resource plane |
| `RecorderContract` | Runtime events must be exportable independently from product UI | Observability plane |
| `ControlContract` | Steering, interruption, checkpoint, and resume semantics must remain explicit | Control plane |

Without these surfaces, OpenClaw-like behavior degenerates into prompt-only
heuristics.

## Why Mealy, hooks, and contracts all remain necessary

OpenClaw-compatible behavior needs three dimensions simultaneously.

| Runtime concern | Required mechanism |
| --- | --- |
| Temporal execution meaning | Mealy state and DP phase alignment |
| Interception and policy control | Hooks at canonical chokepoints |
| Typed semantic interpretation | Contracts and structured context segments |

This is the minimal sufficient trio for runtime-level observation,
interpretation, and cognitive analysis.

The Mealy machine says where the runtime is in the execution story.
Hooks say where the runtime can be intercepted and recorded.
Contracts say what typed thing crossed that boundary.

## Working-memory architecture

OpenClaw-style behavior should be understood as a working-memory architecture,
not only as prompt assembly.

The runtime should treat the following as views over related material:

- candidate context segments
- recalled memories
- tool results eligible for reuse
- summaries and compaction outputs
- freshness, visibility, and retention annotations
- provenance and derivation links

The current split in `agent-runtime` is:

- `MemoryContract` for memory storage and recall
- `ContextContract` for typed prompt contribution
- `ContextAssemblerPlugin` for final ordering and budget enforcement
- observability metadata for why a chunk was kept, dropped, or rewritten

This split should be preserved even in the advanced preset.

## Validation and governance as orthogonal planes

OpenClaw-style profiles need more than control and context.

They need validation and governance to remain separate from design-pattern
reasoning.

The intended split is:

- design patterns decide reasoning flow
- governance decides what is allowed
- validation checks whether transformed context or output remains acceptable
- observability records enough material to explain those decisions later

This is especially important for compaction, tool calls, freshness, and
session-memory behavior.

See [oc-validation-and-governance.md](oc-validation-and-governance.md)
for the canonical verification-plane definition.

## What is implemented today

The current runtime already provides the following OpenClaw-compatible bricks.

| Capability | Status | Runtime anchor |
| --- | --- | --- |
| Typed context provenance | Implemented | `ContextPart.provenance` and `ContextProvenance` |
| Context-assembly chokepoint | Implemented | `pre_context_assembly` / `post_context_assembly` |
| Memory-read observability surfaces | Implemented | `pre_memory_read` / `post_memory_read` |
| User input/output observability surfaces | Implemented | runtime wrappers and observability plugin |
| Richer `context_assembled` events | Implemented | `ObservabilityPlugin` |
| Advanced preset split `simplemas` vs `openclaw` | Documented | [runtime-presets.md](runtime-presets.md) |

## What remains preset-level or future work

The following areas are not fully implemented as first-class runtime services
yet, even though the architecture now has the right shape for them.

| Area | Current status | Likely realization |
| --- | --- | --- |
| Routed observability destinations | Partial | recorder backends or export policy plugins |
| Compaction safeguards | Partial | dedicated compaction policy and validation surfaces |
| Session-memory freshness controls | Partial | working-memory metadata and validation plugins |
| Tool-loop and policy bundles | Partial | governance plugins attached to the preset |
| Working-memory annotations beyond context provenance | Partial | typed store metadata plus compaction interfaces |

## Canonical composition rule

The OpenClaw preset should be implemented as:

```text
simplemas
  + richer retrieval and context-selection plugins
  + working-memory annotations and freshness policies
  + validation plugins around tool calls and compaction
  + richer provenance and observability routing
```

It should not be implemented as:

```text
special runtime loop
  + ad hoc prompt mutation
  + policy hidden inside prompts
  + private product-only state semantics
```

## Relation to MAS-Lab

`agent-runtime` provides the runtime evidence surfaces.

`mas-lab` should remain the place where those surfaces are evaluated,
compared, benchmarked, and interpreted across experiments.

That split is intentional:

- runtime docs define the stable operational semantics
- MAS-Lab notes and experiments compare current behavior with future extensions

Companion documents:

- [oc-observability.md](oc-observability.md)
- [oc-validation-and-governance.md](oc-validation-and-governance.md)
- [oc-preset-checklist.md](oc-preset-checklist.md)
