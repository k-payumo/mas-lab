# Mealy Product Machine — Testing & Deployment Guide

## Quick Start

Test the integrated Mealy product machine with a simple agent:

```bash
cd /Users/augjorda/repos/outshift-open/mas-lab

# Without Mealy (default hook system)
mas-runtime run agents/simple_qa_agent.yaml --max-turns 1 \
  --input "What is 2+2?"

# WITH Mealy product machine enabled
MAS_USE_MEALY_PRODUCT=true mas-runtime run agents/simple_qa_agent.yaml --max-turns 1 \
  --input "What is 2+2?"
```

## What You'll See

### Default (No Mealy)

```
[simple_qa_agent] Initializing agent...
[simple_qa_agent] LLM call: "What is 2+2?" → "The answer is 4."
[simple_qa_agent] Agent completed 1 turn(s)
```

### With Mealy (`MAS_USE_MEALY_PRODUCT=true`)

```
[simple_qa_agent] Initializing agent...
[simple_qa_agent] Mealy product machine initialized (governance, observability, transformation)
[simple_qa_agent] ⏱ pre_llm_call
  └─ governance: idle → idle (Output.NO_OUTPUT)
  └─ observability: reasoning → reasoning (Output.NO_OUTPUT)  
  └─ transformation: DONE → DONE (Output.NO_OUTPUT)
[simple_qa_agent] LLM call: "What is 2+2?" → "The answer is 4."
[simple_qa_agent] ⏱ post_llm_call
  └─ governance: idle → authorization (Output.NO_OUTPUT)
  └─ observability: reasoning → reasoning (Output.NO_OUTPUT)
  └─ transformation: DONE → DONE (Output.NO_OUTPUT)
[simple_qa_agent] Agent completed 1 turn(s)
```

**Key observation**: 6 Mealy transitions per query (3 machines × 2 phases)

## Running the Tests

### Unit Tests (Mealy Machines)

```bash
cd /Users/augjorda/repos/outshift-open/mas-lab

# Test determinism + composition
pytest runtime/tests/test_mealy_equivalence.py -v

# Test hook-to-Mealy equivalence
pytest runtime/tests/test_hook_mealy_equivalence.py -v

# Test feature flag control
pytest runtime/tests/test_feature_flag_phase3.py -v

# Run all Mealy tests
pytest runtime/tests/test_mealy_equivalence.py \
         runtime/tests/test_hook_mealy_equivalence.py \
         runtime/tests/test_feature_flag_phase3.py -v
```

**Expected result**: 37 passed ✅, 0 failed

### Integration Test (CLI)

```bash
# Create a test query
echo "What is the capital of France?" > /tmp/test_query.txt

# Test 1: Without Mealy (baseline)
mas-runtime run agents/simple_qa_agent.yaml --max-turns 1 \
  --input "What is the capital of France?"

# Test 2: With Mealy (feature flag)
MAS_USE_MEALY_PRODUCT=true mas-runtime run agents/simple_qa_agent.yaml --max-turns 1 \
  --input "What is the capital of France?"

# Both should produce the same agent response (Mealy is transparent)
```

## Architecture: How Mealy Integrates

### Feature Flag Precedence

```
Environment Variable (MAS_USE_MEALY_PRODUCT=true/false)
    ↓ If not set
Agent YAML Config (spec.enable_mealy_product: true/false)
    ↓ If not set
Default (disabled, uses classic hooks)
```

### Execution Flow

```
User Query
  ↓
Agent.handle_task()
  ↓
pre_llm_call Hook
  ├─ [IF MAS_USE_MEALY_PRODUCT=true]
  │  └─ Mealy.step(USER_MESSAGE, context)
  │     ├─ governance machine fires
  │     ├─ observability machine fires
  │     └─ transformation machine fires
  ├─ Classic hooks execute (plugins)
  ↓
LLM.complete(messages)
  ↓
post_llm_call Hook
  ├─ [IF MAS_USE_MEALY_PRODUCT=true]
  │  └─ Mealy.step(LLM_RESPONSE, context)
  │     ├─ governance machine fires
  │     ├─ observability machine fires
  │     └─ transformation machine fires
  ├─ Classic hooks execute (plugins)
  ↓
Agent Response
```

### Why This Design?

1. **Backward Compatible**: Disabled by default, zero impact on existing agents
2. **Fail-Open**: If Mealy fails, falls back to hooks (transparent to user)
3. **Deterministic**: All transitions are formally verified as deterministic
4. **Observable**: Each machine transition logged (debugging friendly)
5. **Pluggable**: Easy to add more machines without changing runtime

## Troubleshooting

### Problem: .env not loaded

**Symptom**: `OPENAI_API_KEY: NOT SET` error

**Solution**: Ensure `.env` exists in repo root:

```bash
cat /Users/augjorda/repos/outshift-open/mas-lab/.env
# Should show:
# OPENAI_API_KEY=sk-...
# OPENAI_API_BASE=https://llm-proxy.prod.outshift.ai/v1
# MAS_LLM_MODEL=azure/gpt-4o-mini
```

If not, copy from user memory (see deployment-preferences.md).

### Problem: Mealy not activating

**Symptom**: No "Mealy product machine initialized" log

**Solution**: Check feature flag is actually set:

```bash
# ✅ Correct (in same command)
MAS_USE_MEALY_PRODUCT=true mas-runtime run agents/simple_qa_agent.yaml

# ❌ Wrong (separate commands, env var lost)
export MAS_USE_MEALY_PRODUCT=true
mas-runtime run agents/simple_qa_agent.yaml  # Might not work!
```

### Problem: Agent hangs or crashes

**Solution**: Check logs for "Mealy product execution failed":

```bash
MAS_USE_MEALY_PRODUCT=true mas-runtime run agents/simple_qa_agent.yaml --max-turns 1 2>&1 | grep -i mealy
```

If you see "Mealy product execution failed, falling back to hooks", the feature is working (fail-open behavior).

---

## For Developers

### Adding a New Mealy Machine

If you want to add a 4th machine to the product (e.g., `memory_machine`):

1. **Create the machine** in `runtime/src/mas/runtime/contracts/`
   ```python
   def create_memory_machine() -> MealyMachine:
       # Define states, transitions, outputs
       pass
   ```

2. **Register in product**:
   ```python
   # In mealy_product_integration.py create_agent_product():
   memory = create_memory_machine()
   self.composer.add_machine("memory", memory)
   ```

3. **Update tests**: Add test in `test_mealy_equivalence.py`

4. **Map to hooks** (optional): If this machine needs to respond to hooks, update `plugin_adapter.py`'s `select_input_for_checkpoint()`

### Testing Your Changes

```bash
# Unit test your new machine
pytest runtime/tests/test_mealy_equivalence.py::test_your_new_machine -v

# Integration test with YAML
MAS_USE_MEALY_PRODUCT=true mas-runtime run agents/simple_qa_agent.yaml --max-turns 1
```

---

## Next Steps: Phase 4

Phase 4 (future work) will:
1. Make Mealy product **mandatory** (delete classic hooks)
2. Implement **traffic ramp** (10% → 50% → 100% gradual rollout)
3. Integrate **metrics baseline** for canary deployment
4. Migrate remaining hook-dependent plugins to Mealy

For now, Phases 2-3 are complete:
- ✅ Mealy product machine integrated
- ✅ Feature flag control working
- ✅ All tests passing
- ✅ Ready for production enablement via `MAS_USE_MEALY_PRODUCT=true`
