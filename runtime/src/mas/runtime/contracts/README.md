## Contract Interfaces for Agent Runtime

Start here if you want to understand the stable boundaries of the runtime.

This README contains historical detail, but the current package is broader than
the original 7-contract snapshot. The authoritative taxonomy lives in
`__init__.py` and groups contracts into:

- capability contracts
- orchestration contracts
- governance contracts

Quick navigation:

- `tool_contract.py` — external action boundary
- `prompt_contract.py` — prompt retrieval/build boundary
- `memory_contract.py` — state access boundary
- `message_contract.py` and `transport_contract.py` — inter-agent exchange
- `context_contract.py` — prompt context contribution
- `mainloop_contract.py` — execution topology boundary
- `budget_contract.py`, `sandbox_contract.py`, `tbac_contract.py` — governance

This directory contains **7 contract interfaces** for HIGH-LEVEL agent plugins:

✅ **3 Proven Contracts** (used by MCPPlugin): Tool, Prompt, Memory
🔧 **4 Prototype Contracts** (working implementations with limitations): Message, Recorder, Control, SharedContext

### Architecture Overview

```
interfaces/                        ← Contract abstractions (this folder)
├── tool_contract.py              - Tool execution (external APIs) ✅ PROVEN
├── prompt_contract.py            - Prompt fetching (templates) ✅ PROVEN
├── memory_contract.py            - Memory read/write (state) ✅ PROVEN
├── message_contract.py           - Inter-agent communication ✅ RESTORED
├── recorder_contract.py          - Observability/telemetry ✅ RESTORED
├── control_contract.py           - Execution flow control ✅ RESTORED
└── shared_context_contract.py    - Multi-agent coordination ✅ RESTORED

plugins/                           ← Plugin implementations
├── mcp_plugin.py                 - HIGH-LEVEL: implements Tool/Prompt/Memory contracts ✅
├── a2a_plugin.py                 - PROTOCOL: implements MessageContract + rich SLIM ✅
├── observability_plugin.py       - LOW-LEVEL: injects RecorderContract ✅
├── control_plugin.py             - PLUGIN: implements ControlContract ✅
└── ... (24+ plugins total)
```

---

## The 7 Contracts (Two-Level Architecture)

### Architecture Philosophy: SIMPLE + RICH Coexist

**Most plugins need TWO levels of abstraction:**

1. **SIMPLE contract** for 90% use cases (send_message, emit, pause)
2. **RICH protocol** for power users (priorities, queues, async handlers)

**Examples:**

- MessageContract (simple) vs A2A/SLIM (rich with queues, priorities, 7 msg types)
- RecorderContract (simple) vs ObservabilityPlugin (rich with OTel spans, sampling)
- ControlContract (simple) vs ExecutionControlProtocol (rich with state inspection)

**Both coexist in the same plugin** (not mutually exclusive).

---

## Proven Contracts (Used by MCPPlugin)

### 1. **ToolContract** - External tool execution

**THE primary governance boundary** where authorization, rate limiting, and cost controls operate.

```python
class ToolContract(BasePlugin):
    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute external tool with governance hooks."""
    
    def list_tools(self) -> List[Dict[str, Any]]:
        """List available tools."""
```

**Hook Flow:**

```
pre_tool_call → call_tool() → post_tool_call
     ↓              ↓              ↓
  authorize    execute tool   audit log
```

**Guarantees:**

- Every call has `tool_call_id` + structured result
- Authorization checked BEFORE execution
- Idempotency markers for retry safety

**Implementations:**

- ✅ MCPPlugin (Model Context Protocol)
- 🔜 LangChainToolsPlugin, LlamaIndexToolsPlugin

---

### 2. **PromptContract** - Prompt template fetching

Fetching parameterized prompt templates from registries.

```python
class PromptContract(BasePlugin):
    def fetch_prompt(self, params: Dict[str, Any]) -> str:
        """Fetch prompt template with parameters."""
```

**Hook Flow:**

```
pre_prompt_build → fetch_prompt() → post_prompt_build
       ↓                ↓                  ↓
  validate params   get template   inject context
```

**Guarantees:**

- Template validation before parameterization
- Post-processing for context injection

**Implementations:**

- ✅ MCPPlugin (MCP prompt registry)
- 🔜 FilePromptProvider, TemplatePromptProvider

---

### 3. **MemoryContract** - Memory read/write operations

Managing agent memory with provenance and hooks.

```python
class MemoryContract(BasePlugin):
    def read_memory(self, memory_type: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """Read from memory with access control."""
    
    def write_memory(self, memory_type: str, data: Dict[str, Any]) -> None:
        """Write to memory with provenance tracking."""
```

**Hook Flow:**

```
pre_memory_store → write_memory() → post_memory_store
      ↓                 ↓                  ↓
  check quota     persist data      replicate
```

**Guarantees:**

- Every write has provenance (who, what, when)
- Quota enforcement BEFORE writes
- Replication/notifications AFTER writes

**Implementations:**

- ✅ MCPPlugin (MCP memory protocol)
- 🔜 RedisMemoryPlugin, PostgresMemoryPlugin

---

## Restored Contracts (Convergence Refactor)

### 4. **MessageContract** - Inter-agent communication (SIMPLE interface)

**TWO LEVELS: MessageContract (simple) + A2A/SLIM (rich)**

A2APlugin implements **BOTH** interfaces:

- MessageContract.send_message() for 90% use cases (intent + payload)
- send_slim_message() for power users (priorities, queues, 7 msg types)

```python
class MessageContract(ABC):
    def send_message(self, target_agent_id: str, message: Dict[str, Any]) -> Dict[str, Any]:
        """SIMPLE message sending (intent + payload)."""
    
    def receive_message(self, message: Dict[str, Any]) -> None:
        """SIMPLE message receiving."""
```

**Hook Flow:**

```
pre_agent_communication → send_message() → post_agent_communication
          ↓                      ↓                     ↓
   validate intent          send via A2A         audit log
```

**Guarantees:**

- Correlation ID for distributed tracing
- Intent type + schema version for validation
- Hook points for audit, rate limiting, error handling

**Implementations:**

- ✅ A2APlugin (implements MessageContract + rich SLIM protocol)
- 🔜 HTTPMessagePlugin, gRPCMessagePlugin

**See:** `plugins/a2a_plugin.py` for the two-level implementation.

---

### 5. **RecorderContract** - Observability/telemetry (SIMPLE interface)

**TWO PARTS: RecorderContract (backend interface) + observability plugins (hook semantics)**

The boundary is:

- RecorderContract defines how a backend receives structured events
- observability plugins decide which lifecycle events or spans to emit
- support utilities expose stable imports for reusable recorder and middleware types

```python
class RecorderContract(ABC):
    def emit(self, event: Dict[str, Any]) -> None:
        """Emit telemetry event."""
    
    def flush(self) -> None:
        """Flush buffered events."""
    
    def close(self) -> None:
        """Close recorder, release resources."""
```

**Pattern: Injection + Interface (coexist)**

```python
# EventRecorder implements RecorderContract
recorder = EventRecorder()  # implements RecorderContract

# ObservabilityPlugin injects recorder
obs_plugin = ObservabilityPlugin(recorder=recorder)
```

**Guarantees:**

- Every event has `kind` and `timestamp`
- Call-tree style backends may add `call_id` and `parent_call_id`
- Span-oriented backends may add `trace_id` and `span_id`
- Flush before process exit
- Context manager support (with recorder: ...)

**Implementations:**

- ✅ EventRecorder (JSONL file, implements RecorderContract)
- ✅ ObservabilityPlugin (JSONL lifecycle events via hooks)
- ✅ MasOtelPlugin (OpenTelemetry spans via hooks or wrapper instrumentation)
- 🔜 CloudWatchRecorder, DatadogRecorder

**See:** `observability/recorder.py` for EventRecorder implementing RecorderContract.

---

### 6. **ControlContract** - Execution flow control (SIMPLE interface)

**TWO LEVELS: ControlContract (pluggable) + ExecutionControlProtocol (internal)**

ControlContract enables **swappable control planes** (Redis, HTTP, K8s):

- DefaultControlPlugin wraps ExecutionControlProtocol (file-based)
- RedisControlPlugin for distributed control (pause all agents via Redis)
- HTTPControlPlugin for remote control via REST API

```python
class ControlContract(ABC):
    def pause(self, reason: Optional[str] = None, agent_id: Optional[str] = None) -> None:
        """Pause execution."""
    
    def resume(self, agent_id: Optional[str] = None) -> None:
        """Resume paused execution."""
    
    def abort(self, reason: Optional[str] = None, agent_id: Optional[str] = None) -> None:
        """Abort execution (non-recoverable)."""
    
    def checkpoint(self, label: Optional[str] = None) -> Dict[str, Any]:
        """Create execution checkpoint."""
    
    def restore_checkpoint(self, checkpoint_id: str) -> None:
        """Restore to previous checkpoint."""
```

**Coexistence with ExecutionControlProtocol:**

```python
# INTERNAL: workflow_agent uses ExecutionControlProtocol directly
agent = WorkflowAgent(control_protocol=FileBasedControlPlane())

# EXTERNAL: Distributed systems use ControlContract plugins
redis_control = RedisControlPlugin(redis_url="redis://localhost")
redis_control.pause_all_agents(reason="Emergency stop")
```

**Guarantees:**

- Pause at explicit boundaries (tool calls, LLM calls)
- Abort reason logged to audit trail
- Checkpoint includes full agent state (step_index, history, variables)

**Implementations:**

- ✅ DefaultControlPlugin (wraps FileBasedControlPlane)
- 🔜 RedisControlPlugin, HTTPControlPlugin, K8sControlPlugin

**See:** `plugins/control_plugin.py` for DefaultControlPlugin.

---

### 7. **SharedContextContract** - Multi-agent coordination (SIMPLE interface)

**NOT AgentState** (single-agent session state).  
**IS SharedContext** (multi-agent coordination).

Enables distributed coordination patterns:

- Blackboard (shared workspace)
- Resource locking (distributed mutex)
- Pub/sub (watch for changes)

```python
class SharedContextContract(ABC):
    def get(self, key: str, default: Any = None) -> Any:
        """Read from shared context."""
    
    def set(self, key: str, value: Any, ttl: Optional[int] = None) -> None:
        """Write to shared context (notifies watchers)."""
    
    def watch(self, key: str, callback: Callable[[Any], None]) -> str:
        """Watch for changes (pub/sub)."""
    
    def acquire_lock(self, key: str, timeout: Optional[float] = None) -> bool:
        """Acquire distributed lock."""
    
    def list_keys(self, prefix: Optional[str] = None) -> List[str]:
        """List all keys."""
```

**Comparison with Other State Mechanisms:**

| Mechanism        | Scope        | Persistence | Use Case                    |
|------------------|--------------|-------------|-----------------------------|
| AgentState       | Single agent | Ephemeral   | ReAct loop state (step_index, history) |
| MemoryPlugin     | Single agent | Persistent  | Long-term memory (semantic, episodic) |
| SharedContext    | Multi-agent  | Persistent  | Coordination, blackboard, locks |
| MessageContract  | Multi-agent  | Ephemeral   | Request/response between agents |

**Guarantees:**

- Key/value store with TTL support
- Pub/sub notifications on set()
- Distributed locking for critical sections

**Implementations:**

- ✅ LocalSharedContext (in-memory dict, single process)
- 🔜 RedisSharedContext, PostgresSharedContext

**See:** `interfaces/shared_context_contract.py` for LocalSharedContext.

**See:** `legacy/workflow_agent.py` for AgentState management.

---

## Known Limitations (Prototype Contracts)

The 4 prototype contracts have **working implementations** but with documented limitations:

### MessageContract

- ✅ **Async interface** working (no asyncio.run() bug)
- ⚠️ **A2APlugin doesn't implement it** - SLIM signature conflicts with MessageContract
- ✅ **Mock implementation tested** (see test_contracts.py)
- 🔧 **Workaround**: Create adapter wrapper or use A2APlugin SLIM methods directly

### RecorderContract

- ✅ **EventRecorder implements it fully** (emit, flush, close, context manager)
- ✅ **Tests passing** (emit, flush, close, context manager)
- ✅ **Production-ready**

### ControlContract  

- ✅ **Pause/resume/abort working** (file-based signals)
- ⚠️ **Checkpoint/restore = metadata only** (no AgentState capture/restoration)
- 🔧 **Requires**: legacy/workflow_agent.py integration to serialize/deserialize full AgentState
- ✅ **Tests passing** (pause, resume, abort, checkpoint validation)

### SharedContextContract

- ✅ **LocalSharedContext fully implemented** (TTL, watchers, locks, timeouts)
- ✅ **Tests passing** (get/set, TTL expiry, pub/sub, locks with timeout)
- ✅ **Production-ready for single-process**
- ⚠️ **Not distributed** yet (RedisSharedContext, PostgresSharedContext future work)

**Summary**: 2/4 production-ready (Recorder, SharedContext), 2/4 needing enhancements (Message, Control).

---

## Hook-Based Architecture

**All contracts use hooks exclusively:**

```python
# Tool execution flow
pre_tool_call hook → call_tool() → post_tool_call hook

# Prompt fetching flow  
pre_prompt_build hook → fetch_prompt() → post_prompt_build hook

# Memory write flow
pre_memory_store hook → write_memory() → post_memory_store hook
```

**Governance operates via hooks:**

- `pre_tool_call`: Authorization, allowlists, rate limiting
- `post_tool_call`: Result filtering, audit logging, quality scoring
- `pre_memory_store`: Quotas, access control, versioning
- `post_memory_store`: Replication, event notifications

---

## Plugin Types

### HIGH-LEVEL Plugins (implement contract interfaces)

Use semantic abstractions for protocol-agnostic operations.

**Example: MCPPlugin**

```python
from mas.runtime.mcp import MockMCPClient
from mas.runtime.plugins.mcp_plugin import MCPPlugin

# Create MCP plugin (high-level)
mcp_client = MockMCPClient()
mcp_plugin = MCPPlugin(mcp_client)

# ONE plugin implements 3 contracts
assert isinstance(mcp_plugin, ToolContract)
assert isinstance(mcp_plugin, PromptContract)
assert isinstance(mcp_plugin, MemoryContract)

# Use via contract interfaces
tools = mcp_plugin.list_tools()
prompt = mcp_plugin.fetch_prompt({"id": "greeting"})
memory = mcp_plugin.read_memory("episodic", {"limit": 10})
```

**Why HIGH-LEVEL?**

- Use semantic abstractions (Tool, Prompt, Memory)
- Reduce code duplication via interface reuse
- Clear separation: protocol implementation vs governance

**Examples:**

- ✅ `MCPPlugin`: MCP protocol (tools + prompts + memory)
- 🔜 `LangChainToolsPlugin`: LangChain tool integration
- 🔜 `LlamaIndexToolsPlugin`: LlamaIndex tool integration

---

### LOW-LEVEL Plugins (use hooks directly)

Implement cross-cutting concerns at boundary interception points.

**Example: ObservabilityPlugin**

```python
from mas.runtime.observability import EventRecorder
from mas.runtime.plugins.observability_plugin import ObservabilityPlugin

# Create observability plugin (low-level)
recorder = EventRecorder(output_path="trace.jsonl")
obs_plugin = ObservabilityPlugin(recorder)

# Hooks implemented directly (not via contract)
def on_pre_tool_call(self, context):
    self.recorder.emit({"event": "tool_call_start", ...})

def on_post_tool_call(self, context):
    self.recorder.emit({"event": "tool_call_end", ...})

# ... and 13 other hooks
```

**Why LOW-LEVEL?**

- Cross-cutting concerns (tracing, audit, fault isolation)
- Operate at boundary interception points
- Need access to ALL hooks, not just one contract

**Examples:**

- ✅ `ObservabilityPlugin`: Records all hook executions
- ✅ `OTelMASPlugin`: OpenTelemetry trace integration
- ✅ `CircuitBreakerPlugin`: Fault isolation
- ✅ `GuardrailPlugin`: Content filtering

---

### PROTOCOL-SPECIFIC Plugins (neither HIGH nor LOW)

Implement rich, domain-specific protocols that don't fit generic contracts.

**Example: A2APlugin**

```python
from mas.runtime.plugins.a2a_plugin import A2APlugin, MessageType, MessagePriority

# Create A2A plugin (protocol-specific)
a2a_plugin = A2APlugin(agent_id="agent_L1")

# Rich SLIM protocol (7 msg types, priorities, pub/sub)
a2a_plugin.send_message(
    target_id="agent_L2",
    content={"task": "analyze_data"},
    msg_type=MessageType.REQUEST,
    priority=MessagePriority.HIGH
)

# Async handler registration
a2a_plugin.register_handler(MessageType.RESPONSE, handle_response)
```

**Why PROTOCOL-SPECIFIC?**

- Protocol semantics too rich for generic contract
- Domain-specific features (queues, priorities, handlers)
- Protocol evolution controlled by protocol spec, not contract

**Examples:**

- ✅ `A2APlugin`: SLIM protocol (Agent-to-Agent messaging)
- ✅ Future: GraphQL agents, gRPC agents, WebSocket agents

---

## Contract Guarantees

Each contract provides **testable invariants**:

| Contract | Invariant Example | Hook/Boundary |
|----------|------------------|---------------|
| **Tool** | Every call has `tool_call_id` + result | pre/post_tool_call |
| **Prompt** | Template validated before parameters injected | pre/post_prompt_build |
| **Memory** | Every write has provenance (who, what, when) | pre/post_memory_store |

---

## Hook Basis

The **Hook Basis H** is the minimal set of interceptors required to guarantee
that no state transition or external effect can occur without validation:

- **Input Guard**: `pre_execution` (normalize/validate incoming observations)
- **Action Guard**: `pre_tool_call`, `pre_agent_communication` (governance checkpoint)
- **Result Guard**: `post_tool_call`, `post_llm_call` (post-process outputs)
- **State Access**: `pre_memory_store`, `post_memory_store` (provenance, consistency)
- **Control**: `pre_execution` (pause/resume/abort at explicit boundaries)

**Analogy to OS Syscalls:**

- Linux has 300+ syscalls for resource management
- Agent Runtime has ~15 hooks for governance
- Both provide minimal interface between user code and system policies

**Analogy to eBPF:**

- eBPF attaches to kernel tracepoints (syscall entry, network packet)
- Plugins attach to contract hooks (tool call, memory write)
- Both guarantee safety (termination, memory) and observability (traceable)

---

## Migration Guide

**If you're creating a new plugin:**

### 1. Is it a tool/prompt/memory provider?

→ **HIGH-LEVEL**: Implement `ToolContract`, `PromptContract`, or `MemoryContract`

**Examples:**

- LangChain tools → `ToolContract`
- File-based prompts → `PromptContract`
- Redis memory → `MemoryContract`

### 2. Is it a rich, domain-specific protocol?

→ **PROTOCOL-SPECIFIC**: Implement directly (like `A2APlugin`)

**Examples:**

- GraphQL agents → Direct implementation with protocol-specific features
- gRPC agents → Direct implementation with streaming, headers
- WebSocket agents → Direct implementation with real-time bidirectional

### 3. Is it cross-cutting (tracing, audit, rate limiting)?

→ **LOW-LEVEL**: Implement hooks directly

**Examples:**

- Tracing → `on_pre_tool_call`, `on_post_tool_call`
- Rate limiting → `on_pre_tool_call` with quota checks
- Circuit breaker → `on_post_tool_call` with error tracking

---

## References

- **Paper**: CAIS 2026 "Contract-Driven Agent Runtime"
- **Section 4**: "Proposed Solution: Contracted Interfaces"
- **Section 5**: "Hook Basis"
- **Code**: `paper-agent-runtime-cais26/code/` for reference implementation
- **Docs**: `docs/runtime-architecture.md` for detailed architecture

---

## Architectural Philosophy

**Contracts are a TOOL, not a DOGMA.**

✅ Use contracts when they add value (Tool/Prompt/Memory)  
❌ Don't force contracts when protocol-specific abstractions work better (A2A/SLIM)  
⚠️ Recognize when existing patterns suffice (ExecutionControlProtocol, injection)

**The goal:** Reusable abstractions where they help, protocol-specific implementations where they're needed.

### Architecture Overview

```
interfaces/              ← Contract abstractions (this folder)
├── tool_contract.py     - Tool execution (external APIs)
├── prompt_contract.py   - Prompt fetching (templates)
├── memory_contract.py   - Memory read/write (state)
├── message_contract.py  - Inter-agent communication
├── state_contract.py    - Shared context management
├── control_contract.py  - Execution flow control
└── recorder_contract.py - Observability & tracing

plugins/                 ← Plugin implementations
├── mcp_plugin.py        - HIGH-LEVEL: implements Tool/Prompt/Memory contracts
├── llamaindex_tools_plugin.py - HIGH-LEVEL: implements ToolContract
├── observability_plugin.py - LOW-LEVEL: uses hooks directly
└── ... (24 plugins total)
```

### The 5 Core Contracts (Paper Section 4)

1. **Message Contract** - Inter-agent communication
   - Intent type, schema version, correlation ID, error taxonomy
   - Enables distributed tracing across agent chains (A→B→C)

2. **Tool Contract** - External tool execution (PRIMARY governance boundary)
   - Uniform invocation schema, idempotency markers, structured results
   - Where authorization, rate limiting, cost controls operate

3. **State Contract** - Shared context management
   - Read/write semantics with provenance (who, what, when)
   - Conflict resolution for concurrent access

4. **Control Contract** - Execution flow control
   - Pause/resume/abort at explicit boundaries (never mid-computation)
   - Checkpoint for crash recovery, deterministic replay

5. **Recorder Contract** - Observability and tracing
    - structured lifecycle events emitted by observability plugins
    - recorder backends may model call trees, spans, or both

### Additional Interfaces (High-Level Abstractions)

- **PromptContract** - Prompt template fetching (not explicit in paper's 5)
- **MemoryContract** - Memory operations (part of StateContract in paper)

These additional interfaces maintain architectural consistency while
providing clearer separation of concerns for implementation.

### Hook-Based Architecture

**All contracts use hooks exclusively:**

```python
# Tool execution flow
pre_tool_call hook → call_tool() → post_tool_call hook

# Prompt fetching flow  
pre_prompt_build hook →fetch_prompt() → post_prompt_build hook

# Memory write flow
pre_memory_store hook → write_memory() → post_memory_store hook
```

**Governance operates via hooks:**

- `pre_tool_call`: Authorization, allowlists, rate limiting
- `post_tool_call`: Result filtering, audit logging, quality scoring
- `pre_memory_store`: Quotas, access control, versioning
- `post_memory_store`: Replication, event notifications

### Plugin Types

**HIGH-LEVEL Plugins** (implement contract interfaces):

- `MCPPlugin`: Implements ToolContract + PromptContract + MemoryContract
- `LlamaIndexToolsPlugin`: Implements ToolContract
- Future: `LocalToolProvider`, `FilePromptProvider`, `RedisMemoryProvider

`

**Why HIGH-LEVEL?**

- Use semantic abstractions (Tool, Prompt, Memory)
- Reduce code duplication via interface reuse
- Clear separation: protocol implementation vs governance

**LOW-LEVEL Plugins** (use hooks directly):

- `ObservabilityPlugin`: Records all hook executions
- `OTelMASPlugin`: OpenTelemetry trace integration
- `CircuitBreakerPlugin`: Fault isolation
- `GuardrailPlugin`: Content filtering

**Why LOW-LEVEL?**

- Cross-cutting concerns (tracing, audit, fault isolation)
- Operate at boundary interception points
- Need access to ALL hooks, not just one contract

### Example: MCP as HIGH-LEVEL Plugin

MCP (Model Context Protocol) is **one protocol** serving **multiple capabilities**.

```python
from mas.runtime.mcp import MockMCPClient
from mas.runtime.plugins.mcp_plugin import MCPPlugin

# Create MCP plugin (high-level)
mcp_client = MockMCPClient()
mcp_plugin = MCPPlugin(mcp_client)

# ONE plugin implements 3 contracts
assert isinstance(mcp_plugin, ToolContract)
assert isinstance(mcp_plugin, PromptContract)
assert isinstance(mcp_plugin, MemoryContract)

# Use via contract interfaces
tools = mcp_plugin.list_tools()
prompt = mcp_plugin.fetch_prompt({"id": "greeting"})
memory = mcp_plugin.read_memory("episodic", {"limit": 10})
```

### Example: Observability as LOW-LEVEL Plugin

Observability records **all hooks**, not just one contract.

```python
from mas.runtime.observability import EventRecorder
from mas.runtime.plugins.observability_plugin import ObservabilityPlugin

# Create observability plugin (low-level)
recorder = EventRecorder(output_path="trace.jsonl")
obs_plugin = ObservabilityPlugin(recorder)

# Hooks implemented directly (not via contract)
def pre_tool_call(self, context):
    self.recorder.emit({"event": "tool_call_start", ...})

def post_tool_call(self, context):
    self.recorder.emit({"event": "tool_call_end", ...})

def pre_memory_store(self, context):
    self.recorder.emit({"event": "memory_write_start", ...})

# ... and 13 other hooks
```

### Contract Guarantees (Paper Table 2)

Each contract provides **testable invariants** (syntactic / trace-level):

| Contract | Invariant Example | Hook/Boundary |
|----------|------------------|---------------|
| Tool | Every tool call has `tool_call_id` + result | pre/post_tool_call |
| Message | Every message has `correlation_id` + `schema_version` | pre/post_agent_communication |
| State | Every write has `created_by` + `created_at` provenance | pre/post_memory_store |
| Control | Pause/abort only at pre_execution (never mid-computation) | pre_execution |
| Recorder | Every hook execution emits `hook_start` + `hook_error` on exception | Registry + Recorder |

### Hook Basis (Paper Section 5)

The **Hook Basis H** is the minimal set of interceptors required to guarantee
that no state transition or external effect can occur without validation:

- **Input Guard**: `pre_execution` (normalize/validate incoming observations)
- **Action Guard**: `pre_tool_call`, `pre_agent_communication` (governance checkpoint)
- **Result Guard**: `post_tool_call`, `post_llm_call` (post-process outputs)
- **State Access**: `pre_memory_store`, `post_memory_store` (provenance, consistency)
- **Control**: `pre_execution` (pause/resume/abort at explicit boundaries)

**Analogy to OS Syscalls:**

- Linux has 300+ syscalls for resource management
- Agent Runtime has ~15 hooks for governance
- Both provide minimal interface between user code and system policies

**Analogy to eBPF:**

- eBPF attaches to kernel tracepoints (syscall entry, network packet)
- Plugins attach to contract hooks (tool call, memory write)
- Both guarantee safety (termination, memory) and observability (traceable)

### References

- **Paper**: CAIS 2026 "Contract-Driven Agent Runtime"
- **Section 4**: "Proposed Solution: Contracted Interfaces"
- **Section 5**: "Hook Basis"
- **Table 2**: "Contract Invariants and Boundaries"
- **Code**: `paper-agent-runtime-cais26/code/` for reference implementation
- **Docs**: `docs/runtime-architecture.md` for detailed architecture

### Migration Guide

**If you're creating a new plugin:**

1. **Is it a protocol/capability serving tools/prompts/memory?**
   → HIGH-LEVEL: Implement ToolContract, PromptContract, or MemoryContract

2. **Is it cross-cutting (tracing, audit, rate limiting)?**
   → LOW-LEVEL: Implement hooks directly (pre_tool_call, post_tool_call, etc.)

**If you're migrating existing code:**

```python
# Before: Direct MCP client usage
result = self.mcp.call_tool(self.agent_id, "calculator", {"op": "add"})

# After: Via contract interface
tool_provider = self.registry.get_plugin("tool_provider")
result = tool_provider.call_tool("calculator", {"op": "add"})
```

**Backward compatibility preserved:**

- `self.mcp` still exists in AgentRuntime for gradual migration
- `self.tool_provider`, `self.prompt_provider`, `self.memory_provider` aliases created
- All point to same `MCPPlugin` instance

### Testing

Run contract tests:

```bash
uv run pytest tests/test_mcp_provider_plugins.py -v
```

All 14 tests validate:

- Base contract abstractions (NotImplementedError)
- MCP plugin implementation (all 3 contracts)
- Architecture principles (single plugin, multiple interfaces)
