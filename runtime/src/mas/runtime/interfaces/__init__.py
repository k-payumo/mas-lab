"""Convenience re-exports for contract interfaces.

All actual contract implementations live in ``mas.runtime.contracts.*``.
This package provides a stable ``mas.runtime.interfaces`` alias that
tests and external code can import from without knowing the internal layout.
"""

from mas.runtime.contracts.control_contract import ControlContract
from mas.runtime.contracts.memory_contract import MemoryContract
from mas.runtime.contracts.message_contract import MessageContract
from mas.runtime.contracts.prompt_contract import PromptContract
from mas.runtime.contracts.recorder_contract import RecorderContract
from mas.runtime.contracts.shared_context_contract import LocalSharedContext, SharedContextContract
from mas.runtime.contracts.tool_contract import ToolContract

__all__ = [
    "MessageContract",
    "RecorderContract",
    "ControlContract",
    "SharedContextContract",
    "LocalSharedContext",
    "ToolContract",
    "PromptContract",
    "MemoryContract",
]
