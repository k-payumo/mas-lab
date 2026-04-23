# Replay Equivalence Checklist

This checklist defines how `mas-lab` should evaluate replayable behavioral
equivalence for a compatibility preset.

It is intentionally stricter than output comparison. The goal is to determine
whether two runs preserved the same effective behavior under a fixed scenario,
fixed topology envelope, fixed capability surface, and fixed model replay.

## MAS Framework fit

This checklist belongs in `mas-lab` because `mas-lab` is the comparison and
certification layer.

| Layer | Role |
| --- | --- |
| `agent-runtime` | Emits the runtime surfaces and evidence that make comparison possible |
| `mas-ctl` | Freezes topology, lifecycle, and orchestration envelope |
| `mas-lab` | Replays, normalizes, compares, and reports equivalence or divergence |

The runtime-side normative target is documented in the runtime preset
requirements.

## Preconditions

Before comparing two runs, `mas-lab` SHOULD require the following artifacts.

| Artifact | Why it is required |
| --- | --- |
| Scenario definition | Freezes the user task, inputs, and expected environment |
| Capability manifest | Freezes the effective tool and delegate surface |
| Topology manifest | Freezes reachable routes, delegates, and lifecycle envelope |
| Model replay configuration | Freezes provider behavior or replay source |
| Normalized event trace | Provides the causal comparison substrate |
| Context snapshots or context-assembly evidence | Proves what the model actually saw |
| Memory-read and memory-write evidence | Proves what remembered state was used |
| Validation and governance outcomes | Proves what was allowed, blocked, rewritten, or retried |

If one of these artifacts is missing, the result SHOULD be downgraded from
equivalence to partial comparability.

## Pass conditions

`mas-lab` SHOULD report replay equivalence only when all of the following pass.

### 1. Scenario freeze

- The same user-visible task and initial input are present.
- The same environment assumptions and fixture data are present.
- The same scenario-level stop conditions are present.

### 2. Capability freeze

- The same effective tool surface is exposed after normalization.
- The same delegate or subagent exposure is present after normalization.
- Capability provenance is stable enough to explain why each capability was
  active.

### 3. Topology freeze

- The same reachable edges are allowed.
- The same routing policy envelope is active.
- The same lifecycle constraints apply to specialist or delegated agents.

### 4. Context equivalence

- Each control-relevant model step can be mapped to a normalized context view.
- Context ordering, inclusion, and compaction decisions match after
  normalization.
- Divergences in retained, dropped, or rewritten context are explained by
  explicit evidence.

### 5. Working-memory equivalence

- Memory reads and writes occur at the same normalized decision points.
- Recalled items match after normalization.
- Freshness and visibility semantics match for session-derived material.
- Compaction outputs remain attributable to the same upstream material.

### 6. Tool and agent action equivalence

- Tool-call sequence matches after normalization.
- Tool arguments match after normalization.
- Delegation or subagent branches match after normalization.
- Rejected calls are represented explicitly rather than disappearing from the
  trace.

### 7. Validation and governance equivalence

- Allow, deny, retry, rewrite, and downgrade decisions match after
  normalization.
- Sandbox, budget, and policy outcomes are observable.
- Validation outcomes for freshness, compaction, or policy gates are present
  where relevant.

### 8. Control equivalence

- Pause, resume, abort, checkpoint, restore, and steer events match when the
  scenario uses them.
- Streaming-sensitive scenarios distinguish pre-intervention and
  post-intervention phases.
- Control-plane changes are reflected in downstream tool, model, and routing
  behavior.
- Same-session arrival-policy decisions are comparable after normalization.
- Replay can distinguish at least `queued_followup`, `pre_steer`,
  `post_steer`, and `aborted_run` when the scenario exercises them.

### 9. Outcome equivalence

- Final user-visible outputs match after normalization.
- Intermediate operator-visible outcomes match when they affected execution.
- Any divergence is classified with a concrete upstream cause.

## Normalization rules

`mas-lab` SHOULD normalize differences that do not change behavior.

This typically includes:

1. stable identifier renaming
2. timestamp differences
3. transport-specific envelope noise
4. equivalent tool aliases mapped to one canonical action class
5. equivalent context serialization differences when the semantic content is the
   same

`mas-lab` SHOULD NOT normalize away differences in context, routing,
governance, or control that affected the decision path.

## Failure classes

When equivalence fails, `mas-lab` SHOULD classify the first causal mismatch.

| Failure class | Meaning |
| --- | --- |
| Context divergence | The model did not see the same effective context |
| Memory divergence | Recalled or retained state differed |
| Routing divergence | Delegate or branch decisions differed |
| Tool divergence | Tool availability, ordering, or arguments differed |
| Validation divergence | Allow or deny or rewrite semantics differed |
| Control divergence | Steering, pause, checkpoint, or streaming phases differed |
| Evidence gap | The runs may be equivalent, but the trace is insufficient to prove it |

This classification is more useful than a single boolean because it tells the
runtime layer which requirement is still missing.

## Minimal artifact schema

Even before dedicated CLI support exists, a replay-equivalence run SHOULD retain
at least these normalized artifact families:

1. scenario manifest
2. capability manifest
3. topology manifest
4. event trace
5. context snapshots or context-assembly evidence
6. memory evidence
7. validation outcome log
8. comparison report
9. session-arrival-policy log when busy-session behavior is in scope

## Recommended implementation order

1. Add a normalized comparison report that distinguishes equivalence from
   evidence gaps.
2. Require capability and topology manifests for replay-sensitive experiments.
3. Add context and memory evidence adapters to benchmark artifacts.
4. Promote validation outcomes to first-class comparison inputs.
5. Add scenario profiles for steering and streaming once protocol support is
   explicit enough.
6. Add busy-session arrival-policy normalization for queue, steer, reject, and
  preempt cases.

## Related documents

- [contracts.md](contracts.md)
