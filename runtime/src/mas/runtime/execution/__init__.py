"""Execution package — modular runtime execution components.

Extracts the monolithic runtime.py into focused modules:

    execution/
    ├── providers.py   — Composite providers (Model, Tool) that route to contracts
    ├── executor.py    — L2 executor handed to DPContract.run()
    └── loop.py        — The LLM execution loop (reasoning → tool → observe cycle)

Architecture mapping:
    Agent Manifest  → CapabilityContract  → providers.py   (WHAT)
    Flavour/Control → GovernanceContract  → hook plane     (POLICY)
    Infra Manifest  → InfraContract       → providers.py   (SUBSTRATE)
"""

from mas.runtime.execution.executor import RuntimeExecutor
from mas.runtime.execution.providers import (
    CompositeModelProvider,
    CompositeToolProvider,
)

__all__ = [
    "CompositeModelProvider",
    "CompositeToolProvider",
    "RuntimeExecutor",
]
