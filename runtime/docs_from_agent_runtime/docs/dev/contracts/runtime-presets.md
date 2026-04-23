# Runtime Presets

This note formalizes the two runtime assemblies discussed in the control-plane
design notes.

The key point is that `simplemas` and `openclaw` are not alternate runtimes.
They are named compositions built on the same generic bricks:

- the same Mealy execution semantics
- the same operation chokepoints
- the same typed resource contracts
- the same observability envelope

That preserves closure, keeps defaults stable, and avoids encoding a second
private runtime inside a design-pattern plugin.

## Invariants

Any preset must preserve these invariants:

1. All external effects still cross canonical runtime surfaces.
2. Context still reaches the model only through typed `ContextPart` assembly.
3. Semantics, mechanism, and trigger path remain separately observable.
4. Governance and validation stay orthogonal to design-pattern logic.
5. Presets are additive assemblies, not forks of the runtime core.

This is why preset selection can stay optional and declarative. YAML defaults do
not need to change for the base runtime to remain usable.

## Preset intent

| Preset | Goal | Default posture |
| --- | --- | --- |
| `simplemas` | Minimal, explicit, easy-to-reason-about assembly | Baseline/default mental model |
| `openclaw` | Advanced retrieval, policy, provenance, and working-memory assembly | Optional advanced profile |

`simplemas` is the reference composition for teams that want a small control
surface and predictable runtime behavior.

`openclaw` is the reference composition for teams that want richer context
selection, stronger policy layers, and more aggressive observability without
rewriting the runtime.

## Assembly by plane

| Plane | `simplemas` | `openclaw` |
| --- | --- | --- |
| Control plane | Standard Mealy transitions, core pre/post hooks | Same Mealy base plus richer policy, validation, and context-intervention plugins |
| Operation plane | Plain `llm_call`, `tool_call`, `memory_read`, `memory_write`, `send_message` | Same operations, but with more policy and observability attached to them |
| Resource plane | Static tools, direct context providers, simple memory providers | Same contracts plus richer retrieval, working-memory annotations, compaction inputs, session-memory shaping |
| Governance plane | Basic budget, sandbox, and routing if configured | Stronger tool guardrails, compaction safeguards, session freshness checks, validation plugins |
| Observability plane | Operation traces and typed context segments | Same traces plus richer provenance, interpretation metadata, and specialist/platform routing |

The important constraint is that the right column never bypasses the left. The
advanced preset only adds layers around the same runtime boundaries.

## `simplemas`

`simplemas` is the canonical minimal assembly.

It assumes:

- a small number of context providers
- direct tool exposure
- no hidden retrieval policy beyond configured plugins
- observability focused on runtime events and typed assembled context

Use `simplemas` when you want:

- a baseline runtime that is easy to explain
- a stable substrate for experiments
- minimal surprise in control flow
- low operational overhead

Conceptually, it is:

```text
Mealy execution
  + core hooks
  + ContextAssemblerPlugin
  + standard contracts
  + optional governance plugins
  + standard observability
```

This profile is deliberately boring. That is a feature.

## `openclaw`

`openclaw` is the canonical advanced assembly.

It keeps the same runtime substrate but layers additional behavior around it:

- retrieval and context-selection plugins
- richer provenance on injected segments
- working-memory and session-memory shaping
- policy and validation plugins around tool calls and compaction
- optional specialist or platform-directed observability routing

Use `openclaw` when you need:

- aggressive control over what reaches the model
- stronger guarantees about evidence and policy paths
- support for compaction, retrieval, and session freshness as first-class concerns
- richer XAI and IoC material than raw operation traces alone

Conceptually, it is:

```text
simplemas
  + retrieval policy plugins
  + memory/session shaping plugins
  + validation and compaction safeguards
  + richer provenance and interpretation metadata
  + optional routed observability
```

This keeps OpenClaw-like behavior as an advanced preset, not as a special-case
runtime kernel.

## What presets must not do

Presets must not:

- introduce direct side channels around runtime operations
- inject prompt text outside `ContextAssemblerPlugin`
- collapse semantic role and insertion mechanism into a single field
- move governance logic into ad hoc prompt instructions
- require a different public MAS-Lab API for basic usage

If a preset needs a new capability, it should appear as one of:

- a new contract implementation
- a new hook-driven plugin
- a new governance or observability plugin
- a documented overlay/bundle that composes existing bricks

## Declarative activation

Preset choice should remain declarative.

That means:

- defaults stay aligned with the small generic runtime
- advanced behavior is enabled through overlays, bundles, or explicit plugin composition
- non-secret behavior belongs in YAML or equivalent versioned config, not ad hoc environment variables

The preset name is therefore a documentation and composition concept first.
It does not imply a new privileged runtime mode.

## Why this split matters

The split keeps three things true at once:

1. the base runtime stays understandable
2. advanced assemblies remain possible
3. IoC, XAI, and governance tooling can rely on stable evidence surfaces

Without this split, advanced behavior tends to disappear into opaque prompt
engineering or design-pattern code. Once that happens, control and
interpretability both degrade.
