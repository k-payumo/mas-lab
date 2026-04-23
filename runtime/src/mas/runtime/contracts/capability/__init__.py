"""Capability contracts — WHAT the agent can access.

All contracts in this sub-package define resource access boundaries.
Plugins implement these interfaces to expose capabilities; the agent
consumes them via the interface methods.

Registered contract IDs
────────────────────────
  tool          → ToolContract
  prompt        → PromptContract
  memory        → MemoryContract
  sensor        → SensorContract
  session       → SessionContract
  transport     → TransportContract
  message       → MessageContract
  recorder      → RecorderContract
  control       → ControlContract
  shared_context → SharedContextContract
  delegation    → DelegationContract
  model_access  → ModelAccessContract
  context       → ContextContract
  llm           → LLMContract
  dp            → DesignPatternContract
  context_manager → ContextManagerContract
"""

# Re-export all capability contracts from their canonical locations.
# The files remain in the parent folder for backward-compat imports;
# this package provides the new canonical path:
#   from mas.runtime.contracts.capability import ToolContract

from mas.runtime.contracts.tool_contract import ToolContract
from mas.runtime.contracts.prompt_contract import PromptContract
from mas.runtime.contracts.memory_contract import MemoryContract
from mas.runtime.contracts.sensor_contract import SensorContract, SensorEvent
from mas.runtime.contracts.session_contract import (
    SessionContract,
    SessionState,
    InMemorySessionStore,
)
from mas.runtime.contracts.transport_contract import (
    TransportContract,
    MessageType,
    MessagePriority,
    InMemoryTransport,
)
from mas.runtime.contracts.message_contract import MessageContract
from mas.runtime.contracts.recorder_contract import RecorderContract
from mas.runtime.contracts.control_contract import ControlContract
from mas.runtime.contracts.shared_context_contract import (
    SharedContextContract,
    LocalSharedContext,
)
from mas.runtime.contracts.delegation_contract import (
    DelegationContract,
    LocalAgentDelegate,
    A2AAgentDelegate,
)
from mas.runtime.contracts.model_contract import ModelAccessContract, ModelSpec
from mas.runtime.contracts.context_contract import (
    ContextContract,
    ContextPart,
    ContextPlacement,
)
from mas.runtime.contracts.llm_contract import LLMContract, LLMResponse
from mas.runtime.contracts.dp_contract import (
    DesignPatternContract,
    DPState,
    DPAction,
    DPPhase,
    DPViolation,
    validate_dp_contract,
)
from mas.runtime.contracts.context_manager_contract import ContextManagerContract
from mas.runtime.contracts.gateway_contract import (
    GatewayContract,
    ChannelMessage,
    AgentInfo,
    ArrivalPolicy,
    ChannelBinding,
)
from mas.runtime.contracts.execution_session_contract import (
    ExecutionSessionContract,
    InMemoryExecutionStore,
)
from mas.runtime.contracts.surface_contract import SurfaceAdapter, SurfaceEnvelope

__all__ = [
    "ToolContract",
    "PromptContract",
    "MemoryContract",
    "SensorContract",
    "SensorEvent",
    "SessionContract",
    "SessionState",
    "InMemorySessionStore",
    "TransportContract",
    "MessageType",
    "MessagePriority",
    "InMemoryTransport",
    "MessageContract",
    "RecorderContract",
    "ControlContract",
    "SharedContextContract",
    "LocalSharedContext",
    "DelegationContract",
    "LocalAgentDelegate",
    "A2AAgentDelegate",
    "ModelAccessContract",
    "ModelSpec",
    "ContextContract",
    "ContextPart",
    "ContextPlacement",
    "LLMContract",
    "LLMResponse",
    "DesignPatternContract",
    "DPState",
    "DPAction",
    "DPPhase",
    "DPViolation",
    "validate_dp_contract",
    "ContextManagerContract",
    "GatewayContract",
    "ChannelMessage",
    "AgentInfo",
    "ArrivalPolicy",
    "ChannelBinding",
    "ExecutionSessionContract",
    "InMemoryExecutionStore",
    "SurfaceAdapter",
    "SurfaceEnvelope",
]
