"""WorkflowContract — execution topology boundary.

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

The contract is orthogonal to the DesignPatternContract:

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

from abc import abstractmethod
from typing import Any, ClassVar, Dict, Protocol, Type, runtime_checkable

from .base import OrchestrationContract


@runtime_checkable
class BusContract(Protocol):
    """Minimal interface for the message bus used by a Workflow."""

    def send(self, agent_id: str, task: Dict[str, Any]) -> Dict[str, Any]: ...


@runtime_checkable
class WorkflowRuntimeContext(Protocol):
    """Minimal interface that any WorkflowContract.run() runtime must satisfy.

    Defined here so that workflow plugins can type-annotate their ``run()``
    method without importing any orchestration-layer package (e.g. mas-ctl).
    Concrete runtimes (e.g. ``MasRuntime``) satisfy this structurally.
    """

    config: Dict[str, Any]
    bus: BusContract
    agents: Dict[str, Any]


class WorkflowContract(OrchestrationContract):
    """Abstract execution-topology boundary.

    A ``WorkflowContract`` implementation decides:
    - how many times agents are invoked for a single user request,
    - which agent(s) receive the initial / subsequent tasks,
    - how intermediate results are stitched together.

    The contract receives a fully-initialised ``MasRuntime`` (which owns the
    message bus, all agents, and their configurations) and a resolved ``task``
    dict (the same dict that ``bus.send`` accepts).

    Implementations must NOT contain reasoning logic — that is the DP's job.

    Factory
    ───────
    Concrete implementations register themselves by calling::

        WorkflowContract.register_impl("dynamic", DynamicWorkflow)

    The runtime instantiates the configured workflow via::

        WorkflowContract.build("dynamic")          # → DynamicWorkflow()
        WorkflowContract.build("supervised", max_rounds=5)
    """

    contract_id = "workflow"

    # Registry populated by concrete implementations at import time (L4 → L3).
    _REGISTRY: ClassVar[Dict[str, Type["WorkflowContract"]]] = {}

    # ------------------------------------------------------------------ #
    # Factory                                                              #
    # ------------------------------------------------------------------ #

    @classmethod
    def register_impl(cls, name: str, impl_cls: Type["WorkflowContract"]) -> None:
        """Register a named ``WorkflowContract`` implementation.

        Called at module level by each concrete plugin::

            WorkflowContract.register_impl("dynamic", DynamicWorkflow)

        Parameters
        ----------
        name:
            The string identifier used in ``mas.yaml`` / overlays.
        impl_cls:
            A concrete subclass of ``WorkflowContract``.
        """
        cls._REGISTRY[name] = impl_cls

    @classmethod
    def build(cls, name: str = "dynamic", **kwargs: Any) -> "WorkflowContract":
        """Instantiate a ``WorkflowContract`` by name.

        Parameters
        ----------
        name:
            Workflow identifier. Must have been registered via ``register_impl``.
        **kwargs:
            Forwarded verbatim to the implementation constructor.

        Raises
        ------
        ValueError
            If *name* is not registered.
        """
        impl_cls = cls._REGISTRY.get(name)
        if impl_cls is None:
            raise ValueError(
                f"Unknown workflow '{name}'. "
                f"Known workflows: {sorted(cls._REGISTRY)}. "
                "Ensure the implementation module is imported before calling build()."
            )
        return impl_cls(**kwargs)

    # ------------------------------------------------------------------ #
    # Abstract interface                                                   #
    # ------------------------------------------------------------------ #

    @abstractmethod
    def run(self, runtime: WorkflowRuntimeContext, task: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the MAS for one user request.

        Parameters
        ----------
        runtime:
            Any object satisfying ``WorkflowRuntimeContext`` (e.g.
            ``mas.runtime.runtime.MasRuntime``).  Use
            ``runtime.bus.send(agent_id, task)`` to dispatch messages.
        task:
            The initial task dict (``{"prompt": "…"}`` or richer).

        Returns
        -------
        The final response payload dict (must contain at least ``"content"``).
        """
