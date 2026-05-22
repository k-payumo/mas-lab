"""Orchestration contracts — HOW control flows between agents.

All contracts in this sub-package govern execution topology: how the
runtime drives agent interactions, turn management, and task dispatch.

Unlike capability contracts (resource boundaries) and governance
contracts (policy enforcement), the orchestration contract defines
the workflow driver itself — the active scheduling strategy.

Registered contract IDs
────────────────────────
  coordination → CoordinationContract   (execution topology: dynamic, supervised, sequential, …)

Key distinction
────────────────
  CapabilityContract   → resource boundary   (POSIX syscall surface)
  OrchestrationContract → control-flow topology  (scheduler / dispatch policy)

CoordinationContract is NOT a resource; it is the workflow driver above resources.
"""

from mas.runtime.contracts.coordination_contract import CoordinationContract

__all__ = [
    "CoordinationContract",
]
