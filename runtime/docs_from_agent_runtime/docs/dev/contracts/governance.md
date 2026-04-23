# Governance Contracts

Governance contracts decide whether an operation is allowed. They do not expose
resources themselves; they constrain capability contracts.

## BudgetContract

`BudgetContract` enforces lifetime ceilings on runtime consumption.

### BudgetContract purpose

- bound token and cost usage
- limit tool and LLM call counts
- stop pathological loops before they become expensive

### BudgetContract primary methods and parameters

| Method | Parameters | Notes |
| --- | --- | --- |
| `on_pre_llm_call(prompt, **kwargs)` | prompt and runtime context | Checks budget before model call |
| `on_post_llm_call(prompt, response, **kwargs)` | prompt and response | Deducts usage after model call |
| `on_pre_tool_call(tool_name, arguments, **kwargs)` | tool name and args | Checks tool-call budget |
| `get_usage()` | none | Returns `BudgetUsage` snapshot |
| `is_exhausted()` | none | Fast exhaustion predicate |
| `reset()` | none | Counter reset for a new run or turn |

### BudgetContract example

```python
usage = budget.get_usage()
if usage.max_tokens is not None and usage.tokens_total > usage.max_tokens:
    raise RuntimeError("Budget enforcement failed")
```

## SandboxContract

`SandboxContract` enforces spatial and environment access constraints.

### SandboxContract purpose

- restrict filesystem access
- restrict shell commands
- restrict network egress
- centralize policy enforcement at the tool-call boundary

### SandboxContract primary methods and parameters

| Method | Parameters | Notes |
| --- | --- | --- |
| `get_policy()` | none | Returns `SandboxPolicy` |
| `check_path(path, mode="read")` | path and read or write mode | Filesystem policy |
| `check_command(command)` | shell command string | Shell policy |
| `check_network(host, port=None)` | host and optional port | Egress policy |
| `on_pre_tool_call(tool_name, arguments, **kwargs)` | tool call metadata | Runtime chokepoint |

### SandboxContract policy object

`SandboxPolicy` includes:

- `isolation`
- `root_jail`
- `writable_root`
- `readonly_paths`
- `egress_allow`
- `blocked_env_vars`
- `max_file_size_bytes`
- `on_violation`

### SandboxContract example

```python
policy = sandbox.get_policy()
allowed = sandbox.check_path("/workspace/app/main.py", mode="read")
```

## TBACContract

`TBACContract` enforces task-scoped permissions.

### TBACContract purpose

- authorize task execution
- constrain which tools a task may use
- constrain which agents a task may contact

### TBACContract primary methods and parameters

| Method | Parameters | Notes |
| --- | --- | --- |
| `authorize_task(context)` | `TaskContext` | Checks task start |
| `check_tool_in_task(tool_name, context)` | tool name, task context | Tool authorization |
| `check_agent_communication(sender, receiver, context)` | sender, receiver, task context | Inter-agent authorization |
| `get_task_context(task_id)` | task ID | Look up registered task |
| `register_task(context)` | `TaskContext` | Track active task |
| `unregister_task(task_id)` | task ID | Cleanup |

### TBACContract task context parameters

`TaskContext` includes:

- `task_id`
- `task_type`
- `agent_id`
- `initiator`
- `trace_id`
- `group`
- `allowed_tools`
- `allowed_agents`
- `metadata`

### TBACContract example

```python
from mas.runtime.contracts import TaskContext, TaskType

task = TaskContext(
    task_id="task-123",
    task_type=TaskType.ANALYSIS,
    agent_id="analyst-agent",
    initiator="user:alice",
)

tbac.authorize_task(task)
```

## RoutingContract

`RoutingContract` is the topology and edge-policy governance boundary.

### RoutingContract current status

The abstract contract exists, but the repository currently ships no concrete
implementation. It is a roadmap boundary, not yet an active policy plugin.

### RoutingContract primary method and parameters

| Method | Parameters | Notes |
| --- | --- | --- |
| `check(operation, context)` | operation string and routing context | Must be implemented by a concrete subclass |

### RoutingContract intended runtime use

- hide forbidden delegate tools during tool collection
- deny forbidden agent-to-agent edges at runtime

### RoutingContract example

```python
class StaticRoutingPolicy(RoutingContract):
    def check(self, operation, context):
        source = context["source_agent"]
        target = context["target_agent"]
        if (source, target) not in {("planner", "worker")}:
            raise PermissionError(f"Forbidden edge: {source} -> {target}")
```
