# Testing Mealy Product Machine Integration

## Quick Start: Run Agent with Mealy Enabled

```bash
cd /Users/augjorda/repos/outshift-open/mas-lab

# Make sure .env is loaded (automatic via runtime.py)
# Test with Mealy product machine ENABLED
MAS_USE_MEALY_PRODUCT=true mas-runtime run agents/simple_qa_agent.yaml

# Test WITHOUT Mealy (default, uses classic hooks)
mas-runtime run agents/simple_qa_agent.yaml
```

## What You'll See

### With Mealy Enabled (`MAS_USE_MEALY_PRODUCT=true`)

```
[simple_qa_agent] Mealy product machine initialized (governance, observability, transformation)
[simple_qa_agent] pre_llm_call: governance→idle, observability→reasoning, transformation→DONE
[simple_qa_agent] LLM call: "What is 2+2?" → "4"
[simple_qa_agent] post_llm_call: governance→authorization, observability→reasoning, transformation→DONE
```

**3 machines × 2 phases = 6 Mealy transitions per query**

### Without Mealy (Default)

```
[simple_qa_agent] LLM call: "What is 2+2?" → "4"
```

(Uses classic hook system: pre_llm_call → LLM → post_llm_call)

## Architecture

**Feature Flag Pattern:**
- Environment: `MAS_USE_MEALY_PRODUCT=true`
- Config: `enable_mealy_product: true` in agent YAML
- Priority: Environment variable overrides config
- Default: Disabled (backward compatible)

**Mealy Product Machine:**
- Subsumes: HookPlane (L2)
- Composes: 3 sub-machines (L1)
  - `governance`: Authorization checks
  - `observability`: Event buffering + audit logs
  - `transformation`: RBAC prompt injection
- Determinism: All transitions are deterministic
- Fail-open: Falls back to hooks on any error

## Integration Points (runtime.py)

**Phase 1: pre_llm_call**
```python
# Before executing hooks
if self._mealy_product:
    ctx = context_from_hook(hook_context, hook_data)
    ctx.current_input = select_input_for_checkpoint("pre_llm_call")
    self._mealy_product.step(ctx.current_input, ctx)
```

**Phase 2: post_llm_call**
```python
# After LLM returns, before post hooks
if self._mealy_product:
    ctx = context_from_hook(hook_context, post_data)
    ctx.current_input = select_input_for_checkpoint("post_llm_call")
    self._mealy_product.step(ctx.current_input, ctx)
```

## Testing

### Unit Tests (Mealy Machines)
```bash
pytest runtime/tests/test_mealy_equivalence.py -v       # 16 tests
pytest runtime/tests/test_hook_mealy_equivalence.py -v  # 13 tests
pytest runtime/tests/test_feature_flag_phase3.py -v     # 8 tests
```

**Status: 37 passing ✅, 0 failing**

### Integration Tests (via YAML + CLI)

```bash
# Test 1: Default behavior (no Mealy)
mas-runtime run agents/simple_qa_agent.yaml --max-turns 1

# Test 2: With Mealy product
MAS_USE_MEALY_PRODUCT=true mas-runtime run agents/simple_qa_agent.yaml --max-turns 1

# Test 3: With metrics export (OpenTelemetry)
MAS_USE_MEALY_PRODUCT=true OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317 \
  mas-runtime run agents/simple_qa_agent.yaml --max-turns 1
```

## Next Steps

**Phase 3.2: Traffic Ramp (future)**
- Gradual rollout: 10% → 50% → 100%
- Only for Phase 4 (hook deletion)
- Requires: canary agent deployment + metrics baseline

**Phase 4: Hook Deletion (future)**
- Remove classic hook system entirely
- Mealy product becomes the L2 for all agents
- Requires: traffic ramp validation + regression tests

---

**Note**: This approach follows MAS architecture principles:
- ✅ YAML-based agent configuration (no custom Python scripts)
- ✅ Feature flags via environment variables
- ✅ Integration through CLI (`mas-runtime run`)
- ✅ Metrics/observability via OTEL
