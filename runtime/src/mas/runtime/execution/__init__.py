"""Execution package — modular runtime execution components.

Extracts the monolithic runtime.py into focused modules:

    execution/
    ├── phases.py    — RuntimePhase, AssemblyStage, ExecutionStage enums
    ├── providers.py — Composite providers (Model, Tool) that route to contracts
    ├── executor.py  — L2 executor handed to DPContract.run()
    └── (loop.py)    — Future: extracted LLM execution loop

Architecture boundary:
    ASSEMBLY  (assembly/)  : manifest → plugin binding → contract wiring → READY
    EXECUTION (execution/) : task dispatch → LLM loop → tool calls → response

The UI queries AgentRuntime.phase to know which side of the boundary it's on.
"""

from mas.runtime.execution.phases import (
    AssemblyStage,
    ExecutionStage,
    RuntimePhase,
)

__all__ = ["AssemblyStage", "ExecutionStage", "RuntimePhase"]
