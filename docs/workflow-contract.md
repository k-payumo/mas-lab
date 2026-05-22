# CoordinationContract — Execution Topology for Multi-Agent Systems

## Terminology

The MAS framework distinguishes three levels of execution control:

| Term | Layer | Scope | Implementation |
|------|-------|-------|----------------|
| **AgentMainLoop** | L1 — Kernel | Single agent | `core/main_loop.py` — Event dispatcher that advances the Mealy machine δ(s, input) → (s', output). No reasoning logic. |
| **DPContract** | L3 — Reasoning | Single agent | `contracts/dp_contract.py` — HOW an agent reasons (ReAct, CoT, Verifier…). Intra-agent. |
| **CoordinationContract** | L3–L5 — Orchestration | Multi-agent | `contracts/workflow_contract.py` — HOW control flows between agents. Inter-agent. |

**Key insight**: `AgentMainLoop` is the execution engine *within* one agent.
`DPContract` rules agent behaviour *intra-agent*.
`CoordinationContract` defines control flow *between* agents — the **execution topology**.

---

## Built-in Implementations

### DynamicWorkflow (default)

```
MasRuntime.run(task)
  └── DynamicWorkflow.run(runtime, task)
        └── runtime.bus.send(entry_agent, task)   ← ONE call
              └── AgentRuntime.handle_task()
                    └── _execute_llm_loop()  (DP-driven: ReAct, CoT, …)
                          ├── tool_call(delegate_to_reviewer)
                          │     └── runtime.bus.send("reviewer", sub_task)
                          └── tool_call(delegate_to_computer)
                                └── runtime.bus.send("computer", sub_task)
```

One `bus.send()` to the entry agent.  All multi-agent coordination happens
*inside* that agent's `handle_task()` via delegation tools generated from
`mas.yaml spec.workflow.delegates_to`.  The DP (ReAct) drives the internal
loop.

**Use when**: the orchestrator agent can handle all routing decisions via
tool calls within a single LLM session (accumulated context).

**Config**: `workflow: dynamic` (or omit — it is the default).

### SupervisedWorkflow

```
MasRuntime.run(task)
  └── SupervisedWorkflow.run(runtime, task)
        ├── bus.send(orchestrator, prompt_turn_1)  → {"type":"route","next_agent":"researcher"}
        ├── bus.send(researcher, sub_task)
        ├── bus.send(orchestrator, prompt_turn_2)  → {"type":"route","next_agent":"reviewer"}
        ├── bus.send(reviewer, sub_task)
        ├── bus.send(orchestrator, prompt_turn_3)  → {"type":"done","content":"..."}
        └── return final_answer
```

External loop: re-invokes the entry agent after each sub-agent finishes,
feeding results back until the orchestrator emits `{"type": "done"}`.
Each orchestrator turn starts from **fresh context** (no accumulated
conversation — only the original prompt + sub-agent results).

The orchestrator's `delegate_to_*` tools are **stripped** (via RoutingPlugin)
because routing happens through structured JSON output, not tool calls.

**Use when**: you need code-enforced control flow between agents, LangGraph
parity, or fresh-context-per-turn semantics.

**Config**:
```yaml
spec:
  workflow: supervised
  workflow_config:
    max_rounds: 10
```

### SequentialWorkflow

```
MasRuntime.run(task)
  └── SequentialWorkflow.run(runtime, task)
        ├── bus.send(fetch_data, task)        ← topological order
        ├── bus.send(analyze, augmented_task)  ← receives predecessor output
        └── bus.send(report, augmented_task)   ← receives all prior outputs
```

Deterministic DAG execution: agents run in topological order following the
`edges` declared in `mas.yaml`.  No LLM-decided routing.  Each edge can
have an optional Jinja2 condition to skip branches.

**Use when**: you have a fixed pipeline where agent order is known at config
time and does not depend on LLM decisions.

**Config**:
```yaml
workflow:
  type: sequential
  entry: fetch_data
  nodes:
    - id: fetch_data
      agent: fetch_data
    - id: analyze
      agent: analyze
    - id: report
      agent: report
  edges:
    - from: fetch_data
      to: analyze
    - from: analyze
      to: report
```

```yaml
mas:
  workflow: sequential
```

### AsyncDynamicWorkflow

Like `DynamicWorkflow` but uses `asyncio` for concurrent sub-agent dispatch.
When the entry agent issues multiple `delegate_to_*` tool calls in a single
LLM turn, they are dispatched concurrently via `asyncio.gather()`.

**Config**: `workflow: async_dynamic`

### Custom CoordinationContract (lab-local)

Any lab can register a custom `CoordinationContract` plugin for domain-specific
execution logic.  For example, `physics-research.lab` requires post-dispatch
code-enforced behaviours (auto-review, auto-critic, circuit breakers) that go
beyond what `SupervisedWorkflow` provides.

```python
from mas.runtime.contracts.workflow_contract import CoordinationContract, WorkflowRuntimeContext

class PhysicsResearchWorkflow(CoordinationContract):
    """Code-enforced research workflow matching physics-intern engine.py."""
    implements = ["workflow"]

    def run(self, runtime: WorkflowRuntimeContext, task):
        # Custom loop with post-dispatch auto-review, auto-critic, etc.
        ...

CoordinationContract.register_impl("physics_research", PhysicsResearchWorkflow)
```

Config in `mas.yaml`:
```yaml
spec:
  workflow: physics_research
  workflow_config:
    max_iterations: 80
    critic_every_n: 5
```

---

## Relationship to Other Contracts

```
OrchestrationContract (abstract)
  └── CoordinationContract
        ├── DynamicWorkflow       — one bus.send(), DP drives internally
        ├── SupervisedWorkflow    — external loop, JSON routing
        ├── SequentialWorkflow    — deterministic DAG, topological order
        ├── AsyncDynamicWorkflow  — concurrent fan-out
        └── <custom>              — lab-specific logic

DPContract (DP)
  ├── ReactDP      — Reasoning + Acting within one agent
  ├── CotDP        — Chain of Thought within one agent
  ├── VerifierDP   — Plan + Execute + Verify within one agent
  └── ...

GovernanceContract
  ├── RoutingContract    — which agents may communicate (edge enforcement)
  ├── BudgetContract     — resource limits
  └── SandboxContract    — tool execution sandboxing
```

**Orthogonality**: Any DP works with any CoordinationContract.

| Combination | Topology |
|---|---|
| ReAct + DynamicWorkflow | Default — orchestrator delegates via tool calls |
| ReAct + SupervisedWorkflow | External routing, fresh context per turn |
| CoT + SupervisedWorkflow | CoT orchestrator + external step-by-step dispatch |
| ReAct + SequentialWorkflow | Fixed pipeline, each agent uses ReAct internally |
| ReAct + PhysicsResearchWorkflow | Code-enforced auto-review after each hypothesis |
