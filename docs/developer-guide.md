# MAS Lab Workspace Developer Guide

This guide documents development conventions across all MAS libraries in this repository.

## Development model

- Treat each package as independently releasable.
- Keep cross-package contracts explicit and versioned.
- Prefer declarative configuration over imperative wiring.

## Developer Quickstart

Use this repo when you are developing the OSS base layer itself.

```bash
uv sync --all-packages
uv run pytest runtime/tests/ -v
uv run pytest lab/tests/ -v
```

If you are only consuming the framework, prefer versioned package installs and
the user guide instead of editable multi-package development.

## Package Naming Rules

- Apps are top-level packages outside the `mas` namespace.
- Shared libraries stay under `mas.*`.
- Shared library assets stay under `mas.library.*`.

Examples:

- app package: `trip_planner`
- app package: `user_emulation_mas_statemachine`
- library package: `mas.library.standard`

Rationale:

- apps should look like user-owned applications
- libraries should remain clearly reusable framework surface
- `pkg://` refs stay short and stable for labs and shared docs

## New OSS Sample Pattern

When adding a new OSS sample:

1. Author the sample in `ctl/examples/<slug>/` for source-checkout usability.
2. Package it in `ctl/src/<python_package>/` as a top-level package.
3. Expose a canonical packaged URI such as `pkg://<python_package>/mas.yaml`.
4. Show both the packaged URI and the source checkout path in the sample README.
5. Do not place sample apps under `mas.*` or `mas.library.*`.

## Cross-library changes

When changing shared contracts:

1. Update runtime contracts/schemas.
2. Update ctl resolution and validation when affected.
3. Update lab artifact and pipeline assumptions.
4. Update extension libraries that implement the changed interfaces.
5. Add integration tests spanning impacted packages.

## Documentation policy

- User-facing behavior: document in user guides.
- Extension and internals: document in developer guides.
- Keep matrix [docs/libraries.md](libraries.md) up to date when adding/removing libraries.

## Runtime Implementation: Mealy Product Machine

The runtime now integrates a composable Mealy state machine (L1 core) at the L5 agent runtime layer via the `MealyProductIntegration` class. This replaces the pure hook-based system with a deterministic, formal state machine implementation.

### Feature Flag

Control Mealy activation via environment variable (highest precedence):

```bash
# Enable Mealy product machine
MAS_USE_MEALY_PRODUCT=true mas-runtime run-agent agent.yaml -q "..."

# Use classic hook system (default)
mas-runtime run-agent agent.yaml -q "..."
```

Precedence:
1. Environment: `MAS_USE_MEALY_PRODUCT=true/false`
2. Agent YAML config: `spec.enable_mealy_product: true/false`
3. Default: disabled (backward compatible)

### Observability

When enabled, the runtime logs Mealy transitions at INFO level (use `-v` flag):

```bash
MAS_USE_MEALY_PRODUCT=true mas-runtime run-agent agent.yaml -q "Test?" -v
```

Output shows state transitions for three sub-machines:

```
[agent] ⏱ pre_llm_call (3 machines):
[agent]   governance: → AgentState.IDLE
[agent]   observability: → AgentState.REASONING
[agent]   transformation: → TransformationState.DONE

[agent] ⏱ post_llm_call (3 machines):
[agent]   governance: → AgentState.AUTHORIZATION
[agent]   observability: → AgentState.REASONING
[agent]   transformation: → TransformationState.DONE
```

### Sub-machines

Three composable Mealy machines handle distinct concerns:

1. **Governance** (`contracts.governance_machine`): Authorization checks, guard evaluation
2. **Observability** (`contracts.observability_machine`): Event buffering, checkpoint logging
3. **Transformation** (`contracts.transformation_machine`): RBAC prompt injection, context modification

All three execute at two integration points:
- `pre_llm_call`: Before LLM invocation
- `post_llm_call`: After LLM response

### Integration Points

The Mealy product machine integrates into `AgentRuntime.llm_call()`:

1. **Pre-LLM**: Runs before hooks, enables governance guards
2. **Post-LLM**: Runs after LLM, enables observability checkpoints

Both paths execute regardless of the `_hooks_applied` flag, ensuring deterministic state transitions even when hooks are bypassed.

### Testing

Test Mealy integration with:

```bash
# Run unit tests (Mealy machines, composition, feature flag)
pytest runtime/tests/test_mealy_*.py -v

# Expected: 37+ tests passing
```

Run an agent with real observability:

```bash
cd outshift-open/mas-lab
MAS_USE_MEALY_PRODUCT=true mas-runtime run-agent agents/simple_qa_agent.yaml \
  -q "What is the capital of France?" -v
```

Expected output includes 6 Mealy transitions (3 pre + 3 post) plus the LLM response.

### Implementation Files

- `runtime/src/mas/runtime/core/mealy_product_integration.py`: Product composer orchestration
- `runtime/src/mas/runtime/core/plugin_adapter.py`: Hook-to-Mealy translation layer
- `runtime/src/mas/runtime/contracts/governance_machine.py`: Governance sub-machine
- `runtime/src/mas/runtime/contracts/observability_machine.py`: Observability sub-machine
- `runtime/src/mas/runtime/contracts/transformation_machine.py`: Transformation sub-machine
- `runtime/src/mas/runtime/runtime.py`: AgentRuntime Mealy integration (pre/post hooks)

### Backward Compatibility

- Disabled by default (feature flag required)
- Zero impact on existing behavior when disabled
- All 37+ tests pass, 0 regressions
- Hook system unchanged, running in parallel during Phase 2-3



- API compatibility reviewed
- Schemas and CLI docs updated
- Tests pass in impacted packages
- Documentation links validated
