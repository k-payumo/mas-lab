# Governance & Observability Migration: Next Steps

## Current State (Post-Commit 8a1c9f2)

✅ **Complete:**
- [x] Formal equivalence proof document (MEALY_EQUIVALENCE_PROOF.md)
- [x] GovernancePlugin(TypeBPlugin) implementation
- [x] ObservabilityPlugin(TypeBPlugin) implementation
- [x] Comprehensive test suite (16 tests, all passing)
- [x] Hook-based implementations compile and pass tests
- [x] Double LLM_CALL_START bug fixed (events.py observability hook)
- [x] Duplicate on_pre_tool_call method fixed

## Integration Roadmap

### Phase 1: Validation (This Week)
**Goal:** Verify Mealy implementations produce identical outputs to hook implementations

#### Task 1.1: ProductMealyComposer Validation
```python
# runtime/tests/test_product_composition_validation.py
def test_hook_vs_mealy_output_equivalence(execution_trace):
    """
    Use ProductMealyComposer to compare hook-based and Mealy-based outputs.
    
    Process:
    1. Create hook-based governance system (existing, TypeC)
    2. Create Mealy-based governance system (new, GovernancePlugin)
    3. Compose with ProductMealyComposer for offline verification
    4. Execute trace through both
    5. Assert output[hook] == output[mealy] at each step
    """
    product = ProductMealyComposer()
    product.add_machine("hook_gov", hook_system.to_mealy())
    product.add_machine("mealy_gov", governance_plugin.machine)
    product.build()
    
    # Execute and compare
    for event in trace:
        outputs = product.step(event)
        assert outputs["hook_gov"] == outputs["mealy_gov"]
```

**Files to Create:**
- `runtime/tests/test_product_composition_validation.py` (ProductMealyComposer comparison)
- `runtime/src/mas/runtime/hook_system_to_mealy.py` (adapter for hook system)

**Success Criteria:**
- All real execution traces validate without divergence
- ProductMealyComposer runs within 10s per trace on CI

#### Task 1.2: Real Trace Testing
```bash
# Extract real traces from existing runs
cd labs/lifecycle-control.lab
python -m pytest -k "smoke" --capture-events=lifecycle-control-whatif-smoke/events.jsonl

# Validate equivalence on captured traces
cd runtime
python -m pytest test_product_composition_validation.py::test_real_traces
```

**Success Criteria:**
- Zero divergence on 10+ real traces
- Coverage of: budget exhaustion, access denial, tool filtering

### Phase 2: Staged Deployment (Week 2)

#### Task 2.1: Feature Flag Introduction
```python
# runtime/src/mas/runtime/runtime.py
class AgentRuntime:
    def __init__(self, use_mealy_governance=False, use_mealy_observability=False):
        self.use_mealy_governance = use_mealy_governance
        self.use_mealy_observability = use_mealy_observability
        
        if use_mealy_governance:
            self.governance = GovernancePlugin()
        if use_mealy_observability:
            self.observability = ObservabilityPlugin()
```

**Configuration:**
- Environment variables: `MAS_USE_MEALY_GOVERNANCE`, `MAS_USE_MEALY_OBSERVABILITY`
- Default: `False` (use existing hooks)
- CI tests: `True` (use new Mealy)

**Files to Modify:**
- `runtime/src/mas/runtime/runtime.py`
- `runtime/src/mas/runtime/agent.py` (plugin initialization)

#### Task 2.2: Monitoring & Instrumentation
```python
# runtime/src/mas/runtime/contracts/governance_machine.py
class GovernancePlugin(...):
    def __init__(self):
        ...
        self._metrics = {
            "decisions_allow": 0,
            "decisions_deny": 0,
            "state_transitions": defaultdict(int),
            "errors": 0,
        }
    
    def on_pre_llm_call(self, ...):
        try:
            result = self.machine.step(Input.pre_llm_call, context)
            self._metrics["decisions_allow"] += 1
            return result
        except PolicyViolationError:
            self._metrics["decisions_deny"] += 1
            raise
```

**Metrics to Track:**
- Hook vs Mealy decision divergence
- State transition frequency
- Performance (latency of step())

### Phase 3: Full Replacement (Week 3)

#### Task 3.1: Remove Hook-Based Implementations
Once ProductMealyComposer validation passes on all traces:

```python
# runtime/src/mas/runtime/hook_plane.py
# Remove TypeC (SECURITY phase) handlers → replace with GovernancePlugin
# Remove TypeE (OBSERVABILITY phase) handlers → replace with ObservabilityPlugin
```

**Files to Modify:**
- `runtime/src/mas/runtime/hook_plane.py`
- `runtime/src/mas/runtime/runtime.py` (remove hook registration)
- Update documentation

#### Task 3.2: Cleanup
- Remove feature flags (always use Mealy)
- Remove hook fallbacks from GovernancePlugin / ObservabilityPlugin
- Update CHANGELOG, migration guide

### Phase 4: Performance Optimization (Week 4)

#### Task 4.1: Benchmark ParallelMealyComposer
```bash
cd runtime
python -m pytest benchmarks/test_composition_performance.py \
  --benchmark-only \
  --benchmark-sort=mean
```

**Expected Results:**
- No regression: Mealy composition should be < 5% slower than hooks
- Baseline: ~1-2ms per step() call

#### Task 4.2: Optimize if Needed
If regression detected:
- Profile with `cProfile` to identify bottleneck
- Consider caching TransitionContext construction
- Consider pre-allocating state dictionaries

## Risk Mitigation

### Risk 1: Behavioral Divergence
**Likelihood:** Low (formal proof, test suite)
**Mitigation:** ProductMealyComposer validation on all real traces
**Rollback:** Feature flag to switch back to hooks

### Risk 2: Performance Regression
**Likelihood:** Low (Mealy is simple state machine)
**Mitigation:** Benchmark test suite (Task 4.1)
**Rollback:** Optimize hotpath or revert to hooks

### Risk 3: Edge Cases in Access Control
**Likelihood:** Medium (policy rules can be complex)
**Mitigation:** Exhaustive test coverage of policy rules
**Rollback:** Disable mealy_governance flag in production

## Success Criteria (Overall)

- ✅ Formal equivalence proved (MEALY_EQUIVALENCE_PROOF.md)
- ✅ 16 unit tests passing
- **TODO:** ProductMealyComposer validates 10+ real traces
- **TODO:** Feature flag integrated and tested
- **TODO:** Zero performance regression on benchmarks
- **TODO:** All edge cases covered in new test suite
- **TODO:** Documentation updated with migration guide

## Timeline

| Phase | Tasks | Estimated | Status |
|-------|-------|-----------|--------|
| 1 (Validation) | 1.1, 1.2 | 3 days | 🟡 Not started |
| 2 (Deployment) | 2.1, 2.2 | 3 days | 🟡 Not started |
| 3 (Replacement) | 3.1, 3.2 | 2 days | 🟡 Not started |
| 4 (Optimization) | 4.1, 4.2 | 2 days | 🟡 Not started |
| **Total** | | **10 days** | 🟡 In progress |

## Running the Current Tests

```bash
# Unit tests (all passing)
cd /Users/augjorda/repos/outshift-open/mas-lab
python3 -m pytest runtime/tests/test_mealy_equivalence.py -v

# Expected output:
# ============================= 16 passed in 0.60s ==============================
```

## Next Immediate Actions

1. **Create ProductMealyComposer validation suite** (Task 1.1)
   - Implement hook_system_to_mealy() adapter
   - Run on existing test traces
   - Verify zero divergence

2. **Add monitoring metrics** (Task 2.2)
   - Track decision counts, state transitions, errors
   - Log divergence warnings if Mealy disagrees with hooks

3. **Set up feature flags** (Task 2.1)
   - Environment variable configuration
   - Test both modes in CI

## Related Documentation

- `docs/MEALY_EQUIVALENCE_PROOF.md` - Formal proof of equivalence
- `docs/formal_governance_and_ops.md` - Phase scheduler, hook ordering
- `runtime/src/mas/runtime/core/mealy_machine.py` - Mealy machine implementation
- `runtime/src/mas/runtime/core/mealy_composition.py` - Composition strategies

## Questions for Review

1. Should we keep hook implementations as fallback, or remove entirely?
   - Current plan: Keep until ProductMealyComposer fully validates
   
2. What's the acceptable performance overhead?
   - Current estimate: < 5% latency increase
   
3. Should we validate on outshift-open or cisco-eti/mas-lab first?
   - Current plan: Start with outshift-open (simpler), then backport to cisco-eti
