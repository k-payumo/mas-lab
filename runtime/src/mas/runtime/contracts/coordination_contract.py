"""CoordinationContract — inter-agent coordination boundary.

This contract governs HOW multiple agents coordinate to solve a collective task.
It is the inter-agent counterpart of DPContract (which governs intra-agent reasoning).

Architecture Position
─────────────────────
The same Mealy machine formalism applies at both levels:

    DPContract          → intra-agent (one agent's reasoning loop)
    CoordinationContract → inter-agent (MAS coordination loop)

Both are OrchestrationContracts. Both follow the (State × Event → State × Action)
pattern. The difference is SCOPE:
    - DPContract state = agent's internal reasoning state (phase, step, memory)
    - CoordinationContract state = collective state (who's been dispatched, results collected)

Implementations
───────────────
All workflow implementations (DynamicWorkflow, SupervisedWorkflow, SequentialWorkflow,
GraphWorkflow) inherit directly from CoordinationContract.

"Coordination" covers the full spectrum:
    - Static DAG (SequentialWorkflow)
    - Dynamic dispatch (DynamicWorkflow)
    - Supervised iteration (SupervisedWorkflow)
    - Heterogeneous graph (GraphWorkflow)
    - Auction, consensus, stigmergy (future protocols)

Coordination Spectrum (from MASF-23)
────────────────────────────────────
Tier 0: No coordination (single agent)
Tier 1: Static routing (predetermined topology)
Tier 2: Dynamic dispatch (LLM-decided routing)
Tier 3: Iterative convergence (supervisor loop)
Tier 4: Consensus protocols (multi-agent agreement)
Tier 5: Emergent coordination (stigmergy, market)

Tiers 0-3 are implemented. Tiers 4-5 are research/roadmap.

Configuration
─────────────
Set via ``mas.yaml`` or overlay::

    mas:
      coordination: dynamic       # or: supervised, sequential, graph
      coordination_config:
        max_rounds: 10

Legacy key ``workflow:`` is still accepted for backwards compatibility.
"""
from __future__ import annotations

from abc import abstractmethod
from typing import Any, ClassVar, Dict, Optional, Protocol, Type, runtime_checkable

from .base import OrchestrationContract, Cardinality

# ---------------------------------------------------------------------------
# Protocol interfaces (structural typing for loose coupling)
# ---------------------------------------------------------------------------

@runtime_checkable
class BusContract(Protocol):
    """Minimal interface for the message bus used by coordination."""

    def send(self, agent_id: str, task: Dict[str, Any]) -> Dict[str, Any]: ...


@runtime_checkable
class CoordinationRuntimeContext(Protocol):
    """Minimal interface that any CoordinationContract.run() must receive.

    Concrete runtimes (e.g. ``MasRuntime``) satisfy this structurally.
    """

    config: Dict[str, Any]
    bus: BusContract
    agents: Dict[str, Any]


# ---------------------------------------------------------------------------
# CoordinationContract
# ---------------------------------------------------------------------------

class CoordinationContract(OrchestrationContract):
    """Abstract inter-agent coordination boundary.

    A ``CoordinationContract`` implementation decides:
    - How many times agents are invoked for a single user request
    - Which agent(s) receive the initial / subsequent tasks
    - How intermediate results are stitched together
    - When the collective task is complete

    The contract receives a fully-initialised runtime (which owns the
    message bus, all agents, and their configurations) and a resolved ``task``
    dict.

    Implementations must NOT contain reasoning logic — that is the DP's job.

    Factory
    ───────
    Concrete implementations register themselves by calling::

        CoordinationContract.register_impl("dynamic", DynamicWorkflow)

    The runtime instantiates the configured coordination via::

        CoordinationContract.build("dynamic")
        CoordinationContract.build("supervised", max_rounds=5)
    """

    contract_id = "coordination"
    cardinality = Cardinality.AT_MOST_ONE

    # Registry populated by concrete implementations at import time.
    _REGISTRY: ClassVar[Dict[str, Type["CoordinationContract"]]] = {}

    # ------------------------------------------------------------------ #
    # Factory                                                              #
    # ------------------------------------------------------------------ #

    @classmethod
    def register_impl(cls, name: str, impl_cls: Type["CoordinationContract"]) -> None:
        """Register a named coordination implementation.

        Called at module level by each concrete plugin::

            CoordinationContract.register_impl("dynamic", DynamicWorkflow)
        """
        cls._REGISTRY[name] = impl_cls

    @classmethod
    def build(cls, name: str = "dynamic", **kwargs: Any) -> "CoordinationContract":
        """Instantiate a coordination contract by name.

        Raises ValueError if *name* is not registered.
        """
        impl_cls = cls._REGISTRY.get(name)
        if impl_cls is None:
            raise ValueError(
                f"Unknown coordination '{name}'. "
                f"Known: {sorted(cls._REGISTRY)}. "
                "Ensure the implementation module is imported before calling build()."
            )
        return impl_cls(**kwargs)

    @classmethod
    def list_implementations(cls) -> Dict[str, Type["CoordinationContract"]]:
        """Return all registered coordination implementations."""
        return dict(cls._REGISTRY)

    # ------------------------------------------------------------------ #
    # Abstract interface                                                   #
    # ------------------------------------------------------------------ #

    @abstractmethod
    def run(
        self,
        runtime: CoordinationRuntimeContext,
        task: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Execute the MAS coordination for one user request.

        Parameters
        ----------
        runtime:
            Provides ``bus.send(agent_id, task)`` and ``agents`` dict.
        task:
            The resolved task dict (prompt, context, metadata).

        Returns
        -------
        dict:
            Final aggregated result from the coordination.
        """

    # ------------------------------------------------------------------ #
    # Optional Mealy interface (for structured implementations)            #
    # ------------------------------------------------------------------ #

    def get_coordination_tier(self) -> int:
        """Return the coordination tier (0-5) for this implementation.

        Used for observability and tier-appropriate metrics.
        Default: 2 (dynamic dispatch).
        """
        return 2

    def get_topology(self) -> Optional[Dict[str, Any]]:
        """Return the coordination topology if statically known.

        Returns None for fully dynamic coordination.
        Returns a dict with nodes/edges for static or semi-static topologies.
        """
        return None
