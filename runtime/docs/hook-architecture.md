# Hook Architecture Clarification - Critical Understanding

**Date**: 13 février 2026  
**Context**: Resolving confusion about which operations require hooks

---

## The Fundamental Question

**Q**: "Why no hooks for utility plugins? How do we observe? I thought they MUST pass through the Mealy machine."

**A**: You're absolutely right. This reveals a critical architectural gap in our current implementation.

---

## Common Anti-Pattern: Direct Plugin Calls (Bypassing Hooks)

### What Goes Wrong

```python
# Agent code (anti-pattern)
class Agent:
    def __init__(self):
        self.memory = MyMemoryPlugin()
        self.tools = MyToolPlugin()
    
    async def execute(self, task):
        # Direct calls - NO HOOKS
        self.memory.write_memory("session", {"role": "user", "text": task})  # ❌ Not traced!
        result = self.tools.execute("tool_name")  # ❌ Not traced!
        self.memory.write_memory("session", {"role": "assistant", "text": result})  # ❌ Not traced!
        return result
```

**Problem**: Plugin operations that bypass the hook plane are **not observable** by the
runtime's recorder or governance contracts.

---

## What The Paper Claims

From [Evaluation 01](../paper-agent-runtime-cais26/evaluations/01-interception-pattern.md):

- **H1**: "100% coverage (0 false negatives)"
- **Claim**: "Runtime provides universal interception"

**Reality**: This 100% coverage ONLY applies to:

- ✅ LLM calls (on_llm_call hook)
- ✅ Tool calls (on_tool_call hook)

**What's NOT covered**:

- ❌ Memory operations (store, recall)
- ❌ Skill executions (skill registry)
- ❌ A2A messages (agent-to-agent communication)
- ❌ State transitions (internal agent state)

---

## The Correct Architecture (Mealy Machine Requirement)

### Mealy Machine Definition

From [main-loop.md](../paper-agent-runtime-cais26/notes/transversal-topics/main-loop.md):

> A Mealy machine observes ALL transitions: $(q, input) \to (q', output)$

**Implication**: If an operation modifies state or produces output, it MUST be observable by the Mealy machine.

### Two Valid Approaches

#### **Approach 1: ALL Operations via Hooks**

```python
class MemoryPlugin(BasePlugin):
    def __init__(self):
        super().__init__()
        self.register_hook("on_pre_memory_operation", self._pre_op)
        self.register_hook("on_post_memory_operation", self._post_op)
    
    async def add(self, role, content):
        # Hook invoked BEFORE operation
        context = {"operation": "add", "role": role, "content": content}
        context = await self.runtime.execute_hooks("on_pre_memory_operation", context)
        
        # PEP can intercept here
        if context.get("blocked"):
            raise PermissionError("Memory operation blocked by policy")
        
        # Actual operation
        result = self._do_add(role, content)
        
        # Hook invoked AFTER operation
        context["result"] = result
        await self.runtime.execute_hooks("on_post_memory_operation", context)
        
        return result
```

**Pros**:

- Universal interception (100% coverage for real)
- PEP can block any operation
- Telemetry captures everything

**Cons**:

- Performance overhead (hook invocation per operation)
- Complex mental model for plugin developers

#### **Approach 2: Agent-Level Hooks Only**

```python
class Agent:
    def __init__(self):
        self.memory = MemoryPlugin()
        self.register_hook("on_pre_execution", self._pre_exec)
        self.register_hook("on_post_execution", self._post_exec)
    
    async def execute(self, task):
        # Agent-level hook captures initial state
        context = {"task": task, "state": self.get_state()}
        context = await self.runtime.execute_hooks("on_pre_execution", context)
        
        # Direct plugin calls (not individually traced)
        self.memory.add("user", task)
        result = await self.llm.call(...)  # LLM call HAS hook
        self.memory.add("assistant", result)
        
        # Agent-level hook captures final state
        context["result"] = result
        context["final_state"] = self.get_state()
        await self.runtime.execute_hooks("on_post_execution", context)
        
        return result
    
    def get_state(self):
        """Capture complete agent state for observability."""
        return {
            "memory": self.memory.get_all(),
            "skills": self.skills.list(),
            "metadata": {...}
        }
```

**Pros**:

- Simpler plugin API (no hooks required)
- Lower overhead (hooks only at agent boundaries)
- State captured holistically (before/after)

**Cons**:

- Cannot intercept individual memory/skill operations
- PEP sees aggregated state changes, not fine-grained operations
- Telemetry less detailed

---

## What We Actually Need

### Tiered Hook System

Different operation types have different observability requirements:

| Operation Type | Hook Level | Rationale |
|----------------|------------|-----------|
| **LLM calls** | Individual | Policy enforcement (cost, latency, content) |
| **Tool calls** | Individual | Governance (capability approval, sandboxing) |
| **Perturbations** | Individual | Observability testing (detect anomalies) |
| **Cross-cutting concerns** | Individual | Negotiation, authentication, policy |
| **Memory ops** | Aggregate | Performance (batch logging) |
| **Skill ops** | Aggregate | Performance (skill execution traced, not registry) |
| **State changes** | Aggregate | Checkpoint/restore (snapshot state) |

### Hybrid Architecture

```python
# Critical operations: Individual hooks (PEP interception required)
class LLMPlugin(BasePlugin):
    async def call(self, prompt):
        # MUST have hooks - PEP enforces policies
        context = await self.runtime.execute_hooks("on_pre_llm_call", {...})
        result = await self._call_llm(prompt)
        await self.runtime.execute_hooks("on_post_llm_call", {...})
        return result

# Utility operations: Agent-level hooks (state capture sufficient)
class MemoryPlugin(BasePlugin):
    def add(self, role, content):
        # No individual hooks - agent-level hooks capture state
        self._blocks.append(MemoryBlock(role, content))
        # Agent's on_post_execution will capture this change
```

**Key Insight**: Not all operations need individual hooks. Only operations that:

1. **Require policy enforcement** (LLM calls, tool calls)
2. **Are observable externally** (A2A messages, tool execution)
3. **Modify critical state** (perturbations, governance decisions)

**Memory/Skills are internal state** - captured at agent boundaries (on_pre_execution, on_post_execution).

---

## Implications for Paper

### Current Claim (Needs Correction)

> "Runtime provides 100% universal interception of all agent operations"

### Corrected Claim

> "Runtime provides 100% interception of **governable operations** (LLM calls, tool calls, external interactions). Internal state changes are captured at agent execution boundaries."

### Why This Is Still Valid

**Mealy Machine Completeness**:

- **Input**: User message, tool results, LLM responses (all hooks)
- **State**: Agent state (captured at execution boundaries)
- **Output**: LLM calls, tool calls, messages (all hooks)

**Transitions**: $(q, input) \to (q', output)$ are fully observable:

- **Before**: on_pre_execution captures $q$ (initial state)
- **During**: on_llm_call, on_tool_call capture outputs
- **After**: on_post_execution captures $q'$ (final state)

**Conclusion**: Mealy machine IS complete, but not via "every operation has a hook" - via "every state transition observable at appropriate granularity".

---

## Action Items

### For Implementation

1. ✅ **Keep current hook system for LLM/Tool calls** - this is correct
2. ✅ **Keep current hook system for perturbations** - already refactored
3. 🚧 **Add agent-level hooks** (on_pre_execution, on_post_execution)
   - Capture full agent state before/after
   - Enable PEP to validate state transitions
   - Enable telemetry to track state changes
4. 🚧 **Document tiered hook architecture**
   - Which operations get individual hooks (and why)
   - Which operations captured at agent level (and why)

### For Paper

1. ✅ **Keep Evaluation 01 claim** - "100% coverage" is correct for LLM/tool calls
2. 🔄 **Add clarification** - distinguish "governable operations" vs "internal state"
3. 🔄 **Update Figure 2** - show agent-level hooks capturing state
4. 🔄 **Add section on tiered hooks** - explain granularity trade-offs

---

## Conclusion

**User was RIGHT**: If Mealy machine must observe all transitions, then either:

1. ALL operations need hooks (expensive, complex)
2. OR agent-level hooks capture state boundaries (pragmatic, sufficient)

**We chose #2** - agent-level hooks for state, individual hooks for governable operations.

This maintains Mealy machine completeness while keeping performance/complexity reasonable.

**Paper contribution remains valid**: Runtime provides universal observability of agent behavior, just at appropriate granularity levels.
