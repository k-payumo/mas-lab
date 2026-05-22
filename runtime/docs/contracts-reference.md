# Contracts Reference

This document is the high-level entry point for the contract system used by
`agent-runtime`.

If you need method signatures, parameters, call paths, and implementation
examples, use the dedicated developer reference in
[dev/contracts/index.md](dev/contracts/index.md).

## Purpose

Contracts define stable runtime boundaries.

They are used to:

- expose capabilities such as tools, models, sessions, and messaging
- enforce governance such as budget, sandboxing, and task-scoped access
- control orchestration without coupling topology to plugins

## Taxonomy

The runtime uses four top-level contract families.

| Family | Meaning | Examples |
| --- | --- | --- |
| Infrastructure | Runtime plumbing (transport, sessions, telemetry) | `TransportContract`, `SessionContract`, `RecorderContract` |
| Capability | What the runtime can access or expose | `ToolContract`, `ModelContract`, `MemoryContract`, `ContextContract` |
| Orchestration | How control flows within and across agents | `DPContract`, `CoordinationContract` |
| Governance | What is permitted | `BudgetContract`, `SandboxContract`, `TBACContract`, `RoutingContract` |

### Canonical aliases

| Canonical name | Legacy name(s) | Notes |
| --- | --- | --- |
| `ModelContract` | `ModelContract`, `ModelContract` | Same class, multiple aliases |
| `DPContract` | `DPContract` | Intra-agent reasoning orchestration |
| `CoordinationContract` | `CoordinationContract` | Inter-agent coordination; CoordinationContract subclass still works |

For the taxonomy rationale, see [dev/contracts/taxonomy.md](dev/contracts/taxonomy.md).

## Contract inventory

The current developer reference covers these contract groups.

| Group | Coverage |
| --- | --- |
| Models, prompts, tools, memory | [dev/contracts/model-and-tools.md](dev/contracts/model-and-tools.md) |
| Sessions, execution checkpoints, shared context, prompt context | [dev/contracts/state-and-context.md](dev/contracts/state-and-context.md) |
| Sensors, messaging, transport, delegation, workflow | [dev/contracts/messaging-and-orchestration.md](dev/contracts/messaging-and-orchestration.md) |
| Control and recorder surfaces | [dev/contracts/execution-control-and-observability.md](dev/contracts/execution-control-and-observability.md) |
| Budget, sandbox, TBAC, routing | [dev/contracts/governance.md](dev/contracts/governance.md) |
| Design-pattern lifecycle | [dev/contracts/design-patterns.md](dev/contracts/design-patterns.md) |

## How contracts are used

Contracts are not the same thing as plugins.

- a contract defines a runtime boundary
- a plugin implements one or more contracts
- the runtime invokes contracts through direct method calls, hook dispatch,
  or registry-driven composition

## Typical call paths

### Tool execution

```text
Runtime or planner
  -> ToolContract.list_tools()
  -> BudgetContract.on_pre_tool_call()
  -> SandboxContract.on_pre_tool_call()
  -> TBACContract.check_tool_in_task()
  -> ToolContract.call_tool()
  -> RecorderContract.emit()
```

### Model execution

```text
Runtime
  -> ModelContract.on_collect_models()
  -> BudgetContract.on_pre_llm_call()
  -> ModelContract.complete()
  -> BudgetContract.on_post_llm_call()
  -> RecorderContract.emit()
```

### MAS orchestration

```text
SensorContract.pull() or emit_event()
  -> SessionContract.load_session()
  -> CoordinationContract.run()  (or CoordinationContract.run())
  -> DelegationContract.list_tools() and collect_context()
  -> MessageContract.send_message() or TransportContract.send()
```

## Reading guide

Choose the starting point that matches your task.

| If you want to... | Start here |
| --- | --- |
| Understand the family split | [dev/contracts/taxonomy.md](dev/contracts/taxonomy.md) |
| Implement a tool or model provider | [dev/contracts/model-and-tools.md](dev/contracts/model-and-tools.md) |
| Work on sessions, memory boundaries, or prompt assembly | [dev/contracts/state-and-context.md](dev/contracts/state-and-context.md) |
| Work on delegation or MAS topology | [dev/contracts/messaging-and-orchestration.md](dev/contracts/messaging-and-orchestration.md) |
| Work on policy enforcement | [dev/contracts/governance.md](dev/contracts/governance.md) |
| Work on reasoning patterns | [dev/contracts/design-patterns.md](dev/contracts/design-patterns.md) |

## Notes

- `ModelContract` is the canonical name; `ModelContract` and `ModelContract`
  are backward-compatible aliases pointing to the same class.
- `CoordinationContract` is the canonical orchestration boundary for inter-agent
  coordination. `CoordinationContract` inherits from it and shares its registry.
- `DPContract` is the canonical alias for `DPContract` (intra-agent
  reasoning patterns).
- `InfrastructureContract` is the base class for transport, session, and
  observability contracts.
- `RoutingContract` exists as an abstract governance boundary but currently has
  no concrete implementation in the repository.
- `ContextManagerContract` is documented alongside state and context because it
  operates on conversation history, even though it is a supporting interface
  rather than a top-level taxonomy family.
