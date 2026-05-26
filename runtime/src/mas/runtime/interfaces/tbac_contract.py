"""Re-export of TBAC contract from mas.runtime.contracts.

Provides ``mas.runtime.interfaces.tbac_contract`` as a stable import path.
"""

from mas.runtime.contracts.tbac_contract import (
    LocalTBACPlugin,
    TaskContext,
    TaskType,
    TBACContract,
    TBACViolation,
)

__all__ = [
    "TBACContract",
    "TBACViolation",
    "LocalTBACPlugin",
    "TaskContext",
    "TaskType",
]
