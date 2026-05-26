import logging
import os
import time
from pathlib import Path
from typing import Any, Dict

from .control_protocol import AgentState, ExecutionControlProtocol

logger = logging.getLogger(__name__)

class FileBasedControlPlane(ExecutionControlProtocol):
    """
    Control plane implementation using filesystem signals.
    
    Matches the existing architecture:
    - Stop: `abort.signal` file
    - Pause: `pause.signal` file (new feature potential)
    - Status: Updates implicit via logs/telemetry, but could write status files.
    """
    
    def __init__(self, run_dir: Path | None = None) -> None:
        self.run_dir = run_dir or self._resolve_run_dir()
        
    def _resolve_run_dir(self) -> Path:
        run_output = os.getenv("RUN_OUTPUT_DIR")
        if run_output:
            return Path(run_output)
        return Path("output")
        
    def check_signals(self, state: AgentState) -> None:
        """Check for abort.signal in the run directory."""
        if not self.run_dir or not self.run_dir.exists():
            return

        # 1. Check Abort
        abort_file = self.run_dir / "abort.signal"
        if abort_file.exists():
            try:
                abort_file.unlink()
            except Exception:
                logger.debug("Failed to unlink abort signal file %s", abort_file)
            logger.warning("Abort signal detected for agent %s at step %s", state.agent_id, state.step_index)
            raise KeyboardInterrupt("Run aborted by Control Plane")

        # 2. Check Pause (Future: implement wait loop)
        pause_file = self.run_dir / "pause.signal"
        if pause_file.exists():
            logger.info("Paused. Waiting for %s to be removed...", pause_file)
            while pause_file.exists():
                time.sleep(1)
                # Check for abort inside pause
                if abort_file.exists():
                    break
            logger.info("Resumed.")

    def request_authorization(self, state: AgentState, action: Dict[str, Any]) -> bool:
        """
        Simple HITL implementation.
        In the future, this could write a 'request.json' and wait for 'approve.json'.
        For now, auto-approve unless in specific debug mode.
        """
        # Placeholder for real HITL logic
        return True

    def update_status(self, state: AgentState, status: str) -> None:
        """
        Could write to a status.json file for the UI to poll, 
        replacing some of the log-based state inference.
        """
        # For now, we rely on the EventRecorder (telemetry) for status.
        # This method exists to satisfy the protocol for future robust status reporting.
        pass
