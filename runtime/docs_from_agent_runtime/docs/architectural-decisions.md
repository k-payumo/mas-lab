# Architectural Decisions Record (ADR)

## Table of Contents

1. [Framework Composition Strategy](#framework-composition-strategy)
2. [Main Loop Decisions](#main-loop-decisions)
3. [A2A SDK vs Simple Loop](#a2a-sdk-vs-simple-loop)
4. [Component Decomposition Table](#component-decomposition-table)
5. [Mealy Machine Usage](#mealy-machine-usage)
6. [Registry & Core Architecture](#registry--core-architecture)
7. [Decision Matrix](#decision-matrix)

---

## Framework Composition Strategy

### ADR-001: Wrap, Not Replace

**Decision**: We wrap existing framework main loops via "Boundary Interception" rather than replacing them with a new main loop.

**Rationale**:

1. **Preserve Framework Investment**: Developers using LangChain, AutoGen, LangGraph have invested time learning these frameworks
2. **Avoid "Yet Another Framework" Problem**: Every new main loop creates fragmentation
3. **Horizontal Composition**: Plugins work across frameworks via contracts
4. **Framework Diversity**: Each framework optimizes for different use cases

**Consequences**:

- ✅ Runtime works with any framework (LangChain, AutoGen, LangGraph, llamaindex)
- ✅ Developers keep familiar framework APIs
- ❌ Must maintain integration code for each framework
- ❌ Framework-specific quirks leak into runtime (e.g., LangGraph state immutability)

**Implementation**: See [architecture-instrumentation.md](architecture-instrumentation.md) Section 1.

---

## Main Loop Decisions

### ADR-002: Provide Default Loop for Framework-Free Development

**Decision**: Offer `SimpleAgentLoop` as default main loop for users who don't want framework dependencies.

**Context**:

- Question: "We need a default main loop when we don't want any plugin with a main loop. No dep to those big frameworks. Do we have a default one?"
- Answer: Yes, now we do ([simple_loop.py](../src/mas/runtime/plugins/mainloop_simple.py)).
**Rationale**:

1. **Educational Use**: Newcomers shouldn't need to learn LangChain/AutoGen first
2. **Controlled Environments**: Production systems may ban external dependencies
3. **Explicit State Machines**: Simple loop makes Mealy machine visible (unlike framework abstractions)
4. **No Dependency Bloat**: LangChain alone is 50+ dependencies

**Trade-offs**:

| Feature | SimpleAgentLoop | Framework (e.g., LangGraph) |
|---------|-----------------|----------------------------|
| **Dependencies** | 0 (stdlib + agent-runtime) | 50+ (framework ecosystem) |
| **State Visibility** | Explicit (Mealy machine) | Abstracted (graph nodes) |
| **Learning Curve** | Low (200 LOC) | High (complex abstractions) |
| **Use Cases** | Simple ReAct, education | Complex workflows, multi-agent |
| **Feature Richness** | Basic (reason, act, observe) | Advanced (streaming, checkpoints, graphs) |

**When to Use**:

- ✅ **Simple Loop**: Educational projects, single-agent reasoning, controlled environments
- ✅ **LangGraph**: Complex workflows, state machines, streaming
- ✅ **AutoGen**: Multi-agent conversations, group chat
- ✅ **A2A SDK**: Agent coordination, task queues, event-driven systems

**Implementation**: `agent-runtime/src/mas/runtime/simple_loop.py` (440 LOC)

---

## A2A SDK vs Simple Loop

### ADR-003: A2A SDK Provides Coordination, Not Just Main Loop

**Decision**: A2A SDK is NOT "just a main loop" — it's a **coordination layer** for multi-agent systems.

**Question**: "What is the interest of a production grade main loop in A2A vs our simple one?"

**Answer**: A2A SDK provides 5 capabilities beyond a main loop:

#### 1. Main Loop (AgentExecutor)

Basic ReAct-style execution with tool calling.

#### 2. Agent-to-Agent Communication

- **Protocol**: SLIM (Structured LLM-Interaction Messaging)
- **Transport**: HTTP/SSE, gRPC, in-memory
- **Example**:

  ```python
  from a2a import A2AClient
  
  client = A2AClient()
  response = await client.send_task(
      target_agent="travel-agent",
      task={"destination": "Paris", "dates": "2026-03"}
  )
  ```

#### 3. Event System

- **Components**: EventQueue, TaskUpdater, EventListener
- **Purpose**: Decoupled communication between agents
- **Example**:

  ```python
  queue = EventQueue()
  queue.publish(AgentEvent(type="task_completed", data={...}))
  
  listener = EventListener(queue)
  listener.on("task_completed", handler_fn)
  ```

#### 4. Task Lifecycle Management

- **States**: PENDING → RUNNING → COMPLETED | FAILED
- **Tracking**: Task IDs, parent-child relationships, provenance
- **API**:

  ```python
  task_id = executor.start_task(task_def)
  status = executor.get_task_status(task_id)
  result = await executor.wait_for_completion(task_id)
  ```

#### 5. Capability Registration & Discovery

- **Registry**: Agents register capabilities (e.g., "search", "book_flight")
- **Discovery**: Other agents query available capabilities
- **Example**:

  ```python
  executor.register_capability("search", search_tool)
  agents = client.discover_agents_with_capability("search")
  ```

**Comparison**:

| Feature | SimpleAgentLoop | A2A SDK |
|---------|-----------------|---------|
| **Main Loop** | ✅ Basic ReAct | ✅ Production ReAct |
| **Multi-Agent Comm** | ❌ None | ✅ SLIM protocol |
| **Event System** | ❌ None | ✅ EventQueue |
| **Task Lifecycle** | ❌ None | ✅ Full tracking |
| **Capability Discovery** | ❌ None | ✅ Registry |
| **Streaming** | ❌ None | ✅ SSE support |
| **Dependencies** | 0 | ~20 (but focused) |

**When to Use A2A**:

- ✅ Multi-agent systems (>2 agents)
- ✅ Agent-to-agent delegation
- ✅ Distributed deployments (agents on different servers)
- ✅ Task queues with priorities
- ❌ Single-agent, simple ReAct (use SimpleAgentLoop instead)

**Implementation**: A2A SDK is used in `aether-agents` (see `aether-agents/aether-agents-test-executor/workflow.py`).

---

## Component Decomposition Table

### ADR-004: Decompose Frameworks into Reusable Components

**Decision**: Instead of requiring full frameworks, extract and reuse individual components as plugins.

**Question**: "We are splitting big frameworks into individual composable components. Give the example of llamaindex tool call."

**Table**: Framework → Component Mapping

| Framework | Original Component | Extracted Plugin | Purpose |
|-----------|-------------------|------------------|---------|
| **LlamaIndex** | `FunctionTool`, `BaseTool` | `LlamaIndexToolPlugin` | Tool infrastructure (schemas, execution) |
| **LlamaIndex** | `BasicMCPClient`, `McpToolSpec` | `LlamaIndexToolPlugin` (MCP mode) | MCP tool integration |
| **LangChain** | `AgentExecutor` | ❌ Not extracted (used via wrapper) | Main loop (too coupled) |
| **LangChain** | `BaseTool` | ✅ Can extract (similar to LlamaIndex) | Tool definition |
| **LangGraph** | `StateGraph` | ❌ Not extracted (used via wrapper) | State machine |
| **AutoGen** | `ConversableAgent` | ❌ Not extracted (used via wrapper) | Multi-agent conversation |
| **A2A SDK** | `AgentExecutor` | ❌ Used directly (coordination > main loop) | Main loop + coordination |
| **A2A SDK** | `EventQueue` | ✅ Could extract | Event system |
| **A2A SDK** | `A2AClient` | ✅ Used as plugin | Agent-to-agent comm |

**Example: LlamaIndex Tool Calling**

**Why LlamaIndex for Tools?**

1. **Battle-tested schemas**: Pydantic models for tool definitions
2. **MCP support**: Native integration with Model Context Protocol
3. **OpenAPI generation**: Automatic spec generation from Python functions
4. **Rich ecosystem**: 100+ pre-built tool connectors

**How We Use It**:

```python
# In aether-agents workflow.py:
from llama_index.core.tools import FunctionTool
from a2a.server.agent_execution import AgentExecutor

# Define tool using LlamaIndex
def search_web(query: str) -> str:
    """Search the web."""
    return f"Results for: {query}"

tool = FunctionTool.from_defaults(
    fn=search_web,
    name="search",
    description="Search the web for information"
)

# Use with A2A SDK main loop
executor = AgentExecutor(tools=[tool])
result = await executor.execute(task)
```

**Governance Integration** (`LlamaIndexToolPlugin`):

```python
# agent-runtime/src/mas/runtime/llamaindex_tools_plugin.py

from llama_index.core.tools import BaseTool

class LlamaIndexToolPlugin:
    """Bridge LlamaIndex tools with agent-runtime governance."""
    
    def __init__(self, allowlist: List[str] = None):
        self.tools: Dict[str, BaseTool] = {}
        self.allowlist = allowlist or []
    
    def add_tool(self, tool: BaseTool):
        """Register LlamaIndex tool."""
        self.tools[tool.metadata.name] = tool
    
    def pre_tool_call(self, tool_name: str, arguments: dict, context: Any) -> dict:
        """Tool Contract: Authorization."""
        # Governance: Check allowlist
        if self.allowlist and tool_name not in self.allowlist:
            raise RuntimeError(f"Tool '{tool_name}' not in allowlist")
        
        return arguments  # Pass through
    
    def call_tool(self, tool_name: str, arguments: dict) -> Any:
        """Execute tool with governance."""
        # Pre-hook (authorization)
        self.pre_tool_call(tool_name, arguments, None)
        
        # Execute LlamaIndex tool
        tool = self.tools[tool_name]
        result = tool(**arguments)
        
        # Post-hook (audit)
        self.post_tool_call(tool_name, result, None)
        
        return result
    
    def post_tool_call(self, tool_name: str, result: Any, context: Any) -> Any:
        """Tool Contract: Audit."""
        # Log to audit trail
        print(f"[AUDIT] Tool '{tool_name}' executed, result: {result}")
        return result
```

**Why This Matters**:

- ✅ Reuse LlamaIndex's tool infrastructure (don't reinvent)
- ✅ Add governance layer (authorization, audit) via contracts
- ✅ Works with both native Python tools AND MCP remote tools
- ✅ Unified governance regardless of tool source

**Why Not Extract Main Loops?**

Main loops (AgentExecutor in LangChain/A2A, StateGraph in LangGraph) are:

- Too coupled to their frameworks (tight integration with callbacks, state, etc.)
- Not easily decomposable without losing core functionality
- Not worth the extraction cost vs wrapping via RuntimeWrapper

**When to Extract**:

- ✅ **Tools**: Reusable across frameworks (LlamaIndex, LangChain BaseTool)
- ✅ **Communication**: A2AClient (agent-to-agent messaging)
- ✅ **Events**: EventQueue (pub/sub system)
- ❌ **Main Loops**: Too coupled (wrap instead)
- ❌ **State Machines**: Framework-specific (LangGraph nodes, AutoGen agents)

---

## Mealy Machine Usage

### ADR-005: Explicit Mealy Machine for Validation, Implicit for Execution

**Decision**: Mealy machine exists in TWO forms:

1. **Explicit** ([mealy_machine.py](../src/mas/runtime/core/mealy_machine.py)): For validation, verification, CI/CD
2. **Implicit** (runtime behavior): For execution, embedded in framework loops
**Question**: "So the explicit mealy machine is only used in our base main loop? And we avoid it when using framework main loops that already have a state machine?"

**Answer**: Explicit Mealy machine serves THREE purposes:

#### 1. Trace Validation (CI/CD)

```python
from mas.runtime import create_standard_agent_machine

# Load execution trace from audit log
trace = load_trace("agent_execution.jsonl")

# Create reference machine
machine = create_standard_agent_machine()

# Validate trace matches expected transitions
assert machine.validate_trace(trace), "Invalid trace detected"
```

#### 2. Property Verification (Governance Proofs)

```python
# Verify: "All tool calls must pass through authorization"
assert machine.has_path_through(
    from_state=AgentState.IDLE,
    to_state=AgentState.ACTING,
    via_state=AgentState.AUTHORIZATION
), "Governance invariant violated"
```

#### 3. Explicit State Transitions (SimpleAgentLoop)

```python
# In SimpleAgentLoop.run():
context = self._transition(
    context,
    from_state=LoopState.REASONING,
    to_state=LoopState.ACTING,
    input=Input.LLM_RESPONSE
)
# Explicit transition makes states visible to plugins
```

**When Explicit Mealy Machine is Used**:

| Scenario | Usage | Purpose |
|----------|-------|---------|
| **SimpleAgentLoop** | ✅ Explicit transitions in code | Make states visible for governance |
| **Framework Wrappers** | ❌ Implicit (no explicit transitions) | Frameworks have own state abstractions |
| **CI/CD Validation** | ✅ Validate traces against machine | Ensure execution matches model |
| **Property Verification** | ✅ Prove governance properties | Formal verification of policies |
| **Paper/Academic** | ✅ Reference formal model | Document theoretical foundation |

**Why Frameworks Don't Use Explicit Mealy**:

1. **Already Have State Abstractions**:
   - LangGraph: Nodes + edges (graph-based state machine)
   - LangChain: Callback-based state (start, end, error)
   - AutoGen: Agent states (conversation, reply, terminate)

2. **Performance**:
   - Explicit state transitions add overhead
   - Frameworks optimize for throughput (not formal verification)

3. **Diversity**:
   - Each framework models state differently
   - Enforcing Mealy machine would break framework abstractions

**How Runtime Ensures Governance Without Explicit States**:

- **Plugins execute at boundaries** (tool_call, llm_call, task_step)
- **Contracts enforce invariants** (e.g., ToolContract ensures authorization)
- **Post-hoc validation** (validate trace against Mealy machine after execution)

**Example: LangGraph Integration (Implicit States)**

```python
# LangGraph app (no explicit Mealy transitions)
from langgraph.graph import StateGraph

workflow = StateGraph(AgentState)
workflow.add_node("agent", agent_node)
workflow.add_node("tools", tool_node)
workflow.add_edge("agent", "tools")  # Implicit state transition

# Runtime wraps nodes with plugins (no Mealy machine needed)
from mas.runtime import RuntimeWrapper

wrapped_workflow = RuntimeWrapper.wrap_langgraph(
    workflow,
    plugins=[GovernancePlugin(), AuditPlugin()]
)

# Plugins enforce contracts at node boundaries
# Post-execution: validate trace against Mealy machine
trace = get_execution_trace(wrapped_workflow)
machine = create_standard_agent_machine()
assert machine.validate_trace(trace)  # Validate after the fact
```

**Key Insight**: Explicit Mealy machine is for **verification**, not execution. Frameworks provide execution-optimized state machines; we validate against Mealy machine post-hoc.

---

## Registry & Core Architecture

### ADR-006: Registry is Core, Not a Plugin

**Decision**: `PluginRegistry` is part of the core runtime, NOT a plugin itself.

**Question**: "Why is the registry a plugin? I thought it was needed by the core."

**Answer**: Registry is core. Confusion may stem from class naming (`PluginRegistry` sounds like a plugin).

**Architecture Layers**:

```
┌─────────────────────────────────────────────┐
│  PLUGINS (Runtime Components)               │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐   │
│  │Governance│ │Audit     │ │RateLimit │   │
│  │Plugin    │ │Plugin    │ │Plugin    │   │
│  └──────────┘ └──────────┘ └──────────┘   │
├─────────────────────────────────────────────┤
│  CORE RUNTIME (Infrastructure)              │
│  ┌────────────────────────────────────────┐│
│  │ PluginRegistry                         ││
│  │ - execute_hooks("pre_tool_call")       ││
│  │ - Priority ordering                    ││
│  │ - Hook caching                         ││
│  └────────────────────────────────────────┘│
│  ┌────────────────────────────────────────┐│
│  │ BaseAgent                              ││
│  │ - agent_id, recorder, config           ││
│  └────────────────────────────────────────┘│
│  ┌────────────────────────────────────────┐│
│  │ EventRecorder                          ││
│  │ - emit(event) → JSONL                  ││
│  └────────────────────────────────────────┘│
└─────────────────────────────────────────────┘
```

**Core Components** (shipped with agent-runtime):

- `BaseAgent`: Minimal agent skeleton (agent_id, recorder)
- `PluginRegistry`: Hook orchestrator
- `EventRecorder`: JSONL event logger
- `Protocols`: Contract definitions (ToolContract, StateContract, etc.)

**Plugins** (optional, added by users):

- `GovernancePlugin`, `AuditPlugin`, `RateLimitPlugin`, etc.

**Why Registry is Core**:

1. **Required for Composition**: Plugins can't execute without registry
2. **Zero Runtime Cost**: Registry is a coordinator, not a behavior
3. **Foundation**: Plugins build on top of registry

**Analogy**: Registry is like a **plugin loader** in browsers (e.g., Chrome extension manager) — it's core infrastructure, not an extension itself.

---

### ADR-007: Contract Types vs Plugins

**Decision**: Separate **contract definitions** (types) from **plugin implementations** (behavior).

**Question**: "Similarly why are contract implementations as plugins? e.g. message contract types seems we are putting part of the core runtime as plugins."

**Clarification**:

| Concept | Location | Purpose | Example |
|---------|----------|---------|---------|
| **Contract Definition** | [protocols.py](../src/mas/runtime/protocols.py) | Interface (Protocol) | `MessageContract` (has `send_message` method) |
| **Contract Types** | [message_types.py](../src/mas/runtime/message_types.py) | Data structures | `Message`, `Response` classes |
| **Plugin Implementation** | `*_plugin.py` | Behavior | `GovernancePlugin` (implements ToolContract) |
**Example: Message Contract**

**NOT a Plugin**:

```python
# agent-runtime/src/mas/runtime/message_types.py
@dataclass
class Message:
    """Data structure (NOT a plugin)."""
    correlation_id: str
    schema_version: str
    content: Any
```

**Also NOT a Plugin**:

```python
# agent-runtime/src/mas/runtime/protocols.py
class MessageContract(Protocol):
    """Interface definition (NOT a plugin)."""
    def send_message(self, target: str, message: Message) -> Response:
        ...
```

**THIS is a Plugin**:

```python
# Some plugin that uses Message types
class AgentCoordinatorPlugin:
    """Plugin that coordinates agents (IMPLEMENTS MessageContract)."""
    
    def send_message(self, target: str, message: Message) -> Response:
        # Actual behavior (governance, routing, etc.)
        pass
```

**Why Separate**:

- ✅ **Types are reusable** across plugins (many plugins use `Message`)
- ✅ **Protocols define contracts** without tying to implementations
- ✅ **Core provides foundation** (types, protocols) for plugins to build on

**Core Provides**:

- Data structures (`Message`, `Response`, `ErrorResponse`)
- Interfaces (`MessageContract`, `ToolContract`, `StateContract`)
- Infrastructure (`PluginRegistry`, `EventRecorder`)

**Plugins Provide**:

- Behavior (authorization, audit, rate limiting)
- Implementations of contracts

---

## Decision Matrix

### Summary: When to Use What

| Requirement | Solution | Rationale |
|-------------|----------|-----------|
| **No framework deps** | `SimpleAgentLoop` | Educational, controlled environments |
| **Multi-agent coordination** | A2A SDK | Agent-to-agent comm, task queues |
| **Complex workflows** | LangGraph + RuntimeWrapper | State machines, streaming |
| **Tool infrastructure** | LlamaIndex + `LlamaIndexToolPlugin` | Battle-tested, MCP support |
| **Framework integration** | RuntimeWrapper (method 3) | Cleanest, most robust |
| **Trace validation** | Explicit Mealy  Machine | CI/CD, property verification |
| **Governance enforcement** | Plugins (ToolContract, ControlContract) | Authorization, audit, rate limits |
| **Default main loop** | `SimpleAgentLoop` or `AgentRuntime.run()` | Zero deps or production-ready |

---

## Related Documentation

- **[architecture-instrumentation.md](architecture-instrumentation.md)**: Framework integration (wrap vs replace)
- **[contracts-reference.md](contracts-reference.md)**: Complete contract inventory
- **[agent-runtime/src/mas/runtime/simple_loop.py](../agent-runtime/src/mas/runtime/simple_loop.py)**: Default main loop implementation
- **[agent-runtime/README.md](../agent-runtime/README.md)**: Plugin catalog, architecture overview

---

**Questions?** Consult paper Section 4 (Architecture) or open a GitHub issue.
