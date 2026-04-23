# Operation Control And Provenance

This note defines the generic control model used to keep the runtime closed
while still letting developers compose richer behaviors such as OpenClaw-like
capability retrieval and typed context injection.

## Design goal

The runtime must let developers build advanced agents without forcing them to
re-implement a private control plane inside a design-pattern plugin.

That implies three requirements:

1. every critical operation crosses a canonical chokepoint
2. every inserted context segment is observable as a typed unit
3. observability must separate semantics, mechanism, and trigger path

The point is not to constrain developers with a heavy API. The point is to
offer a small set of reusable bricks that are easier to use than bypassing.

## Three planes

The clean mental model is a three-plane architecture.

| Plane | Responsibility | Typical runtime surfaces |
| --- | --- | --- |
| Control plane | Sequence, authorize, block, transform | Mealy transitions, pre/post hooks, control plugins |
| Operation plane | Execute atomic runtime actions | `llm_call()`, `tool_call()`, `memory_read()`, `memory_write()`, `send_message()` |
| Resource plane | Provide typed resources and context segments | `ContextContract`, `MemoryContract`, `SharedContextContract`, tool results, session state |

The Mealy machine stays small and strong: it sequences operations. It does not
need to encode the full business semantics of memory, skills, or global state.

## Context provenance model

Every `ContextPart` now carries structured provenance.

The runtime separates:

- `role`: what the content means semantically
- `provenance.mechanism`: how it entered the context
- `provenance.trigger`: what decided that this happened
- `provenance.actor`: who exercised that decision

This solves a core interpretability problem: the same information may reach the
model through different paths.

Examples:

- a memory snippet injected because a DP deterministically asked for it
- the same memory surfaced by a tool call chosen by the LLM
- a tool result inserted as evidence after execution
- a shared-state snapshot injected by runtime policy

The content may be similar. The control story is not.

## Canonical context chokepoint

The runtime now treats context assembly as a first-class chokepoint.

Flow:

```text
Context providers
  -> collect_context
  -> pre_context_assembly
  -> ContextAssemblerPlugin
  -> post_context_assembly
  -> pre_llm_call
  -> LLM
```

This gives one place to:

- block a segment before it reaches the model
- redact or rewrite a segment
- verify provenance completeness
- emit a stable `context_assembled` event for IoC and XAI analysis

## State and ingress closure

Closure is not only about LLM and tools.

The runtime also needs visible chokepoints for:

- user or external input
- user or external output
- memory reads
- memory writes

These surfaces now pass through hooks as well, so observability and policy can
see the same runtime operations that patterns and plugins rely on.

## Why this stays generic

This model is intentionally minimal.

- It does not force developers to use OpenClaw.
- It does not expose internal intents as a mandatory public MAS-Lab API.
- It does not require every plugin to know about IoC metrics.

Instead it offers composable primitives:

- typed context contribution
- structured provenance
- canonical control hooks
- operation-level observability

Simple agents keep the defaults. Advanced presets can add richer retrieval,
policy, or provenance without changing the runtime core.

See [runtime-presets.md](runtime-presets.md) for the canonical split between
the minimal `simplemas` assembly and the advanced `openclaw` assembly.

## Link to the 7 interpretability levels

This structure is what makes trace-only interpretability useful.

- L1-L2 need stable operation boundaries and causal ancestry
- L3 needs typed schema-level evidence
- L4-L6 need segment-level provenance and replayability
- L7 benefits from a clear distinction between observed evidence and model-only claims

Without typed context segments and canonical chokepoints, a large part of that
interpretability collapses into opaque prompt text.
