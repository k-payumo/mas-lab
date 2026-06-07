# Implementation: Hook Replacement with Mealy Products

## Current State (Before Simplification)

The runtime uses a plugin-based hook system:
```python
# runtime.py
hook_data = self.plugins.execute_hooks("pre_llm_call", hook_data, **hook_context)
# ... LLM call ...
self.plugins.execute_hooks("post_context_assembly", _ctx_asm_data, **hook_context)
```

Plugins register hooks at various phases:
```python
# Hook registration (TypeC, TypeE in plugin_registry.py)
hook_plane.register("pre_llm_call", governance_handler, phase=10)   # SECURITY
hook_plane.register("post_context_assembly", obs_handler, phase=90) # OBSERVABILITY
```

### Problems with This Approach
1. **Implicit ordering**: Phase numbers (≤19, 20-79, ≥80) determine execution order
2. **Magic metadata dict**: Annotation threading via context.metadata
3. **Multiple hooks per contract**: Governance has 3+ hooks, observability has 4+ hooks
4. **Hardcoded DENY gate**: Only SECURITY phase can deny
5. **Hook callbacks**: Each contract must implement multiple hook methods

---

## Simplified Architecture (After)

### Step 1: Product Machine Definition (DONE ✅)
File: `mealy_product_integration.py`
- Composes all sub-Mealy machines (governance, observability, transformation)
- Each machine is pure Mealy (input, context) → (output, new_state)
- Product state: (gov_state, obs_state, transform_state)
- Product step: all machines step together synchronously

### Step 2: Plugin Integration (TODO)
The product replaces hook execution:

**Before (hooks):**
```python
# runtime.py
hook_data = self.plugins.execute_hooks("pre_llm_call", hook_data, **hook_context)
```

**After (Mealy):**
```python
# runtime.py
from runtime.core.mealy_product_integration import create_agent_product

# At startup:
product = create_agent_product(
    governance_machine=GovernancePlugin().machine,
    observability_machine=ObservabilityPlugin().machine,
)

# At runtime loop:
ctx = TransitionContext(metadata=hook_context)
outputs = product.step(Input.on_pre_llm_call, ctx)

# Extract outputs:
gov_output = outputs["governance"][1]  # (state, output)
obs_output = outputs["observability"][1]

# Handle DENY (if governance returned DENY)
if gov_output == Output.DENY:
    raise PolicyViolationError("...")

# Handle observability events (if emitted)
if obs_output == Output.EMIT_EVENT:
    # Event already buffered in observability_machine._buffer
    pass
```

### Step 3: Remove Hook Infrastructure (TODO)
Files to delete:
1. `hook_plane.py` (~350 lines)
2. Hook types in `plugin_registry.py` (~150 lines)
3. Phase scheduler logic (~100 lines)

Files to simplify:
1. `governance_machine.py` - remove hook fallbacks
2. `observability_machine.py` - remove hook fallbacks
3. `plugin_registry.py` - remove hook dispatch

---

## Migration Strategy

### Safe Migration Path (Recommended)

**Phase 1: Parallel Deployment (1 week)**
- Keep hook system active
- Deploy Mealy product alongside hooks
- Route 10% of traffic through product for validation
- Compare outputs: hook[step] == product[step]

**Phase 2: Feature Flag Cutover (1 week)**
- Add environment variable: `MAS_USE_MEALY_PRODUCT=true`
- Route 100% of new agents through product
- Keep old agents on hooks for backward compat

**Phase 3: Delete Hooks (1 week)**
- Once product runs 100% of traffic for 1 week:
- Delete hook_plane.py and related code
- Update documentation
- Remove feature flag

### Equivalence Verification

Use ProductMealyComposer to formally verify:
```python
# Create product of (hook_system, mealy_product)
validator = ProductMealyComposer()
validator.add_machine("hooks", hook_system.as_mealy())
validator.add_machine("mealy", product.product)
validator.build()

# Run on real traces
for event in execution_trace:
    result = validator.step(event)
    hook_output = result["hooks"][1]
    mealy_output = result["mealy"][1]
    assert hook_output == mealy_output, f"Divergence at {event}"
```

---

## Code Changes Required

### 1. Update Plugin Registry (plugin_registry.py)

**Current (hooks):**
```python
def execute_hooks(self, hook_name: str, data: Optional[Any] = None, **context) -> Any:
    # Phase-based ordering logic
    for handler in sorted(self.handlers[hook_name], key=lambda h: h.phase):
        data = handler.callback(data, context)
    return data
```

**New (product):**
```python
def step_product(self, input_symbol, context):
    # Delegate to Mealy product machine
    if self.product is None:
        raise RuntimeError("Product not initialized")
    return self.product.step(input_symbol, context)
```

### 2. Update AgentRuntime (runtime.py)

**Current (hooks):**
```python
def llm_call(self, messages, model):
    hook_data = self.plugins.execute_hooks("pre_llm_call", {...})
    response = llm_call_actual(hook_data["messages"], hook_data["model"])
    self.plugins.execute_hooks("post_llm_call", response)
    return response
```

**New (product):**
```python
def llm_call(self, messages, model):
    # Pre-LLM governance check
    ctx = TransitionContext(metadata={"agent_id": self.agent_id})
    outputs = self.plugins.step_product(Input.on_pre_llm_call, ctx)
    
    if outputs["governance"][1] == Output.DENY:
        raise PolicyViolationError("Governance denial")
    
    # Perform LLM call
    response = llm_call_actual(messages, model)
    
    # Post-LLM observability
    outputs = self.plugins.step_product(Input.on_post_llm_call, ctx)
    
    return response
```

### 3. Update Governance Plugin (governance_machine.py)

**Current (with hook fallback):**
```python
def on_pre_llm_call(self, data: Dict[str, Any], **ctx) -> Dict[str, Any]:
    """Hook fallback"""
    budget = ctx.get("budget", {})
    if not budget.get("available", True):
        raise RuntimeError("Budget exhausted")
    return data
```

**New (Mealy only):**
```python
# Delete on_pre_llm_call hook
# Governance is now purely a Mealy machine (governance_machine property)
```

### 4. Update Observability Plugin (observability_machine.py)

**Current (with hook fallback):**
```python
def on_post_context_assembly(self, data: Dict[str, Any], **ctx) -> Dict[str, Any]:
    """Hook fallback"""
    event = construct_event_from_data(data)
    self._buffer.append(event)
    return data
```

**New (Mealy only):**
```python
# Delete on_post_context_assembly hook
# Observability is now purely a Mealy machine (observability_machine property)
```

---

## Testing Strategy

### Unit Tests (Keep Existing)
- `test_mealy_equivalence.py` - governance/observability determinism

### New Integration Tests
- `test_product_integration.py` - product stepping on simple traces
- `test_hook_mealy_equivalence.py` - hook vs product output matching

### Validation Tests
```python
def test_product_on_real_traces(self):
    """Run ProductMealyComposer on 10+ real execution traces."""
    for trace in real_traces:
        product.reset()
        for event in trace:
            outputs = product.step(event)
            # Assert state consistency
            assert product.current_states["governance"] in {UNCHECKED, AUTHORIZED, DENIED}
            assert product.current_states["observability"] in {IDLE, RECORDING, ERROR}
```

### Regression Tests
```python
def test_hook_vs_mealy_output_match(self):
    """Hook and Mealy must produce identical outputs."""
    for event in test_trace:
        hook_output = hook_system.execute(event)
        mealy_output = product.step(event)
        assert hook_output == mealy_output
```

---

## Benefits Summary

| Aspect | Hooks | Mealy | Improvement |
|--------|-------|-------|------------|
| Lines of code | 876 | 400 | -54% |
| Phase magic | ≤19, 20-79, ≥80 | Explicit order | Much clearer |
| Contract per hook | 3-4 hooks | 1 machine | Consolidated |
| Determinism proof | Manual | Formal | Verified |
| Metadata threading | Mutable dict | TransitionContext | Type-safe |
| Side-effects | Possible | Pure guards | Verifiable |
| DENY gate location | SECURITY only | Explicit state | Flexible |
| Offline verification | No | ProductMealyComposer | Yes |

---

## Timeline

| Phase | Task | Estimate | Depends |
|-------|------|----------|---------|
| Now | Create mealy_product_integration.py | ✅ DONE | - |
| Week 1 | Update plugin registry & runtime.py | 1-2 days | Product creation |
| Week 1 | Create validation tests | 1 day | Product integration |
| Week 2 | Parallel deployment (10% traffic) | 3 days | Tests passing |
| Week 2 | Feature flag cutover (100% traffic) | 1 day | No divergence |
| Week 3 | Delete hook infrastructure | 1 day | 1 week production |
| Week 3 | Update documentation | 1 day | Deletion done |

**Total: ~3 weeks to full simplification**

---

## Related Files

- `mealy_product_integration.py` - ✅ Created
- `governance_machine.py` - In use (remove hook fallbacks later)
- `observability_machine.py` - In use (remove hook fallbacks later)
- `plugin_registry.py` - Will add step_product() method
- `runtime.py` - Will call step_product() instead of execute_hooks()
- `hook_plane.py` - Will delete in Phase 3

---

## Open Questions

1. **Plugin initialization**: How do we pass machines to product during plugin creation?
   - Answer: `plugin.attach_agent()` already calls `loop.register_machine()`. Product can piggyback on this.

2. **Backward compatibility**: What about plugins that still use hooks?
   - Answer: Keep hook execution for non-governance/observability plugins. Only replace governance & observability paths.

3. **Error handling**: What if a Mealy machine step() fails?
   - Answer: Observability has try/catch in step (never raises). Governance can transition to ERROR state.

4. **Performance**: Is ProductMealyComposer slower than hooks?
   - Answer: Composition happens once at startup (build()). Runtime step() is O(1) per machine.

---

## Implementation Notes

### Why ProductMealyComposer?
- Hooks use phase ordering (implicit)
- Mealy machines need explicit synchronization
- ProductMealyComposer builds product state space
- Allows offline property checking (no BLOCKED+ACTING, etc.)
- Safe for small number of machines (3-5)

### Why Not ParallelMealyComposer?
- Parallel allows independent stepping (overkill here)
- Product guarantees all machines see same input
- Enables formal verification
- Better for our use case (tight coupling via governance → observability → transformation)

### Metadata Threading
**Before (hooks):**
```python
ctx.metadata["security_annotations"] = {...}  # Mutable dict
```

**After (Mealy):**
```python
# Each machine updates context.metadata
# Next machine reads from context.metadata
# All machines see same TransitionContext (no aliasing issues)
```

This is functionally equivalent but more explicit and safer.
