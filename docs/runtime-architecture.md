# Agent Runtime: Architecture Reference

**Version**: 2.0  
**Date**: 2026-02-15  
**Status**: **NORMATIVE** - This is the authoritative reference for the runtime architecture.

---

## Executive Summary

This document defines the complete architecture of the Agent Runtime system, clarifying the separation between:
1. **Main Loop** (Mealy machine orchestrator)
2. **Design Patterns** (ReAct, CoT, Planning - as composable plugins)
3. **Base Functions** (Primitives: LLM call, tool execution, memory access, etc.)
4. **Hook System** (Governance and observability injection points)

**Critical Design Principle**: The Runtime is a **Meta-Framework**. It does NOT impose a specific reasoning pattern (ReAct, CoT, Chain-of-Thought, etc.). Instead, it provides:
- A minimal main loop that orchestrates the Mealy machine state transitions
- A hook system for plugins to inject behavior at transition boundaries
- Base functions that plugins can compose to implement any pattern

---

## Table of Contents

1. [Architecture Layers](#architecture-layers)
2. [The Main Loop](#the-main-loop)
3. [The Mealy Machine](#the-mealy-machine)
4. [Design Patterns as Plugins](#design-patterns-as-plugins)
5. [Base Functions](#base-functions)
6. [Hook System](#hook-system)
7. [Deployment Models](#deployment-models)
8. [Implementation Status](#implementation-status)

---

## 1. Architecture Layers

The runtime is organized into three distinct layers:

```
┌────────────────────────────────────────────────────────────┐
│                    APPLICATION LAYER                       │
│  (User Code: Agent Manifests, Skills, Tools)               │
└───────────────────────────────┬────────────────────────────┘
                                │
┌───────────────────────────────▼────────────────────────────┐
│                    PATTERN LAYER                           │
│  (Design Patterns: ReAct, CoT, Planning - AS PLUGINS)      │
│  - ReActPlugin: Implements Observe→Reason→Act loop         │
│  - CoTPlugin: Implements Chain-of-Thought reasoning        │
│  - PlanningPlugin: Implements hierarchical planning        │
└───────────────────────────────┬────────────────────────────┘
                                │
┌───────────────────────────────▼────────────────────────────┐
│                    RUNTIME LAYER                           │
│  (Main Loop + Base Functions + Hook System)                │
│  - Main Loop: Mealy machine orchestrator                   │
│  - Base Functions: llm_call(), tool_call(), memory_*()     │
│  - Hook System: Injection points for plugins               │
└───────────────────────────────┬────────────────────────────┘
                                │
┌───────────────────────────────▼────────────────────────────┐
│                    INFRASTRUCTURE LAYER                    │
│  (LLM Providers, MCP Servers, Transport, Telemetry)        │
└────────────────────────────────────────────────────────────┘
```

### Key Principle: Separation of Concerns

- **Main Loop** does NOT know about ReAct, CoT, or any specific pattern
- **Design Patterns** are implemented as plugins that compose base functions
- **Base Functions** are atomic operations that patterns can orchestrate
- **Hooks** allow governance/observability WITHOUT changing business logic

---

## 2. The Main Loop

### 2.1 Responsibilities

The main loop is **ONLY** responsible for:

1. **Lifecycle Management**:
   - Agent initialization (plugin loading)
   - Startup/shutdown orchestration
   - Signal handling (SIGTERM, SIGINT)
   - Graceful degradation

2. **Event Dispatch**:
   - OS signals (from CLI/controller wrapper)
   - Network messages (from A2A/SLIM transport)
   - Timer events (for scheduled tasks)

3. **State Machine Execution**:
   - Track current Mealy machine state
   - Validate state transitions
   - Execute hooks at transition boundaries

4. **Error Recovery**:
   - Catch exceptions from plugins
   - Transition to ERROR state
   - Emit diagnostic events

### 2.2 What the Main Loop Does NOT Do

❌ **LLM reasoning** (handled by LLM base function + design pattern plugins)  
❌ **Tool selection** (handled by design pattern plugins, e.g., ReActPlugin)  
❌ **Memory management** (handled by MemoryPlugin)  
❌ **Prompt construction** (handled by PromptManagerPlugin)  

### 2.3 Main Loop Pseudocode

```python
class AgentMainLoop:
    """
    Minimal main loop orchestrating Mealy machine.
    
    This is the ONLY code that should exist in the runtime core.
    All business logic (ReAct, CoT, etc.) is in plugins.
    """
    
    def __init__(self, agent: BaseAgent, machine: MealyMachine):
        self.agent = agent
        self.machine = machine  # Formal Mealy state tracker
        self.running = False
        
    def start(self):
        """Start agent main loop."""
        self.running = True
        self.machine.reset()  # Initialize to IDLE state
        
        # Setup signal handlers
        signal.signal(signal.SIGTERM, self._handle_shutdown)
        signal.signal(signal.SIGINT, self._handle_shutdown)
        
        # Emit startup event
        self.agent.plugins.execute_hooks("pre_execution")
        
        try:
            # Main event loop
            while self.running:
                # Wait for next event (blocking)
                event = self._wait_for_event()
                
                # Validate transition
                if not self.machine.can_transition(event.type):
                    logger.error(f"Invalid transition: {self.machine.current_state} + {event.type}")
                    continue
                
                # Execute transition hooks
                self.agent.plugins.execute_hooks(
                    "pre_state_transition",
                    from_state=self.machine.current_state,
                    event=event
                )
                
                # Perform transition
                old_state = self.machine.current_state
                new_state, output = self.machine.transition(event)
                
                # Execute post-transition hooks
                self.agent.plugins.execute_hooks(
                    "post_state_transition",
                    from_state=old_state,
                    to_state=new_state,
                    output=output
                )
                
                # Terminal state check
                if new_state in {AgentState.TERMINATED, AgentState.ERROR}:
                    self.running = False
                    
        except Exception as e:
            logger.exception("Main loop crashed")
            self.machine.transition_to(AgentState.ERROR)
        finally:
            self.agent.plugins.execute_hooks("post_execution")
    
    def _wait_for_event(self) -> Event:
        """Wait for next event (user input, message, signal, timer)."""
        # Implementation depends on deployment mode:
        # - CLI mode: Wait for stdin
        # - A2A mode: Wait for message queue
        # - Controller mode: Wait for IPC signal
        pass
    
    def _handle_shutdown(self, signum, frame):
        """Graceful shutdown on SIGTERM/SIGINT."""
        logger.info("Shutdown signal received")
        self.running = False
        self.machine.transition_to(AgentState.TERMINATED)
```

**Key Points**:
- Main loop is ~100 lines (not 1000+)
- No LLM calls, no tool execution, no prompt building
- Just event dispatch + state tracking + hook execution

---

## 3. The Mealy Machine

### 3.1 Formal Definition

The runtime's behavior is modeled as a **Mealy Machine**:

**M = (S, I, O, δ, λ, s₀)**

Where:
- **S** (States): `{IDLE, REASONING, ACTING, AUDITING, TERMINATED, ERROR, ...}`
- **I** (Inputs): `{USER_MESSAGE, LLM_RESPONSE, TOOL_RESULT, APPROVAL_GRANTED, SHUTDOWN, ...}`
- **O** (Outputs): `{LLM_CALL, TOOL_CALL, AUDIT_LOG, AGENT_RESPONSE, ...}`
- **δ** (Transition Function): `S × I → S`
- **λ** (Output Function): `S × I → O`
- **s₀** (Initial State): `IDLE`

### 3.2 Standard State Machine

```
    USER_MESSAGE/LLM_CALL
IDLE ────────────────────> REASONING
                              │
                              │ LLM_RESPONSE (tool requested)
                              │ / AUTHORIZATION_REQUEST
                              ▼
                          AUTHORIZATION
                         /            \
  APPROVAL_GRANTED      /              \  APPROVAL_DENIED
  / TOOL_CALL          /                \  / ABORT
                      ▼                  ▼
                   ACTING              AUDITING
                      │                  │
                      │ TOOL_RESULT      │
                      │ / LLM_CALL       │
                      ▼                  │
                   REASONING ────────────┘
                      │
                      │ LLM_RESPONSE (final answer)
                      │ / AUDIT_LOG
                      ▼
                   AUDITING
                      │
                      │ SHUTDOWN / AGENT_RESPONSE
                      ▼
                  TERMINATED
```

### 3.3 Relation to Main Loop

The main loop **implements** the Mealy machine:
- `machine.current_state` tracks S
- `event.type` is I
- `machine.transition(event)` computes δ and λ
- Hooks execute at transition boundaries

The machine is **explicit** (see `mealy_machine.py`) for:
- Formal verification (property checks)
- Trace validation (CI/CD)
- Academic proofs (Theorem 1, Theorem 2)

---

## 4. Design Patterns as Plugins

### 4.1 Why Patterns are Plugins

**Problem**: If we hardcode ReAct in the main loop (current `runtime.py`), we cannot:
- Swap ReAct for CoT
- Compose multiple patterns (e.g., ReAct + Planning)
- Test patterns in isolation
- Formally verify pattern correctness

**Solution**: Patterns are **plugins** that:
- Register hooks (`pre_llm_call`, `post_tool_call`, etc.)
- Compose base functions (`llm_call()`, `tool_call()`)
- Maintain their own state (separate from agent state)

### 4.2 Example: ReAct as a Plugin

```python
class ReActPlugin(BasePlugin):
    """
    Implements ReAct pattern: Reason → Act → Observe loop.
    
    This plugin does NOT modify the main loop. Instead, it:
    1. Listens for USER_MESSAGE events
    2. Orchestrates llm_call() → tool_call() → llm_call() cycle
    3. Emits final AGENT_RESPONSE
    """
    
    def __init__(self, max_steps: int = 5):
        self.max_steps = max_steps
        self.iteration = 0
        
    def attach_agent(self, agent: BaseAgent):
        super().attach_agent(agent)
        # Register for relevant hooks
        self.agent.plugins.register_hook("on_user_message", self.handle_user_input)
        
    async def handle_user_input(self, message: str, **kwargs):
        """
        Main ReAct loop entry point.
        
        This is called when main loop receives USER_MESSAGE event.
        """
        conversation = [{"role": "user", "content": message}]
        self.iteration = 0
        
        while self.iteration < self.max_steps:
            self.iteration += 1
            
            # REASON: Call LLM
            response = await self.agent.llm_call(
                messages=conversation,
                system_prompt=self._react_system_prompt()
            )
            
            # Parse LLM response
            action = self._parse_action(response)
            
            if action["type"] == "final_answer":
                # Emit response and terminate
                await self.agent.send_response(action["content"])
                return {"status": "completed"}
            
            elif action["type"] == "tool_call":
                # ACT: Execute tool
                tool_result = await self.agent.tool_call(
                    tool_name=action["tool_name"],
                    arguments=action["arguments"]
                )
                
                # OBSERVE: Add to conversation
                conversation.append({"role": "assistant", "content": response})
                conversation.append({"role": "tool", "content": str(tool_result)})
                
                # Loop continues to next iteration
            else:
                # Malformed response, abort
                logger.warning(f"Malformed LLM response: {response}")
                return {"status": "error", "reason": "malformed_response"}
        
        # Max iterations exceeded
        logger.warning(f"ReAct loop exceeded {self.max_steps} iterations")
        return {"status": "timeout"}
    
    def _react_system_prompt(self) -> str:
        """Standard ReAct instructions."""
        return """You are a helpful assistant using a ReAct (Reasoning + Acting) approach.

For each query:
1. THINK: Reason about what needs to be done
2. ACT: Use tools if needed (format: {"type": "tool_call", "tool_name": "...", "arguments": {...}})
3. OBSERVE: Review tool results
4. ANSWER: Provide final response (format: {"type": "final_answer", "content": "..."})
"""
    
    def _parse_action(self, response: str) -> dict:
        """Parse LLM response into action dict."""
        # Implementation: JSON parsing, fallback for text responses
        pass
```

**Key Points**:
- ReActPlugin is ~150 lines (vs 1000+ in current runtime.py)
- It composes base functions (`llm_call`, `tool_call`)
- It registers ONE hook (`on_user_message`)
- Main loop never mentions "ReAct"

### 4.3 Example: Chain-of-Thought as a Plugin

```python
class CoTPlugin(BasePlugin):
    """
    Implements Chain-of-Thought reasoning pattern.
    
    Modifies LLM prompts to include "Let's think step by step" instruction.
    """
    
    def attach_agent(self, agent: BaseAgent):
        super().attach_agent(agent)
        self.agent.plugins.register_hook("post_prompt_build", self.inject_cot_instructions)
    
    def inject_cot_instructions(self, prompt: str, **kwargs) -> str:
        """Inject CoT instructions into prompt."""
        return prompt + "\n\nLet's think step by step:"
```

**Key Points**:
- CoTPlugin is ~20 lines
- It uses a hook (`post_prompt_build`) to modify prompts
- It does NOT replace the main loop
- Can be combined with ReActPlugin

### 4.4 Pattern Composition

Plugins can be composed:

```python
agent = BaseAgent("my-agent")

# Add design patterns
agent.register_plugin(ReActPlugin(max_steps=5), priority=100)
agent.register_plugin(CoTPlugin(), priority=90)  # Runs after ReAct

# Add capabilities
agent.register_plugin(MemoryPlugin(), priority=80)
agent.register_plugin(ToolsPlugin(), priority=70)

# Add governance
agent.register_plugin(AuthPlugin(), priority=10)  # High priority = runs first
```

---

## 5. Base Functions

**Base Functions** are the atomic operations that design patterns compose. They are methods on `BaseAgent` that:
- Have no business logic (just dispatch to infrastructure)
- Are synchronous or async (depending on transport)
- Emit telemetry events
- Execute hooks at their boundaries

### 5.1 Complete List of Base Functions

#### 5.1.1 LLM Functions

```python
async def llm_call(
    self,
    messages: List[Dict[str, str]],
    system_prompt: Optional[str] = None,
    temperature: float = 0.7,
    max_tokens: Optional[int] = None,
    **kwargs
) -> str:
    """
    Call LLM and return response.
    
    Hooks executed:
    - pre_llm_call(messages, system_prompt, **kwargs) -> modified kwargs
    - post_llm_call(response, **kwargs) -> modified response
    
    Returns:
        LLM response content (string)
    """
    # Execute pre-hook
    hook_context = self.plugins.execute_hooks(
        "pre_llm_call",
        messages=messages,
        system_prompt=system_prompt,
        temperature=temperature,
        max_tokens=max_tokens,
        **kwargs
    )
    
    # Emit telemetry
    self.recorder.emit({
        "type": "llm_call",
        "agent_id": self.agent_id,
        "messages": messages,
        "system_prompt": system_prompt
    })
    
    # Call infrastructure
    response = await self.llm_provider.complete(
        messages=hook_context["messages"],
        system_prompt=hook_context.get("system_prompt"),
        temperature=hook_context.get("temperature", 0.7),
        max_tokens=hook_context.get("max_tokens")
    )
    
    # Execute post-hook
    final_response = self.plugins.execute_hooks(
        "post_llm_call",
        response=response,
        **hook_context
    )
    
    # Emit telemetry
    self.recorder.emit({
        "type": "llm_response",
        "agent_id": self.agent_id,
        "response": final_response
    })
    
    return final_response
```

#### 5.1.2 Tool Functions

```python
async def tool_call(
    self,
    tool_name: str,
    arguments: Dict[str, Any],
    **kwargs
) -> Dict[str, Any]:
    """
    Execute a tool and return result.
    
    Hooks executed:
    - pre_tool_call(tool_name, arguments, **kwargs) -> modified kwargs
    - post_tool_call(result, **kwargs) -> modified result
    
    Returns:
        Tool result (dict with status, data, error)
    """
    # Execute pre-hook (governance check)
    hook_context = self.plugins.execute_hooks(
        "pre_tool_call",
        tool_name=tool_name,
        arguments=arguments,
        **kwargs
    )
    
    # Check if hook blocked the call
    if hook_context.get("blocked"):
        return {
            "status": "blocked",
            "reason": hook_context.get("reason", "Governance policy violation")
        }
    
    # Emit telemetry
    self.recorder.emit({
        "type": "tool_call",
        "agent_id": self.agent_id,
        "tool_name": tool_name,
        "arguments": arguments
    })
    
    # Execute tool
    try:
        result = await self.tools_provider.execute(
            tool_name=hook_context["tool_name"],
            arguments=hook_context["arguments"]
        )
    except Exception as e:
        result = {"status": "error", "error": str(e)}
    
    # Execute post-hook
    final_result = self.plugins.execute_hooks(
        "post_tool_call",
        result=result,
        tool_name=tool_name,
        **hook_context
    )
    
    # Emit telemetry
    self.recorder.emit({
        "type": "tool_result",
        "agent_id": self.agent_id,
        "tool_name": tool_name,
        "result": final_result
    })
    
    return final_result
```

#### 5.1.3 Memory Functions

```python
async def memory_read(
    self,
    memory_type: str,
    query: Dict[str, Any],
    **kwargs
) -> List[Dict[str, Any]]:
    """
    Read from memory (STM, LTM, episodic, semantic).
    
    Hooks executed:
    - pre_memory_read(memory_type, query, **kwargs) -> modified kwargs
    - post_memory_read(results, **kwargs) -> modified results
    """
    pass

async def memory_write(
    self,
    memory_type: str,
    data: Dict[str, Any],
    **kwargs
) -> Dict[str, Any]:
    """
    Write to memory.
    
    Hooks executed:
    - pre_memory_write(memory_type, data, **kwargs) -> modified kwargs
    - post_memory_write(result, **kwargs) -> modified result
    """
    pass
```

#### 5.1.4 Communication Functions

```python
async def send_message(
    self,
    recipient: str,
    content: Any,
    **kwargs
) -> Dict[str, Any]:
    """
    Send message to another agent (A2A).
    
    Hooks executed:
    - pre_agent_communication(recipient, content, **kwargs) -> modified kwargs
    - post_agent_communication(result, **kwargs) -> modified result
    """
    pass

async def broadcast(
    self,
    content: Any,
    **kwargs
) -> Dict[str, Any]:
    """
    Broadcast message to all agents.
    
    Hooks executed:
    - pre_agent_communication(recipient="*", content, **kwargs)
    - post_agent_communication(result, **kwargs)
    """
    pass

async def send_response(
    self,
    content: str,
    **kwargs
) -> None:
    """
    Send response to user (or coordinator).
    
    This is the terminal operation for most agents.
    """
    pass
```

### 5.2 Why These Functions are Exhaustive

**Theorem (Completeness of Base Functions)**:  
*Any agent behavior can be implemented by composing the 4 function categories:*
1. **LLM**: Reasoning, natural language generation
2. **Tools**: External actions, data retrieval
3. **Memory**: Context persistence, learning
4. **Communication**: Coordination, user interaction

**Proof Sketch**:
- ReAct = `llm_call()` + `tool_call()` in a loop
- CoT = `llm_call()` with modified prompts
- Planning = `llm_call()` + `memory_write()` (store plan) + `memory_read()` (retrieve plan)
- Multi-Agent = `send_message()` + `llm_call()` + `tool_call()`

Any additional "capability" (e.g., web search, database query) is a **tool**, not a new base function.

### 5.3 Base Functions vs Plugins

| Aspect | Base Functions | Plugins |
|--------|----------------|---------|
| **Location** | Methods on `BaseAgent` | Separate classes |
| **Purpose** | Infrastructure dispatch | Business logic |
| **Complexity** | ~50 lines each | Variable (20-500 lines) |
| **Composition** | Called by plugins | Call base functions |
| **Mocking** | Via infrastructure layer | Via plugin replacement |

---

## 6. Hook System

### 6.1 Hook Types

Hooks are classified by their **impact on execution**:

1. **Observability Hooks** (read-only):
   - `pre_llm_call`, `post_llm_call`
   - `pre_tool_call`, `post_tool_call`
   - Purpose: Telemetry, logging, metrics
   - Return value: Ignored

2. **Modification Hooks** (read-write):
   - `post_prompt_build`
   - `post_llm_call` (can modify response)
   - `post_tool_call` (can modify result)
   - Purpose: Context injection, PII scrubbing
   - Return value: Modified data (replaces original)

3. **Blocking Hooks** (can abort):
   - `pre_tool_call`
   - `pre_agent_communication`
   - Purpose: Governance, authorization
   - Return value: `{"blocked": True, "reason": "..."}` aborts operation

### 6.2 Hook Return Values

**Rule**: Hooks return a dictionary that is **merged** with the original context.

```python
# Example: PII Scrubbing Hook
class PIIScrubbingPlugin(BasePlugin):
    def post_llm_call(self, response: str, **kwargs) -> dict:
        """Remove PII from LLM response."""
        scrubbed_response = self._remove_pii(response)
        return {"response": scrubbed_response}  # Replaces original response

# Example: Governance Hook
class GovernancePlugin(BasePlugin):
    def pre_tool_call(self, tool_name: str, arguments: dict, **kwargs) -> dict:
        """Block unauthorized tool calls."""
        if not self._is_authorized(tool_name):
            return {"blocked": True, "reason": f"Tool {tool_name} not authorized"}
        return {}  # Allow execution
```

### 6.3 Hook Execution Order

Hooks are executed in **priority order** (lowest number = highest priority):

```python
agent.register_plugin(AuthPlugin(), priority=10)        # Runs first
agent.register_plugin(GovernancePlugin(), priority=20)  # Runs second
agent.register_plugin(AuditPlugin(), priority=100)      # Runs last
```

For `pre_*` hooks, execution stops if any plugin returns `{"blocked": True}`.

### 6.4 Hook Impact on Mealy Machine

Hooks can change the Mealy machine's trajectory:

```
Without Governance:
IDLE → (USER_MESSAGE) → REASONING → (LLM_RESPONSE) → ACTING

With Governance (pre_tool_call blocks):
IDLE → (USER_MESSAGE) → REASONING → (LLM_RESPONSE) → AUTHORIZATION → (APPROVAL_DENIED) → AUDITING → TERMINATED
```

**Key**: Hooks execute WITHIN a transition, not between states. They modify the λ (output) but not δ (next state).

---

## 7. Deployment Models

The same agent manifest can be deployed in multiple modes:

### 7.1 Monolithic (Single Process)

```
┌─────────────────────────────────────┐
│  Python Process                     │
│  ┌──────────────┐  ┌──────────────┐ │
│  │ Agent A      │  │ Agent B      │ │
│  │ ReActPlugin  │  │ CoTPlugin    │ │
│  └──────────────┘  └──────────────┘ │
│  ┌──────────────────────────────┐   │
│  │ In-Memory Message Bus        │   │
│  └──────────────────────────────┘   │
└─────────────────────────────────────┘

Command: mas-ctl run --mode=monolith
```

**Use Cases**:
- Local development
- Testing
- Simple deployments (single-agent systems)

**Characteristics**:
- All agents in one process
- In-memory communication (no network)
- Fastest execution (no IPC overhead)

### 7.2 Distributed (Multi-Process, Production)

```
┌───────────────┐     A2A/SLIM      ┌───────────────┐
│  Container 1  │◄─────────────────►│  Container 2  │
│  Agent A      │    (Network)      │  Agent B      │
│  ReActPlugin  │                   │  CoTPlugin    │
└───────┬───────┘                   └───────┬───────┘
        │                                   │
        │  OTel Traces                OTel Traces
        ▼                                   ▼
┌─────────────────────────────────────────────────┐
│  Observability Stack (OTel Collector, Zipkin)  │
└─────────────────────────────────────────────────┘

Command: mas-ctl run --mode=distributed
```

**Use Cases**:
- Production deployments
- Multi-agent systems
- Scalability requirements

**Characteristics**:
- Each agent in separate container/process
- Network communication (A2A/SLIM)
- MCP for tools/memory (remote servers)
- OTel for distributed tracing

### 7.3 Hybrid (Controller + Agents)

```
┌──────────────────────────────────────┐
│  Controller Process                  │
│  ┌────────────────────────────────┐  │
│  │ Coordinator Agent              │  │
│  │ (Dispatches tasks)             │  │
│  └───────┬────────────────────────┘  │
└──────────┼───────────────────────────┘
           │  IPC (Pipes/Sockets)
     ┌─────┼─────┐
     │     │     │
     ▼     ▼     ▼
   ┌───┐ ┌───┐ ┌───┐
   │ A1│ │ A2│ │ A3│  (Child Processes)
   └───┘ └───┘ └───┘

Command: mas-ctl run --mode=hybrid
```

**Use Cases**:
- Development with parallelism
- Testing distributed logic locally
- Hybrid cloud deployments (some local, some remote)

---

## 8. Implementation Status

### 8.1 Current State (2026-02-15)

| Component | Status | Issues |
|-----------|--------|--------|
| **BaseAgent** | ✅ Implemented | None |
| **PluginRegistry** | ✅ Implemented | None |
| **Hooks System** | ✅ Implemented | Hook return values need clarification (this doc) |
| **MealyMachine** | ✅ Implemented | Not connected to runtime (exists as validation only) |
| **Main Loop** | ❌ **MISSING** | Conflated with ReAct in `runtime.py` |
| **ReActPlugin** | ⚠️ **INCORRECT** | Implemented inline in `runtime.py`, should be plugin |
| **SimpleLoop** | ⚠️ **DUPLICATED** | Exists in `simple_loop.py` but not used |
| **Base Functions** | ⚠️ **INCOMPLETE** | Scattered across `runtime.py`, need consolidation |

### 8.2 Critical Issues

1. **`runtime.py` Conflates Main Loop + ReAct**:
   - `AgentRuntime.handle_task()` implements ReAct loop inline (~400 lines)
   - Should be: Main loop (~100 lines) + ReActPlugin (~150 lines)

2. **`simple_loop.py` Not Integrated**:
   - Contains correct standalone ReAct implementation
   - Not used by main runtime
   - Should be refactored into `ReActPlugin`

3. **Base Functions Not Explicit**:
   - `llm_call`, `tool_call`, etc. are embedded in `runtime.py`
   - Should be methods on `BaseAgent` that plugins call

### 8.3 Refactoring Plan

**Phase 1: Extract Base Functions** (HIGH PRIORITY)
- [ ] Create `BaseAgent.llm_call()` method
- [ ] Create `BaseAgent.tool_call()` method
- [ ] Create `BaseAgent.memory_read()` / `memory_write()` methods
- [ ] Create `BaseAgent.send_message()` / `broadcast()` methods
- [ ] Remove these from `AgentRuntime`

**Phase 2: Create ReActPlugin** (HIGH PRIORITY)
- [ ] Move ReAct logic from `runtime.py:handle_task()` to `ReActPlugin`
- [ ] ReActPlugin composes base functions
- [ ] Delete or refactor `simple_loop.py` (merge logic)

**Phase 3: Create Main Loop** (HIGH PRIORITY)
- [ ] Implement `AgentMainLoop` class (pseudocode above)
- [ ] Connect to `MealyMachine` for validation
- [ ] Remove event loop logic from `AgentRuntime`

**Phase 4: Add Missing Patterns** (MEDIUM PRIORITY)
- [ ] Create `CoTPlugin`
- [ ] Create `PlanningPlugin` (using existing `planning_plugin.py`)
- [ ] Document pattern composition

**Phase 5: Verify Deployment Modes** (MEDIUM PRIORITY)
- [ ] Test monolithic deployment (single process)
- [ ] Test distributed deployment (Docker Compose)
- [ ] Test hybrid deployment (controller + agents)

---

## 9. FAQ

### Q1: Why separate main loop from design patterns?

**A**: Composability and testability. If ReAct is hardcoded, we cannot:
- Test ReAct plugin in isolation
- Swap ReAct for CoT
- Compose ReAct + Planning
- Formally verify ReAct correctness

### Q2: Isn't dependency injection at runtime over-engineered?

**A**: No. The current system uses **plugin-based composition**, not dependency injection (DI).

- **DI**: Framework injects dependencies into constructors (Spring, .NET)
- **Plugin composition**: User registers plugins explicitly

Example:
```python
# NOT dependency injection (no framework magic):
agent = BaseAgent("my-agent")
agent.register_plugin(ReActPlugin())  # Explicit registration

# IS dependency injection (if we were using DI):
@Injectable
class MyAgent:
    def __init__(self, react_plugin: ReActPlugin):  # Framework injects
        self.react = react_plugin
```

Our system is **plugin-based**, not DI-based.

### Q3: How does this relate to the CAIS paper?

**A**: The paper (CAIS'26 submission) presents:
- **Theorem 1**: Hook-based governance preserves correctness
- **Theorem 2**: Mealy machine model is deterministic
- **Empirical Results**: 5% overhead, 0% false positives

This document provides the **implementation** of those concepts.

### Q4: What happened to `ndm_query` and `test_executor` agents?

**A**: They were lost during migration to declarative manifests. See `AGENT_PARITY.md` for restoration plan.

---

## 10. References

- [Mealy Machine Implementation](../agent-runtime/src/mas/runtime/mealy_machine.py)
- [Plugin Registry](../agent-runtime/src/mas/runtime/plugin_registry.py)
- [Hook Definitions](../agent-runtime/src/mas/runtime/hooks.py)
- [CAIS Paper Draft](../paper-agent-runtime-cais26/)
- [Design Patterns Documentation](../agent-runtime/docs/design-patterns.md)

---

**END OF DOCUMENT**
