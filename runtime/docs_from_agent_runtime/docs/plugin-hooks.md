# Plugin Hooks Documentation

This document lists all hooks used by plugins and their execution order.

**Critical for paper**: Demonstrates hook system design and conflict resolution.

## Hook System Overview

The hook system allows plugins to intercept and modify agent behavior at key points:
- **Pre-execution**: Before main agent logic
- **Post-execution**: After main agent logic  
- **Pre-prompt**: Before prompt construction
- **Post-prompt**: After prompt construction
- **Pre-tool**: Before tool execution
- **Post-tool**: After tool execution

## Hooks by Plugin

### Core Plugins (agent-runtime/src/mas/runtime/core_plugins.py)

**AuthPlugin**
- No hooks (provides authorization methods)

**LocalAuthPlugin**
- No hooks (mock auth for testing)

---

### Memory Plugins

**MemoryPlugin** (memory_plugin.py)
- No hooks (provides memory storage/retrieval methods)

**RedisMemoryPlugin** (redis_memory_plugin.py)
- No hooks (persistent memory backend)

---

### Skills & Tools

**SkillPlugin** (skill_plugin.py)
- No hooks (provides skill registry and execution)

---

### Prompts

**PromptManagerPlugin** (prompt_manager.py)
- No hooks (template rendering methods)
- Note: Could add `on_post_prompt_build` hook for template injection

---

### Agent-to-Agent Communication

**A2APlugin** (a2a_plugin.py)
- No hooks (async message passing)
- Uses event queue pattern instead

---

### LLM Integration

**LLMFactory** (llm_factory.py)
- No hooks (LLM client factory)

---

### Reasoning

**DSPyPlugin** (dspy_plugin.py)
- No hooks (reasoning methods)

**TreeOfThoughtsPlugin** (planning_plugin.py)
- No hooks (planning methods)

---

### User I/O

**CLIUserIOPlugin** (user_io_plugin.py)
- No hooks (CLI input/output)

**APIUserIOPlugin** (user_io_plugin.py)
- No hooks (API request/response buffering)

**GUIUserIOPlugin** (user_io_plugin.py)
- Not yet implemented

---

### Perturbation (Testing)

**BiasedPerturbationPlugin** (perturbation_plugin.py)
- **Hook**: `on_post_llm_call(output, **kwargs) -> output`
  - Triggered after LLM response
  - Applies systematic bias with probability
  - Records telemetry for detection testing

**DriftingPerturbationPlugin** (perturbation_plugin.py)
- **Hook**: `on_post_llm_call(output, **kwargs) -> output`
  - Triggered after LLM response
  - Applies gradual quality degradation
  - Records telemetry for drift detection

**FailurePerturbationPlugin** (perturbation_plugin.py)
- **Hook**: `on_post_llm_call(output, **kwargs) -> output`
  - Triggered after LLM response
  - Injects failures randomly
  - Records telemetry before raising exception
- **Hook**: `on_post_tool_call(output, **kwargs) -> output`
  - Triggered after tool execution
  - Same failure injection logic

**LatencyPerturbationPlugin** (perturbation_plugin.py)
- **Hook**: `on_post_llm_call(output, **kwargs) -> output`
  - Triggered after LLM response
  - Adds artificial delays
  - Records telemetry for performance testing
- **Hook**: `on_post_tool_call(output, **kwargs) -> output`
  - Triggered after tool execution
  - Same latency injection logic

---

### Semantic Negotiation

**SemanticNegotiationPlugin** (semantic_negotiation_plugin.py)
- **Hook**: `on_pre_execution(data, **kwargs) -> data`
  - Triggered before agent execution
  - Negotiates ontology with peers
  - Returns unmodified data (side effect only)
  
- **Hook**: `on_post_prompt_build(prompt: str) -> str`
  - Triggered after prompt construction
  - Appends negotiated ontology to prompt
  - Returns modified prompt

---

### Transport

**SLIMTransportPlugin** (transport_plugin.py)
- No hooks (transport methods using A2A)

**HTTPTransportPlugin** (transport_plugin.py)
- No hooks (HTTP request/responses)

**MailboxTransportPlugin** (transport_plugin.py)
- No hooks (async mailbox queue)

---

## Hook Execution Order

When multiple plugins use the same hook, execution order is determined by plugin composition order:

```python
# Example: Agent with semantic negotiation
class MyAgent:
    def __init__(self):
        self.negotiation = SemanticNegotiationPlugin()
        self.prompts = PromptManagerPlugin()
    
    async def execute(self, task: str):
        # 1. Pre-execution hooks
        await self.negotiation.on_pre_execution(
            data=None,
            a2a_plugin=self.a2a,
            available_agents=["agent2"],
        )
        
        # 2. Prompt construction
        base_prompt = self.prompts.render("task_template", task=task)
        
        # 3. Post-prompt hooks
        enriched_prompt = self.negotiation.on_post_prompt_build(base_prompt)
        
        # 4. Execute with enriched prompt
        result = await self.llm.generate(enriched_prompt)
        
        return result
```

**Order**: Plugins are called in the order they are initialized.

---

## Hook Conflicts

### Potential Conflict: Multiple Prompt Enhancers

**Scenario**: Multiple plugins modify the prompt

```python
# Both SemanticNegotiation and CustomPlugin modify prompt
enriched1 = negotiation.on_post_prompt_build(prompt)
enriched2 = custom.on_post_prompt_build(enriched1)  # Chaining works
```

**Resolution**: Chain hooks sequentially (no conflict if each plugin appends)

---

### Potential Conflict: Perturbation Order

**Scenario**: Multiple perturbations applied

```python
# Order matters: bias → drift vs. drift → bias
result1 = drift.apply_perturbation(bias.apply_perturbation(value))
result2 = bias.apply_perturbation(drift.apply_perturbation(value))
# result1 != result2 (non-commutative)
```

**Resolution**: Document the intended order (bias first, then drift)

---

### No Conflicts Detected

Current plugin set has **NO hook conflicts**:
- Only 1 plugin uses `on_pre_execution` (SemanticNegotiation)
- Only 1 plugin uses `on_post_prompt_build` (SemanticNegotiation)
- Perturbation plugins use composition (not hooks), so order is explicit

**Validation**: See [test_all_plugins_integration.py](../agent-runtime/tests/test_all_plugins_integration.py)

---

## Future Hooks (Not Yet Implemented)

**Potential additions for richer plugin ecosystem**:
- `on_pre_tool_call(tool_name, args) -> modified_args`
- `on_post_tool_call(tool_name, result) -> modified_result`
- `on_pre_llm_call(prompt) -> modified_prompt`
- `on_post_llm_call(response) -> modified_response`
- `on_error(exception) -> recovery_action`
- `on_state_change(old_state, new_state) -> None`

---

## Design Principles

1. **Hooks return data** (for modification hooks) or **None** (for side-effect hooks)
2. **Hooks are optional** - plugins work without hook infrastructure
3. **Plugins are composable** - no hidden dependencies between plugins
4. **Execution order is explicit** - determined by initialization order
5. **No magic** - hooks are called explicitly by agent runtime

---

## References

- **Integration Test**: [test_all_plugins_integration.py](../agent-runtime/tests/test_all_plugins_integration.py)
- **Plugin Implementations**: [agent-runtime/src/mas/runtime/](../agent-runtime/src/mas/runtime/)
- **Example Usage**: [examples/05_full_featured_agent.py](../examples/05_full_featured_agent.py)
