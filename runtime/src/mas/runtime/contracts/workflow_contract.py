"""CoordinationContract — execution topology boundary.

This contract separates the WHAT (design pattern / reasoning) from the HOW
(execution topology / workflow structure).

Why it is an OrchestrationContract
───────────────────────────────────
The workflow is a control-flow boundary, not a resource boundary.  It decides
*how many times* agents are invoked, *which bus.send() calls* are made, and
*in what order* results are stitched together.  It neither exposes a resource
(CapabilityContract) nor enforces a policy guard (GovernanceContract).  The
three-way classification is:

  CapabilityContract    → WHAT the agent can access  (resource / syscall)
  GovernanceContract    → POLICY over capabilities    (guard / check)
  OrchestrationContract → HOW control flows           (scheduler / dispatch)

Implementations
───────────────
- ``DynamicWorkflow``       — one ``bus.send(entry_agent, task)``; the DP drives
  an internal ReAct-style loop inside ``handle_task()``.  **Production default.**
- ``SupervisedWorkflow``    — external loop: re-invokes the entry agent after each
  sub-agent finishes, feeding results back until the entry agent signals DONE.
  LangGraph-style span topology.  *Benchmark / compatibility mode only.*
- ``SequentialWorkflow``    — deterministic DAG execution following declared edges.
  No LLM-decided routing; agents run in topological order.
- ``GraphWorkflow``         — unified heterogeneous graph: each node declares its
  own dispatch mode (sequential, parallel, llm, supervised).  Subsumes all above.
- ``AsyncDynamicWorkflow``  — async variant of DynamicWorkflow *(ROADMAP F5)*.
- ``AsyncSupervisedWorkflow`` — async variant with fan-out *(ROADMAP F5)*.

The contract is orthogonal to the DPContract:

    DP = WHAT the agent reasons about (CoT, ReAct, PlanExecute…)
    Workflow = HOW control flows between agents (dynamic, supervised, sequential…)

Any combination is valid:
    ReAct + DynamicWorkflow → default today
    ReAct + SupervisedWorkflow → external ReAct supervisor (LangGraph-style)
    CoT  + SupervisedWorkflow → CoT orchestrator delegates step-by-step
    ReAct + SequentialWorkflow → deterministic pipeline with ReAct agents

Related
───────
``RoutingContract(GovernanceContract)`` is the complementary governance side:
it enforces *which agents may communicate* at runtime by reading ``edges:``
from the manifest.  ``DynamicWorkflow`` is correct to ignore topology — routing
policy belongs in ``RoutingContract``, not in the workflow.

Configuration
─────────────
Set via ``mas.yaml`` or overlay::

    mas:
      workflow: supervised         # default: dynamic
      workflow_config:             # optional kwargs forwarded to the constructor
        max_rounds: 10

Or programmatically via ``MasRuntime(config, …)`` where config contains
``{"mas": {"workflow": "supervised"}}``.
"""
from __future__ import annotations

import warnings
from abc import abstractmethod
from typing import Any, ClassVar, Dict, Protocol, Type, runtime_checkable

from .coordination_contract import (
    BusContract,
    CoordinationContract as _BaseCoordinationContract,
    CoordinationRuntimeContext,
)

# Re-export for backward compatibility
CoordinationRuntimeContext = CoordinationRuntimeContext


class CoordinationContract(_BaseCoordinationContract):
    """Execution-topology boundary (deprecated name for CoordinationContract).

    .. deprecated::
        Use ``CoordinationContract`` directly for new implementations.
        ``CoordinationContract`` is maintained for backward compatibility with
        existing workflow implementations (DynamicWorkflow, SupervisedWorkflow, etc.).

    All existing functionality is preserved. The ``_REGISTRY`` is shared with
    ``CoordinationContract`` so that implementations registered via either
    name are discoverable from both.
    """

    contract_id = "workflow"

    # Share the registry with CoordinationContract — registrations are visible from both
    _REGISTRY = _BaseCoordinationContract._REGISTRY

    @classmethod
    def register_impl(cls, name: str, impl_cls: Type["CoordinationContract"]) -> None:
        """Register a named workflow implementation (delegates to CoordinationContract)."""
        _BaseCoordinationContract.register_impl(name, impl_cls)

    @classmethod
    def build(cls, name: str = "dynamic", **kwargs: Any) -> "CoordinationContract":
        """Instantiate a workflow by name (delegates to CoordinationContract)."""
        return _BaseCoordinationContract.build(name, **kwargs)  # type: ignore[return-value]


# Backward-compatible alias used by runtime.py
WorkflowContract = CoordinationContract
