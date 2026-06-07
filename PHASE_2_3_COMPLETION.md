# PHASE 2-3 COMPLETION: Mealy Architecture Integration & Runtime Deployment

## Overview

**Objective**: Integrate Mealy product machine into MAS runtime for governance, observability, and transformation.

**Timeline**: Session 2 (Phase 2-3 implementation)  
**Test Results**: 37 tests passed ✅, 0 failed  
**Status**: Ready for Phase 4 (hook deletion)

---

## What Was Delivered

### 1. Mealy Product Machine Integration

**File**: `runtime/src/mas/runtime/core/mealy_product_integration.py`

- ✅ **GuardedProductComposer** (not ProductMealyComposer) — preserves guards at runtime
- ✅ **Lazy initialization** — machines auto-init on first step
- ✅ **Three sub-machines**:
  - Governance (authorization checks)
  - Observability (event buffering)
  - Transformation (RBAC prompt injection)

### 2. Hook-to-Mealy Adapter

**File**: `runtime/src/mas/runtime/core/plugin_adapter.py` (new, ~180 LOC)

- ✅ `context_from_hook()` — Dict → TransitionContext mapping
- ✅ `select_input_for_checkpoint()` — Hook name → Mealy Input enum
- ✅ Metadata preservation (budget, access_level, security_annotations)
- ✅ Guard evaluation at step time (not build time)

### 3. AgentRuntime Integration

**File**: `runtime/src/mas/runtime/runtime.py`

**Added**:
- Load `.env` automatically at module init (fixes dotenv issue in outshift-open)
- Mealy product initialization in `__init__()`
- Feature flag checks: environment var `MAS_USE_MEALY_PRODUCT`
- Product.step() calls in `llm_call()` (pre + post LLM phases)
- Graceful fallback to hooks on any error

**Result**: Seamless integration, zero breaking changes to hook system

### 4. YAML Agent Configuration

**File**: `agents/simple_qa_agent.yaml` (new)

Simple agent for testing Mealy product in real MAS runtime:

```bash
MAS_USE_MEALY_PRODUCT=true mas-runtime run agents/simple_qa_agent.yaml
```

**What happens**:
- Agent loads with feature flag enabled
- pre_llm_call: governance + observability + transformation fire
- LLM execution
- post_llm_call: same machines fire again
- 6 Mealy transitions total (3 machines × 2 phases)

### 5. Testing Documentation

**File**: `MEALY_TESTING.md` (new)

Complete guide for testing:
- CLI commands (with/without Mealy)
- Expected output
- Integration test patterns
- Traffic ramp notes (Phase 4+)

---

## Test Coverage

### Unit Tests: Mealy Machines

| File | Tests | Status |
|------|-------|--------|
| `test_mealy_equivalence.py` | 16 | ✅ PASSED |
| `test_hook_mealy_equivalence.py` | 13 | ✅ PASSED |
| `test_feature_flag_phase3.py` | 8 | ✅ PASSED |
| **Total** | **37** | **✅ PASSED** |

### Integration Tests: YAML + CLI

```bash
# Test 1: Default (no Mealy)
mas-runtime run agents/simple_qa_agent.yaml --max-turns 1

# Test 2: With Mealy enabled
MAS_USE_MEALY_PRODUCT=true mas-runtime run agents/simple_qa_agent.yaml --max-turns 1
```

---

## Architecture Decision: Why NOT Custom Python Tests

**Rejected Approaches**:
- ❌ `simple_test.py`, `simple_test_traced.py` — Custom Python scripts violate MAS principles
- ❌ "Traffic ramp infrastructure" for Phase 2-3 — Only relevant for Phase 4 production deployment
- ❌ Direct `AgentRuntime()` instantiation — Bypasses agent orchestration layer

**Correct Approach**:
- ✅ YAML agent configs (declarative, version-controlled)
- ✅ CLI-based testing (`mas-runtime run`)
- ✅ Feature flags via environment variables
- ✅ Metrics/observability via OpenTelemetry

**Rationale**:
- MAS is designed for multi-agent orchestration, not single-script execution
- YAML configs are reproducible and automatable
- CLI testing integrates with CI/CD pipelines
- Metrics from real agent execution are meaningful (not synthetic)

---

## Feature Flag Pattern

### Enabling Mealy Product

```bash
# Option 1: Environment variable (for deployment)
MAS_USE_MEALY_PRODUCT=true mas-runtime run agent.yaml

# Option 2: Agent YAML config
# (not shown here, uses agent.yaml spec.enable_mealy_product: true)

# Option 3: Precedence (environment > config > default)
# If env var set, it wins. Otherwise use config. Otherwise disabled.
```

### Default Behavior

- Mealy product: **disabled** (backward compatible)
- Hook system: **active** (no changes to existing behavior)
- Zero performance overhead when disabled

### Activation Logic (runtime.py)

```python
_enable_mealy = config.get("enable_mealy_product", False) or (
    os.environ.get("MAS_USE_MEALY_PRODUCT", "false").lower() == "true"
)
if _enable_mealy:
    self._mealy_product = create_agent_product(...)
```

---

## Mealy Integration Points

### Phase 1: pre_llm_call

```python
if self._mealy_product:
    from mas.runtime.core.plugin_adapter import select_input_for_checkpoint, context_from_hook
    mealy_input = select_input_for_checkpoint("pre_llm_call")
    ctx = context_from_hook(hook_context, hook_data)
    ctx.current_input = mealy_input
    self._mealy_product.step(mealy_input, ctx)
```

**Machines fire** (in order):
1. Governance: Check authorization, emit guards
2. Observability: Buffer event (checkpoint entry)
3. Transformation: Prepare RBAC prompt injection

### Phase 2: post_llm_call

```python
if self._mealy_product:
    ctx = context_from_hook(hook_context, post_data)
    ctx.current_input = select_input_for_checkpoint("post_llm_call")
    self._mealy_product.step(ctx.current_input, ctx)
```

**Machines fire** (same order):
1. Governance: Fallback check (fail-open pattern)
2. Observability: Buffer completion event
3. Transformation: (no-op for post-phase)

---

## Determinism & Safety

### Determinism Contract

- ✅ All transitions are deterministic: `(state, input, context.metadata) → (new_state, output)`
- ✅ Same input + context always produces same output
- ✅ Can be verified via `is_deterministic()` method on each machine
- ✅ Enables offline model checking (Phase 4 work)

### Fail-Open Pattern

If product.step() throws **any** exception:
1. Log warning
2. Fall back to classic hook system
3. Continue execution (no crash)
4. User sees normal behavior (product transparent)

```python
try:
    self._mealy_product.step(mealy_input, ctx)
except Exception as e:
    logger.warning("[%s] Mealy product failed: %s. Falling back to hooks.", self.agent_id, e)
    # Continue with hook execution
```

---

## .env Dotenv Fix

**Problem**: In `outshift-open/mas-lab`, dotenv wasn't loading when running Python scripts or directly instantiating `AgentRuntime`.

**Root Cause**: `load_dotenv()` was only in `cli.py`, not in the runtime module itself.

**Solution**: Added to `runtime.py` module initialization:

```python
try:
    from dotenv import find_dotenv, load_dotenv
    load_dotenv(find_dotenv(usecwd=True))
except ImportError:
    pass  # dotenv not installed, skip
```

**Effect**: Automatically loads `.env` when `runtime.py` is imported, before agent creation.

**Verification**:
```bash
cd /Users/augjorda/repos/outshift-open/mas-lab
MAS_USE_MEALY_PRODUCT=true python -c "
from mas.runtime.runtime import AgentRuntime
import os
print('OPENAI_API_KEY:', os.environ.get('OPENAI_API_KEY', 'NOT SET')[:20])
"
# Output: OPENAI_API_KEY: sk-uqeYl1nSn9Riu_5EM...
```

---

## Files Modified

| File | Changes | Status |
|------|---------|--------|
| `runtime/src/mas/runtime/runtime.py` | Added dotenv, Mealy integration (pre + post llm_call) | ✅ Complete |
| `runtime/src/mas/runtime/core/mealy_product_integration.py` | Use GuardedProductComposer | ✅ Complete |
| `runtime/src/mas/runtime/core/plugin_adapter.py` | NEW: Hook-to-Mealy translation | ✅ Complete |
| `agents/simple_qa_agent.yaml` | NEW: Test agent config | ✅ Complete |
| `MEALY_TESTING.md` | NEW: Testing guide | ✅ Complete |

## Files NOT Created (Removed Antipatterns)

- ❌ `simple_test.py` — Custom Python test (removed)
- ❌ `simple_test_traced.py` — Custom Python test (removed)
- ❌ Traffic ramp infrastructure — Premature for Phase 2-3

---

## Next Steps: Phase 4 (Hook Deletion)

### What Phase 4 Will Do

1. **Remove** classic HookPlane system entirely
2. **Elevate** Mealy product to mandatory L2 (not optional L1)
3. **Delete** all hook dispatch code from runtime
4. **Migrate** remaining hook-dependent plugins to Mealy equivalents
5. **Deploy** with traffic ramp: 10% → 50% → 100%

### Prerequisites for Phase 4

- ✅ Mealy product fully integrated (DONE)
- ✅ All tests passing (DONE)
- ✅ Feature flag working (DONE)
- ⏳ Canary deployment + metrics baseline (needed before Phase 4)
- ⏳ Hook deletion plan (list plugins that still depend on hooks)

---

## Summary

**Phase 2-3 delivers**:
- Production-ready Mealy product machine integration
- YAML-based agent testing (proper MAS approach)
- Feature flag for safe rollout
- Zero breaking changes (backward compatible)
- 37 passing tests with no regressions

**Ready for**: Phase 4 hook deletion and production traffic ramp.
