# Mealy Machine Design Space — Complete Contract Dimensions

> **Architecture**: Every contract can be implemented as a sub-Mealy machine.
> The product composer (`MealyProductIntegration`) orchestrates them synchronously.

---

## The 10 Dimensions (from MAS Stack)

Based on [mas-framework/papers/mas-stack/notes.md], the complete design space
consists of **10 orthogonal contract dimensions**:

```
┌─────────────────────────────────────────────────────────────────────┐
│  INFRASTRUCTURE (L0-L1)    — HOW IT RUNS                            │
│    1. TransportMachine       network/bus message delivery            │
│    2. SessionMachine         execution lifecycle, checkpointing      │
│    3. ObservabilityMachine   event recording (observation functor)   │ ✓ DONE
├─────────────────────────────────────────────────────────────────────┤
│  CAPABILITY (L2-L4)         — WHAT EXISTS (resources)               │
│    4. ToolMachine            external function calls, skill dispatch │
│    5. ModelMachine           LLM inference, completion, embeddings   │
│    6. MemoryMachine          persistent read/write/query state       │
│    7. ContextMachine         prompt assembly + provenance            │
├─────────────────────────────────────────────────────────────────────┤
│  ORCHESTRATION (L5)         — HOW IT BEHAVES                        │
│    8. DPMachine              intra-agent reasoning (per-turn)        │
│    9. CoordinationMachine    inter-agent dispatch+convergence        │
├─────────────────────────────────────────────────────────────────────┤
│  GOVERNANCE (L6)            — WHAT'S ALLOWED                        │
│   10. GovernanceMachine      policy enforcement (TBAC, budget, etc.) │ (proprietary)
└─────────────────────────────────────────────────────────────────────┘
```

**Status**:

- ✓ ObservabilityMachine — fully implemented in `observability_machine.py`
- ⚠️ TransformationMachine — exists but NOT in taxonomy (should map to ContextMachine?)
- ⚠️ DPPhaseMachine — exists but NOT integrated in product (see `dp_phase_machine.py`)
- ❌ 7 other dimensions — not yet implemented as Mealy machines

---

## Current Problem: Rigid Factory API

**Bad (current)**:

```python
def create_agent_product(
    governance_machine: Optional[MealyMachine],
    observability_machine: MealyMachine,
    transformation_machine: Optional[MealyMachine] = None,
) -> MealyProductIntegration:
    # Hardcoded 3 machines only!
```

This forces a fixed composition and hides the **full design space**.

**Good (proposed)**:

```python
def create_agent_product(
    machines: Dict[str, MealyMachine],
    *,
    required: Optional[Set[str]] = None,
) -> MealyProductIntegration:
    """Create agent product from arbitrary sub-machines.
    
    Args:
        machines: Dict mapping dimension → MealyMachine instance
                  Example:
                    {
                      "observability": ObservabilityMachine(),
                      "context": ContextMachine(),
                      "tool": ToolMachine(),
                      "dp": DPMachine(pattern="ReAct"),
                    }
        required: Set of required dimension IDs (raises if missing)
    
    Returns:
        Built MealyProductIntegration with all registered machines
    """
```

---

## Design Space Exploration

With 10 dimensions, each having N possible implementations, the total space is:

$$
|\text{Space}| = \prod_{i=1}^{10} |D_i|
$$

Example configurations:

### Minimal (single-agent, no governance)

```python
{
    "observability": ObservabilityMachine(),
}
```

### Standard (agent with capabilities)

```python
{
    "observability": ObservabilityMachine(),
    "context": ContextMachine(strategy="rag"),
    "tool": ToolMachine(),
    "model": ModelMachine(provider="openai"),
    "dp": DPMachine(pattern="ReAct"),
}
```

### Full (multi-agent with governance)

```python
{
    "transport": TransportMachine(protocol="grpc"),
    "session": SessionMachine(checkpointing=True),
    "observability": ObservabilityMachine(),
    "tool": ToolMachine(),
    "model": ModelMachine(provider="openai"),
    "memory": MemoryMachine(backend="chromadb"),
    "context": ContextMachine(strategy="hybrid"),
    "dp": DPMachine(pattern="ReAct"),
    "coordination": CoordinationMachine(topology="supervised"),
    "governance": GovernanceMachine(rules=["tbac", "budget"]),
}
```

---

## Implementation Plan

### Phase 1: Refactor Factory (no new machines)

- [x] Create this DESIGN_SPACE.md
- [ ] Refactor `create_agent_product()` to accept `Dict[str, MealyMachine]`
- [ ] Update `runtime.py` to use new API
- [ ] Add backward-compat wrapper for old 3-param API

### Phase 2: Create Stub Machines (minimal implementation)

- [ ] `transport_machine.py` — stub with IDLE state only
- [ ] `session_machine.py` — stub
- [ ] `tool_machine.py` — stub
- [ ] `model_machine.py` — stub
- [ ] `memory_machine.py` — stub
- [ ] `context_machine.py` — stub (or rename transformation_machine?)
- [ ] `dp_machine.py` — integrate existing `dp_phase_machine.py`
- [ ] `coordination_machine.py` — stub

### Phase 3: Full Implementation (contract-complete)

- [ ] Implement full state machines for each dimension
- [ ] Add guards and outputs per contract semantics
- [ ] Write tests for each machine in isolation
- [ ] Write integration tests for product compositions

### Phase 4: Verification & Analysis

- [ ] Model checking: verify each machine's liveness
- [ ] Bisimulation: prove equivalence with hook-based implementations
- [ ] Performance: benchmark product step() cost vs hooks

---

## Verification Properties (per machine)

Each sub-machine must satisfy:

1. **Determinism**: `∀ (state, input), unique (next_state, output)`
2. **Liveness**: FINALIZE state is reachable from all live states
3. **Fail-open** (observability only): never raises exceptions to caller
4. **Pure guards**: no side-effects, no global state access
5. **Idempotence**: same input trace → same output trace (for replay)

These properties enable:

- Offline verification (model checking)
- Trace replay for debugging
- Formal equivalence proofs with hook-based system
- Safe composition (product guarantees = intersection of individual guarantees)

---

## References

- **Taxonomy**: `mas-framework/papers/mas-stack/notes.md` (10 contracts)
- **Mealy theory**: `docs/IMPLEMENTATION_HOOK_TO_MEALY.md`
- **Product composer**: `runtime/src/mas/runtime/core/mealy_composition.py`
- **Current machines**:
  - `observability_machine.py` (✓ complete)
  - `transformation_machine.py` (⚠️ not in taxonomy)
  - `dp_phase_machine.py` (⚠️ not integrated)
