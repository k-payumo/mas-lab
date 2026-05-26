from typing import Any, Dict, List, Protocol, runtime_checkable

# AgentState lives in contracts/ so plugins can import it without depending
# on this internal runtime module.  Re-exported here for backward compat.
from mas.runtime.contracts.agent_state import AgentState  # noqa: F401


@runtime_checkable
class ExecutionControlProtocol(Protocol):
    """Layer 0: Control Plane Interface.
    
    Manages the execution lifecycle: pausing, resuming, stopping, 
    and human-in-the-loop authorization.
    """
    
    def check_signals(self, state: AgentState) -> None:
        """Check for external control signals (stop/pause).
        
        Raises:
            KeyboardInterrupt: If a stop signal is detected.
            PauseException: If a pause signal is detected.
        """
        ...
        
    def request_authorization(self, state: AgentState, action: Dict[str, Any]) -> bool:
        """Request permission to perform a sensitive action."""
        ...
        
    def update_status(self, state: AgentState, status: str) -> None:
        """Report current status to the control plane."""
        ...
