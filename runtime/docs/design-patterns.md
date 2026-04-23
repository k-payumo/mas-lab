# Design Patterns for Agent Runtime

This document describes design patterns enabled by the Agent Runtime's hook-based architecture. These patterns leverage the hook plane, Mealy machine model, and plugin system to create flexible, composable, and governable agent behaviors.

---

## Overview

The Agent Runtime supports multiple design patterns for agent implementation:

1. **Stateful ReAct Agent** (single agent with internal state machine)
2. **Multi-Agent System (MAS)** (multiple agents coordinated by a controller)
3. **Workflow Agent** (parameterized by workflow graph)
4. **Plugin-Based Agent** (behavior via composable plugins)

Each pattern has specific use cases, trade-offs, and governance properties.

---

## 1. Stateful ReAct Agent

**Description**: Single agent with internal state machine, where each state is a ReAct loop (reason → act).

**When to use**:

- Sequential workflows (A → B → C)
- User emulation (query → evaluate → next query)
- Task pipelines with well-defined stages

**Architecture**:

```
┌──────────────────────────────────────┐
│     Stateful ReAct Agent             │
│                                      │
│  ┌────────────────────────────────┐  │
│  │  Hook Plane (Governance)       │  │
│  └────────────────────────────────┘  │
│                                      │
│  ┌─────────┐   ┌──────────┐         │
│  │ State A │──→│ State B  │──→ ...  │
│  │ (ReAct) │   │ (ReAct)  │         │
│  └─────────┘   └──────────┘         │
│                                      │
│  Each state:                         │
│  1. Reason (decide action)           │
│  2. Act (execute action via MCP)     │
│  3. Transition (next state)          │
└──────────────────────────────────────┘
```

**Implementation**:

```python
from mas.runtime.base_agent import BaseAgent
from mas.runtime.plugins.state_machine import StateMachinePlugin, StateEnum

class MyStates(StateEnum):
    IDLE = "idle"
    QUERY = "query"
    EVALUATE = "evaluate"
    DONE = "done"

class MyAgent(StateMachinePlugin, BaseAgent):
    def __init__(self, agent_id, **kwargs):
        super().__init__(agent_id=agent_id, initial_state=MyStates.IDLE, **kwargs)
        
        # Register state handlers
        self.register_state_handler(MyStates.IDLE, self._idle)
        self.register_state_handler(MyStates.QUERY, self._query)
        self.register_state_handler(MyStates.EVALUATE, self._evaluate)
        
        # Add transitions with guards
        self.add_transition(
            MyStates.QUERY,
            MyStates.EVALUATE,
            guard=lambda agent: agent.query_successful
        )
    
    def _idle(self):
        # Reason: decide to start
        self.transition_to(MyStates.QUERY)
    
    def _query(self):
        # Reason: select query template
        query = self._choose_query()
        
        # Act: execute query via MCP
        result = self._call_mcp(query)
        
        # Transition: move to evaluation
        self.transition_to(MyStates.EVALUATE)
    
    def _evaluate(self):
        # Reason: compute rating
        rating = self._compute_rating()
        
        # Act: emit rating event
        self.recorder.record({"kind": "rating", "value": rating})
        
        # Transition: done or next iteration
        if rating < threshold:
            self.transition_to(MyStates.QUERY)
        else:
            self.transition_to(MyStates.DONE)
```

**Benefits**:

- **Simplicity**: Single agent codebase, easy to understand
- **Performance**: 5% lower latency than MAS (no IPC overhead)
- **Observability**: State transitions as first-class events
- **Governance**: Hooks on every transition (authorization, auditing)

**Trade-offs**:

- **Modularity**: Less modular than MAS (states not reusable across agents)
- **Parallelism**: Sequential execution only (no parallel state execution)
- **Complexity**: State explosion for complex workflows

**Governance**:

- State transitions fire `pre_input` and `post_result` hooks
- Guards can block transitions (policy enforcement)
- State history tracked (full audit trail)
- State-specific hooks for fine-grained control

---

## 2. Multi-Agent System (MAS)

**Description**: Multiple agents coordinated by a controller, each with specialized role.

**When to use**:

- Parallel workflows (task decomposition)
- Role specialization (question generator + rating agent)
- Dynamic agent composition (add/remove agents at runtime)

**Architecture**:

```
┌──────────────────────────────────────────┐
│           MAS Controller                 │
│                                          │
│  ┌───────────────────────────────────┐   │
│  │  Coordinator                      │   │
│  │  - Task assignment                │   │
│  │  - Result aggregation             │   │
│  └───────────────────────────────────┘   │
│                                          │
│  ┌───────────┐  ┌───────────┐           │
│  │  Agent A  │  │  Agent B  │           │
│  │ (Question)│  │  (Rating) │           │
│  └───────────┘  └───────────┘           │
│                                          │
│  Each agent:                             │
│  - Specialized role                      │
│  - Independent execution                 │
│  - Hook plane for governance             │
└──────────────────────────────────────────┘
```

**Implementation**:

```python
from mas.runtime.base_agent import BaseAgent

class QuestionAgent(BaseAgent):
    def generate_question(self):
        # Generate question using LLM
        question = self._call_llm("Generate a question")
        return question

class RatingAgent(BaseAgent):
    def rate_answer(self, answer):
        # Rate answer quality
        rating = self._call_llm(f"Rate this answer: {answer}")
        return rating

# Controller coordinates agents
class TripConsumerMAS:
    def __init__(self):
        self.question_agent = QuestionAgent(agent_id="question-1")
        self.rating_agent = RatingAgent(agent_id="rating-1")
    
    def run_iteration(self):
        # Sequential execution (could be parallel)
        question = self.question_agent.generate_question()
        answer = self._query_mcp(question)
        rating = self.rating_agent.rate_answer(answer)
        return rating
```

**Benefits**:

- **Modularity**: Agents reusable across MACs
- **Parallelism**: Agents can execute in parallel
- **Scalability**: Add/remove agents dynamically

**Trade-offs**:

- **Complexity**: More moving parts (agents + controller)
- **Overhead**: IPC overhead (~5% latency vs single agent)
- **Coordination**: Need explicit coordination logic

**Governance**:

- Each agent has independent hook plane
- Controller can enforce policies across agents
- Agent interactions observable (inter-agent messages)

---

## 3. Workflow Agent

**Description**: Agent parameterized by a workflow graph (JSON/dict), enabling runtime configuration.

**When to use**:

- Workflow defined in ontology (e.g., MAS workflow definition)
- Dynamic workflows (user-defined, A/B testing)
- Workflow versioning (track workflow evolution)

**Architecture**:

```
┌──────────────────────────────────────────┐
│         Workflow Agent                   │
│                                          │
│  ┌───────────────────────────────────┐   │
│  │  Workflow Graph (JSON)            │   │
│  │  {                                │   │
│  │    states: [A, B, C],            │   │
│  │    transitions: [                │   │
│  │      {from: A, to: B, guard: ...}│   │
│  │    ],                            │   │
│  │    initial: A,                   │   │
│  │    terminal: [C]                 │   │
│  │  }                               │   │
│  └───────────────────────────────────┘   │
│                                          │
│  ┌─────────┐   ┌──────────┐             │
│  │ State A │──→│ State B  │──→ State C  │
│  └─────────┘   └──────────┘             │
│                                          │
│  Handlers (Python functions):            │
│  - A: process_input                      │
│  - B: make_decision                      │
│  - C: finalize                           │
└──────────────────────────────────────────┘
```

**Implementation**:

```python
from mas.runtime.workflow_agent import WorkflowAgent

# Define workflow graph (JSON)
workflow = {
    "states": [
        {"name": "start"},
        {"name": "decision"},
        {"name": "action_a"},
        {"name": "action_b"},
        {"name": "end"}
    ],
    "transitions": [
        {"from": "start", "to": "decision"},
        {
            "from": "decision",
            "to": "action_a",
            "guard": "lambda agent: agent.state_data['score'] > 0.5"
        },
        {
            "from": "decision",
            "to": "action_b",
            "guard": "lambda agent: agent.state_data['score'] <= 0.5"
        },
        {"from": "action_a", "to": "end"},
        {"from": "action_b", "to": "end"}
    ],
    "initial": "start",
    "terminal": ["end"]
}

# Define handlers (business logic)
handlers = {
    "start": lambda agent: agent.state_data.update({"score": 0.7}),
    "decision": lambda agent: print(f"Score: {agent.state_data['score']}"),
    "action_a": lambda agent: print("High score path"),
    "action_b": lambda agent: print("Low score path"),
    "end": lambda agent: print("Done")
}

# Create and run workflow agent
agent = WorkflowAgent(
    agent_id="workflow-1",
    workflow_graph=workflow,
    handlers=handlers
)
agent.run()
```

**Benefits**:

- **Flexibility**: Workflow defined in JSON (versioned, stored in ontology)
- **Reusability**: Same code, different workflows
- **A/B Testing**: Test workflow variants without code changes
- **Governance**: Workflow graph is auditable artifact

**Trade-offs**:

- **Complexity**: Requires workflow definition + handler implementation
- **Security**: Guards as lambda strings (eval risk if untrusted sources)
- **Debugging**: Harder to debug (behavior defined in data, not code)

**Governance**:

- Workflow graph versioned (Git, ontology)
- Guards enforce transition policies
- State history shows workflow execution path

---

## 4. Plugin-Based Agent

**Description**: Agent behavior defined by composable plugins (already covered in paper).

**When to use**:

- Cross-cutting concerns (logging, caching, rate limiting)
- Framework-agnostic governance (same plugins across LangChain, AutoGen, etc.)
- Modular governance (add/remove policies at runtime)

**Benefits**:

- **Modularity**: Plugins reusable across agents
- **Governance**: Policies as first-class entities
- **Framework-agnostic**: Works with any LLM framework

**See**: Paper Evaluation 1-7 for details.

---

## 5. Accumulator Agent (AccumulatorDP)

**Description**: Stateless per-signal fold pattern for agents that must wait for a quorum of asynchronous signals before acting. The process exits after each signal; external state lives in `SessionContract` (`session_store_key`). When the readiness predicate fires the agent promotes directly to a delegation tool call or an LLM synthesis step.

**Registry keys**: `accumulator`, `accumulate`, `collector`  
**dp_id**: `dp:accumulator@v1`

**When to use**:

- Async fan-in: multiple independent sources each emit one signal (webhooks, pub-sub, cron callbacks)
- Alert suppression: suppress noisy alerts until N distinct sources corroborate
- Quorum voting: collect opinions from parallel sub-agents before synthesising

**Phase machine**:

```
[incoming signal]
       │
       ▼
   COLLECT ──── buffer < threshold ──► persist buffer → exit (no LLM call)
       │
       └──── buffer ≥ threshold ──► READY
                                       │
                              delegate_to set? ──yes──► tool: delegate_to_X(signals=[...])
                                       │
                                      no
                                       │
                                    DECIDE ──► LLM synthesis over full buffer
                                       │
                                    FINALIZE ──► summary action
```

**Readiness predicates**:

| Predicate        | Condition                                             |
|------------------|-------------------------------------------------------|
| `count`          | `len(signals) >= min_signals`                         |
| `unique_sources` | `len({s.source}) >= min_unique_sources`               |
| `combined`       | both count and unique_sources conditions satisfied    |
| custom callable  | `readiness_predicate(signals) -> bool`                |

**Minimal agent.yaml**:

```yaml
design_pattern: accumulator
design_pattern_config:
  min_signals: 3
  predicate: unique_sources
  min_unique_sources: 3
  delegate_to: sre_agent        # tool name; None → LLM synthesis
  session_store_key: alerts     # key in SessionState.metadata
  max_age_s: 300                # 0 = no TTL
```

**Signal dataclass** (`dp_accumulator.Signal`):

```python
@dataclass
class Signal:
    content: Any               # alert payload / observation
    source: str                # emitting agent or system
    timestamp: float           # unix epoch
    metadata: dict             # arbitrary context
```

**Runtime integration contract**:

The caller (runtime / gateway / webhook handler) is responsible for:

1. **Load** — read `SessionState.metadata[session_store_key]` and pass as `input_data["_loaded_signals"]`
2. **Persist** — when `action_type == "collect"`: write `result.metadata["persist_payload"]` back to `SessionState`
3. **Clear** — when `action_type in ("tool", "llm_call")`: delete the buffer key from `SessionState`

**Signal injection**:

```python
input_data = {
    "signal": {"content": alert_payload, "source": "prometheus", "metadata": {}},
    "_loaded_signals": session_store.get(session_store_key, []),
}
result = dp.next_action(DPPhase.COLLECT, input_data)
```

**Comparison with EventLoopDP**:

| Aspect           | EventLoopDP (WAIT_EVENT)          | AccumulatorDP (COLLECT)             |
|------------------|-----------------------------------|-------------------------------------|
| Process lifetime | Long-running; waits in-process    | Terminates after each signal        |
| State storage    | In-process memory                 | External `SessionContract`          |
| Trigger          | Internal event loop               | External webhook / cron / pub-sub   |
| Idle cost        | Running process held open         | Zero — no process between signals   |
| IoC invariant    | C7 via tool graph traversal       | C3/C4 via `signals=[...]` forwarding|

**IoC guarantees**:

- **C3** (evidence forwarding): full buffer forwarded in delegation tool-call arguments
- **C4** (no blind assertion): agent never promotes without evidence in payload
- **C7** (single source of truth): buffer lives exclusively in `SessionState`, never duplicated

---

## Comparison Matrix

| **Aspect**           | **Stateful ReAct** | **MAS**         | **Workflow**    | **Plugin-Based** | **Accumulator**          |
|----------------------|--------------------|-----------------|------------------|------------------|--------------------------|
| **Complexity**       | Low                | High            | Medium           | Low              | Low                      |
| **Modularity**       | Medium             | High            | Medium           | High             | Medium                   |
| **Parallelism**      | No                 | Yes             | No               | N/A              | Fan-in (async)           |
| **Latency**          | 2.0s/iter          | 2.1s/iter       | 2.0s/iter        | +0.08ms/plugin   | ~0 (collect); 2s (ready) |
| **Memory**           | 400KB/iter         | 450KB/iter      | 400KB/iter       | +50KB/plugin     | SessionState only        |
| **Use Case**         | Sequential flow    | Parallel tasks  | Dynamic workflow | Cross-cutting    | Async quorum / fan-in    |
| **Governance**       | State transitions  | Inter-agent     | Workflow graph   | Hook plane       | Readiness predicate      |

---

## When to Use Which Pattern

### Use Stateful ReAct Agent when

- ✅ Sequential workflow (A → B → C)
- ✅ User emulation (query/eval cycles)
- ✅ Task pipeline with well-defined stages
- ✅ Performance critical (low latency)
- ❌ Need parallel execution
- ❌ Need agent reusability across systems

### Use MAS when

- ✅ Parallel task execution
- ✅ Role specialization (question generator + rating agent)
- ✅ Dynamic agent composition (add/remove at runtime)
- ✅ Code reusability (agents used in multiple MAS)
- ❌ Simple sequential workflow
- ❌ Performance critical (IPC overhead)

### Use Workflow Agent when

- ✅ Workflow defined in ontology (MAS workflow definition)
- ✅ A/B testing workflows (without code changes)
- ✅ Workflow versioning (track evolution over time)
- ✅ User-defined workflows (configuration-first)
- ❌ Complex state logic (hard to express as guards)
- ❌ Security-critical (untrusted workflow graphs)

### Use Plugin-Based Agent when

- ✅ Cross-cutting concerns (logging, caching, rate limiting)
- ✅ Framework-agnostic governance
- ✅ Modular policies (add/remove at runtime)
- ✅ All agents need same governance (guardrails, monitoring)
- ❌ State-specific logic (use Stateful ReAct instead)
- ❌ Workflow orchestration (use Workflow Agent instead)

### Use Accumulator Agent when

- ✅ Async fan-in from multiple independent sources (webhooks, pub-sub, alerting systems)
- ✅ Quorum required before action (N distinct sources must corroborate)
- ✅ Process must be stateless between signals (serverless / ephemeral containers)
- ✅ Alert suppression / noise reduction (accumulate → delegate once threshold met)
- ❌ Continuous conversation loop (use Stateful ReAct or EventLoopDP)
- ❌ Parallel task dispatch (use MAS)

---

## Combining Patterns

Patterns can be combined for more complex behaviors:

### Example 1: Workflow Agent with Plugin-Based Governance

```python
from mas.runtime.workflow_agent import WorkflowAgent
from mas.runtime.plugin_registry import PluginRegistry

# Create workflow agent
agent = WorkflowAgent(
    agent_id="workflow-1",
    workflow_graph=my_workflow,
    handlers=my_handlers
)

# Add governance plugins
registry = PluginRegistry()
registry.register_plugin("logging", LoggingPlugin())
registry.register_plugin("guardrails", GuardrailPlugin())

# Attach plugins to hook plane
agent.hook_plane = registry.hook_plane
```

### Example 2: MAS with Stateful ReAct Agents

```python
# Each agent in MAS is a Stateful ReAct agent
class QuestionAgent(StateMachinePlugin, BaseAgent):
    # ... state machine for question generation

class RatingAgent(StateMachinePlugin, BaseAgent):
    # ... state machine for rating

class TripConsumerMAS:
    def __init__(self):
        self.question_agent = QuestionAgent(...)
        self.rating_agent = RatingAgent(...)
```

---

## Related Work

### Comparison to LangGraph

**LangGraph**:

- Workflow = graph of functions
- State = shared dict between nodes
- Conditional edges = guards
- Agents = nodes in graph

**Agent Runtime Workflow Agent**:

- Workflow = graph of states (each state is ReAct agent)
- State = internal state machine + shared state_data
- Guards = lambda expressions on transitions
- Agents = stateful entities (not just functions)

**Key Difference**: LangGraph workflows are stateless functions; Agent Runtime workflows are stateful agents with internal state machines.

### Comparison to AutoGen

**AutoGen**:

- MAS = agents + conversation patterns
- Agents = specialized roles (user proxy, assistant, etc.)
- Coordination = via messages

**Agent Runtime MAS**:

- MAS = agents + controller
- Agents = BaseAgent subclasses
- Coordination = explicit in controller code

**Key Difference**: AutoGen focuses on conversation patterns; Agent Runtime focuses on explicit coordination.

---

## Plugin Ordering Best Practices

### Problem: Sequential Execution

Plugins execute in **registration order**. This affects composition:

```python
registry.register("pre_action", guardrail_plugin)  # 1st
registry.register("pre_action", cache_plugin)      # 2nd
registry.register("pre_action", audit_plugin)      # 3rd

# Execution: guardrail → cache → audit
```

### Recommended Ordering

**Follow this convention** (security → optimization → observability):

| Priority | Plugin Class | Purpose | Can Block? | Examples |
|----------|--------------|---------|------------|----------|
| 1️⃣ **Highest** | Security | Validate/authorize | ✅ Yes | OASF guardrails, input sanitization |
| 2️⃣ **High** | Transformation | Modify payload | ✅ Yes | PII redaction, argument normalization |
| 3️⃣ **Medium** | Optimization | Cache, rate limit | ✅ Yes | Response cache, quota enforcement |
| 4️⃣ **Low** | Observability | Audit, metrics | ❌ No | OpenTelemetry, GDPR logging |

**Rationale**:

- **Security first**: Block unsafe actions before they reach optimization layers
- **Transform before cache**: Cache should store sanitized data, not raw
- **Observe last**: Audit should see final payload (after all transformations)

### Example: Correct Ordering

```python
# 1. Security (block malicious)
registry.register("pre_action", OASFGuardrailPlugin())

# 2. Transformation (sanitize)
registry.register("pre_action", PIIRedactionPlugin())

# 3. Optimization (cache clean data)
registry.register("pre_action", CachePlugin())

# 4. Observability (audit everything)
registry.register("pre_action", AuditPlugin())
```

### Example: Incorrect Ordering (Anti-Pattern)

```python
# ❌ BAD: Cache runs before guardrails
registry.register("pre_action", CachePlugin())      # Caches unsafe data!
registry.register("pre_action", OASFGuardrailPlugin())  # Blocks AFTER cache

# ❌ BAD: Audit runs before guardrails
registry.register("pre_action", AuditPlugin())      # Doesn't see blocked actions
registry.register("pre_action", OASFGuardrailPlugin())
```

### Advanced: Ordering Dependencies

For complex deployments, consider **explicit dependencies**:

```python
class Plugin:
    """Base plugin with dependency metadata."""
    
    # Declare dependencies (must run after these)
    depends_on: List[str] = []
    
    # Declare category (for auto-ordering)
    category: str = "optimization"  # security|transformation|optimization|observability

# Registry sorts by category, then by registration order within category
```

**Note**: Dependency-based ordering is **future work** (not implemented in current version).

---

## Future Work

1. **Hierarchical State Machines**: States containing sub-state machines
2. **Parallel States**: Multiple states active simultaneously (OR-states)
3. **Workflow Composition**: Combine workflows (A → B, B → C => A → B → C)
4. **Visual Workflow Editor**: GUI for creating workflow graphs
5. **Workflow Validation**: Static analysis for deadlocks, unreachable states
6. **Temporal Hooks**: Time-based policies (rate limiting, SLA enforcement, event correlation)
7. **Async Hooks**: ~~Reactive policies (cancellation, external events, adaptive throttling)~~ — async fan-in quorum addressed by AccumulatorDP (§5); cancellation / adaptive throttling remain open
8. **Priority-Based Ordering**: Plugins declare priority or dependencies for deterministic composition

---

## References

- [Mealy Machine](https://en.wikipedia.org/wiki/Mealy_machine)
- [ReAct Pattern](https://arxiv.org/abs/2210.03629)
- [LangGraph](https://github.com/langchain-ai/langgraph)
- [AutoGen](https://github.com/microsoft/autogen)
- [Evaluation 8: State Machine Agent](../paper-agent-runtime-cais26/evaluations/08-state-machine-agent.md)
