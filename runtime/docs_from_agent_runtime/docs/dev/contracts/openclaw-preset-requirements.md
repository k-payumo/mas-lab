# OpenClaw Preset Requirements

This document is the normative requirements page for the advanced `openclaw`
preset.

It defines what the preset must preserve if the goal is not only broad
feature similarity, but replayable behavioral equivalence under a fixed
scenario.

This page complements two other documents:

- [oc-architecture.md](oc-architecture.md) defines the stable architecture and
  invariants.
- [oc-preset-checklist.md](oc-preset-checklist.md) tracks implementation
  progress.

This page answers a different question: what must be true before the preset can
claim OpenClaw-compatible behavioral semantics.

## Normative language

The key words MUST, SHOULD, and MAY are to be interpreted as normative
requirements.

## MAS Framework fit

The `openclaw` preset belongs primarily to `agent-runtime`, but its strongest
requirements span the full stack.

| Layer | Responsibility |
| --- | --- |
| `agent-runtime` | Define the canonical runtime surfaces, evidence shapes, and preset semantics |
| `mas-ctl` | Freeze topology, routing envelope, and lifecycle conditions for a scenario |
| `mas-lab` | Replay, compare, and certify equivalence or explain divergence |

The preset MUST therefore be specified as a runtime composition that exposes
testable evidence to the higher layers. It MUST NOT rely on hidden product-only
state or a private execution loop.

## Architectural baseline

The `openclaw` preset MUST satisfy all invariants already defined in
[oc-architecture.md](oc-architecture.md).

In particular, it MUST preserve:

1. Mealy-machine execution semantics
2. hook-based interception at canonical chokepoints
3. typed semantic contracts for model, memory, tools, context, messaging,
   control, and observability
4. validation and governance as planes orthogonal to design-pattern logic
5. explicit observability rather than prompt-only interpretation

## Required runtime surfaces

The preset MUST keep the following surfaces as stable, inspectable boundaries.

| Surface | Requirement |
| --- | --- |
| Context assembly | All prompt-visible material MUST pass through the context-assembly chokepoint |
| Model execution | Every model call MUST remain observable and attributable through canonical runtime surfaces |
| Tool execution | Every tool exposure and invocation MUST remain governed and observable through one stable boundary |
| Memory recall | Memory reads and writes MUST remain distinguishable from tool calls and prompt assembly |
| Messaging and delegation | Agent-to-agent routing MUST remain explicit and policy-checkable |
| Control | Pause, resume, abort, checkpoint, restore, and steer operations MUST remain first-class control events |
| Observability | Runtime evidence MUST be exportable independently from any product UI |

These requirements correspond to the existing contract inventory in
[index.md](index.md).

## Equivalence target

When the preset is used in an equivalence scenario, it MUST support evaluation
against the following target:

1. same effective capability surface for the scenario
2. same effective context seen by the model at each control-relevant step
3. same routing and delegation decisions after normalization
4. same tool-call sequence and normalized arguments
5. same validation and governance outcomes
6. same checkpoint, steering, and interruption semantics
7. same replayable evidence sufficient to explain the run

The preset MAY use different internal implementations, but it MUST preserve
these behavioral boundaries.

## Requirement set

### R1. Deterministic context assembly

The preset MUST make context assembly semantically deterministic.

This means:

1. `ContextPart` ordering rules MUST be explicit and stable.
2. Context normalization rules MUST be deterministic for a fixed scenario.
3. Every injected segment MUST carry provenance sufficient to identify source,
   mechanism, trigger path, and actor.
4. Compaction, trimming, or rewriting MUST emit retention and drop reasons.
5. The final context presented to the model MUST be reconstructible from
   recorded evidence.

Without these properties, replay cannot certify that the model saw the same
effective context.

### R2. Explicit working-memory semantics

The preset MUST define working memory as more than raw memory I/O.

This means:

1. recalled material MUST expose stable classification metadata
2. session-derived material MUST expose freshness and visibility metadata
3. compaction outputs MUST remain attributable to their inputs
4. memory-read evidence MUST be sufficient to explain why material was reused,
   rewritten, retained, or dropped

`MemoryContract` and `ContextContract` are necessary but not sufficient on
their own. The preset MUST add working-memory semantics above those boundaries.

### R3. Topology and delegation governance

The preset MUST preserve explicit topology semantics.

This means:

1. route visibility MUST be policy-checkable
2. delegation eligibility MUST be explicit per scenario or policy envelope
3. topology restrictions MUST be replayable as evidence
4. blocked or rewritten routing decisions MUST emit normalized outcomes

Transport compatibility alone is not sufficient. The preset MUST keep routing
governance separate from transport mechanics.

### R4. Standard validation and governance outcomes

The preset MUST emit standardized outcomes for validation and governance
decisions that can affect behavior.

This includes at least:

1. tool allow or deny outcomes
2. sandbox decisions
3. budget decisions
4. freshness violations
5. compaction validation outcomes
6. steering overrides or control-plane interventions

Those outcomes MUST be represented in stable result shapes so that `mas-lab`
can compare them without product-specific decoding.

### R5. Causal observability and evidence routing

The preset MUST provide replay-grade observability, not only event capture.

This means:

1. events MUST preserve causal linkage across context, model, tools, memory,
   routing, and control
2. evidence MUST distinguish hot-path runtime events from downstream analysis
   or derived annotations
3. export policy SHOULD preserve enough routing metadata to explain which sink
   consumed which class of evidence

The preset MAY support multiple recorder backends, but it MUST preserve one
canonical event interpretation model.

### R6. Steering and streaming semantics

The preset MUST define explicit semantics for steering and, where present,
streaming behavior.

This means:

1. control actions that alter a live run MUST be recorded as first-class events
2. partial outputs or streaming-delivered context MUST be attributable in the
   evidence model
3. replay comparisons MUST be able to distinguish pre-steer, post-steer, and
   unaffected phases of execution

If streaming support is partial, the preset MUST say so explicitly and MUST NOT
claim full equivalence for streaming-dependent scenarios.

### R7. Same-session arrival policy

The preset MUST define an explicit policy for what happens when a new message
arrives for a session that already has an active run.

This policy MUST be explicit rather than emergent from incidental runtime
timing.

At minimum, the preset MUST define which of the following outcomes are
supported for a busy session:

1. queue the new message for a later turn
2. reject the new message
3. steer the active run
4. preempt the active run

If the preset supports richer queue semantics such as `collect`, `followup`,
`steer-backlog`, or `interrupt`, those MAY refine the requirement, but they
MUST still normalize to a stable arrival-policy vocabulary that `mas-lab` can
compare across runs.

The preset MUST also attach this policy to a stable session identifier.

That means:

1. the policy MUST be evaluated against a stable session key or equivalent
   session identity
2. it MUST NOT rely only on one isolated runtime invocation object
3. replay artifacts MUST preserve the session identity used for the decision

Finally, the preset MUST expose enough evidence for `mas-lab` to distinguish at
least these cases:

1. pre-steer phase
2. post-steer phase
3. aborted run
4. queued followup

Without this requirement, same-session concurrency can change behavior while
remaining invisible to replay and parity analysis.

### R8. Capability provenance

The preset MUST make the active capability surface replayable.

This means:

1. tool exposure MUST be attributable to a preset, bundle, plugin, or policy
2. dynamically activated capabilities MUST emit activation provenance
3. scenario-level capability freezes MUST be exportable as artifacts for
   comparison

Listing tool names is not enough. The preset MUST explain why a capability was
active.

## Conformance levels

The preset SHOULD be judged at three progressively stronger levels.

| Level | Meaning |
| --- | --- |
| L1: surface compatibility | The required runtime surfaces exist and remain canonical |
| L2: evidence compatibility | The preset emits sufficient normalized evidence for comparison |
| L3: replay equivalence | Fixed-scenario runs can be compared step by step for context, routing, calls, control, and outcomes |

The preset MUST NOT claim L3 equivalence unless R1 through R8 are satisfied for
the scenario class under test.

## Non-goals

The preset does not need to preserve:

1. identical internal implementation classes
2. identical plugin packaging
3. identical tool implementation inventory

It does need to preserve the behavioral boundary seen by a replay harness.

## Verification linkage

The runtime requirements on this page are intended to feed directly into
`mas-lab` replay and contract checks.

The corresponding evaluation-side guide is:

- [../../../mas-lab/docs/replay-equivalence-checklist.md](../../../mas-lab/docs/replay-equivalence-checklist.md)

The comparative synthesis documents are:

- [../../../docs/articles/mas-lab/behavioral-equivalence-for-openclaw-compatible-presets.md](../../../docs/articles/mas-lab/behavioral-equivalence-for-openclaw-compatible-presets.md)
- [../../../docs/articles/mas-lab/openclaw-replay-guarantees-matrix.md](../../../docs/articles/mas-lab/openclaw-replay-guarantees-matrix.md)
