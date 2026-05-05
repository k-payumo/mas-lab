"""MainLoopContract — execution topology boundary.

This contract separates the WHAT (design pattern / reasoning) from the HOW
(execution topology / loop structure).

Why it is an OrchestrationContract
───────────────────────────────────
The main-loop is a control-flow boundary, not a resource boundary.  It decides
*how many times* agents are invoked, *which bus.send() calls* are made, and
*in what order* results are stitched together.  It neither exposes a resource
(CapabilityContract) nor enforces a policy guard (GovernanceContract).  The
three-way classification is:

  CapabilityContract    → WHAT the agent can access  (resource / syscall)
  GovernanceContract    → POLICY over capabilities    (guard / check)
  OrchestrationContract → HOW control flows           (scheduler / dispatch)

- ``SimpleMainLoop``       — one ``bus.send(entry_agent, task)``; the DP drives
  an internal ReAct-style loop inside ``handle_task()``.  **Production default.**
- ``SupervisorMainLoop``   — external loop: re-invokes the entry agent after each
  sub-agent finishes, feeding results back until the entry agent signals DONE.
  LangGraph-style span topology.  *Benchmark / compatibility mode only.*
- ``AsyncSimpleMainLoop``  — async variant of SimpleMainLoop *(ROADMAP F5)*.
- ``AsyncSupervisorMainLoop`` — async variant with fan-out *(ROADMAP F5)*.

The contract is orthogonal to the DesignPatternContract:

    DP = WHAT the agent reasons about (CoT, ReAct, PlanExecute…)
    MainLoop = HOW control flows between agents (single-shot, supervisor loop…)

Any combination is valid:
    ReAct + SimpleMainLoop → default today
    ReAct + SupervisorMainLoop → external ReAct supervisor (LangGraph-style)
    CoT  + SupervisorMainLoop → CoT orchestrator delegates step-by-step

Related
───────
``RoutingContract(GovernanceContract)`` is the complementary governance side:
it enforces *which agents may communicate* at runtime by reading ``edges:``
from the manifest.  ``SimpleMainLoop`` is correct to ignore topology — routing
policy belongs in ``RoutingContract``, not in the loop *(ROADMAP F2)*.

Configuration
─────────────
Set via ``mas.yaml`` or overlay::

    mas:
      main_loop: supervisor         # default: simple
      main_loop_config:             # optional kwargs forwarded to the constructor
        max_rounds: 10

Or programmatically via ``MasRuntime(config, …)`` where config contains
``{"mas": {"main_loop": "supervisor"}}``.
"""
from __future__ import annotations

from abc import abstractmethod
from typing import Any, ClassVar, Dict, Protocol, Type, runtime_checkable

from .base import OrchestrationContract


@runtime_checkable
class BusContract(Protocol):
    """Minimal interface for the message bus used by a MainLoop."""

    def send(self, agent_id: str, task: Dict[str, Any]) -> Dict[str, Any]: ...


@runtime_checkable
class MainLoopRuntimeContext(Protocol):
    """Minimal interface that any MainLoopContract.run() runtime must satisfy.

    Defined here so that mainloop plugins can type-annotate their ``run()``
    method without importing any orchestration-layer package (e.g. mas-ctl).
    Concrete runtimes (e.g. ``MasRuntime``) satisfy this structurally.
    """

    config: Dict[str, Any]
    bus: BusContract
    agents: Dict[str, Any]


class MainLoopContract(OrchestrationContract):
    """Abstract execution-topology boundary.

    A ``MainLoopContract`` implementation decides:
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

        MainLoopContract.register_impl("simple", SimpleMainLoop)

    The runtime instantiates the configured loop via::

        MainLoopContract.build("simple")          # → SimpleMainLoop()
        MainLoopContract.build("supervisor", max_rounds=5)
    """

    contract_id = "main_loop"

    # Registry populated by concrete implementations at import time (L4 → L3).
    _REGISTRY: ClassVar[Dict[str, Type["MainLoopContract"]]] = {}

    # ------------------------------------------------------------------ #
    # Factory                                                              #
    # ------------------------------------------------------------------ #

    @classmethod
    def register_impl(cls, name: str, impl_cls: Type["MainLoopContract"]) -> None:
        """Register a named ``MainLoopContract`` implementation.

        Called at module level by each concrete plugin::

            MainLoopContract.register_impl("simple", SimpleMainLoop)

        Parameters
        ----------
        name:
            The string identifier used in ``mas.yaml`` / overlays.
        impl_cls:
            A concrete subclass of ``MainLoopContract``.
        """
        cls._REGISTRY[name] = impl_cls

    @classmethod
    def build(cls, name: str = "simple", **kwargs: Any) -> "MainLoopContract":
        """Instantiate a ``MainLoopContract`` by name.

        Parameters
        ----------
        name:
            Loop identifier. Must have been registered via ``register_impl``.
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
                f"Unknown main_loop '{name}'. "
                f"Known loops: {sorted(cls._REGISTRY)}. "
                "Ensure the implementation module is imported before calling build()."
            )
        return impl_cls(**kwargs)

    # ------------------------------------------------------------------ #
    # Abstract interface                                                   #
    # ------------------------------------------------------------------ #

    @abstractmethod
    def run(self, runtime: MainLoopRuntimeContext, task: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the MAS for one user request.

        Parameters
        ----------
        runtime:
            Any object satisfying ``MainLoopRuntimeContext`` (e.g.
            ``mas.runtime.runtime.MasRuntime``).  Use
            ``runtime.bus.send(agent_id, task)`` to dispatch messages.
        task:
            The initial task dict (``{"prompt": "…"}`` or richer).

        Returns
        -------
        The final response payload dict (must contain at least ``"content"``).
        """

