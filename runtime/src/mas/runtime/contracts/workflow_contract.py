"""Workflow contract — alias for :class:`CoordinationContract`.

The workflow/coordination boundary governs inter-agent execution topology
(dynamic, supervised, sequential, graph).  ``WorkflowContract`` is the
legacy name retained for imports and documentation; it is the same class as
``CoordinationContract``.
"""

from __future__ import annotations

from .base import ContractRegistry
from .coordination_contract import (
    BusContract,
    CoordinationContract,
    CoordinationRuntimeContext,
)

WorkflowContract = CoordinationContract

# Legacy registry key used by manifests and plugin metadata (`implements: [workflow]`).
ContractRegistry.register("workflow", CoordinationContract)

__all__ = [
    "BusContract",
    "CoordinationContract",
    "CoordinationRuntimeContext",
    "WorkflowContract",
]
