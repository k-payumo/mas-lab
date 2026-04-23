"""Orchestration contracts — HOW control flows between agents.

All contracts in this sub-package govern execution topology: how the
runtime drives agent interactions, turn management, and task dispatch.

Unlike capability contracts (resource boundaries) and governance
contracts (policy enforcement), the orchestration contract defines
the loop driver itself — the active scheduling strategy.

Registered contract IDs
────────────────────────
  main_loop → MainLoopContract   (execution topology: single-shot, supervisor, …)

Key distinction
────────────────
  CapabilityContract   → resource boundary   (POSIX syscall surface)
  OrchestrationContract → control-flow topology  (scheduler / dispatch policy)

MainLoopContract is NOT a resource; it is the loop driver above resources.
"""

from mas.runtime.contracts.mainloop_contract import MainLoopContract

__all__ = [
    "MainLoopContract",
]
