"""
DefaultControlPlugin - Bridges ControlContract and ExecutionControlProtocol.

This plugin connects:
- ControlContract (external plugin interface) → ExecutionControlProtocol (internal interface)

Architecture:
-------------
workflow_agent.py uses ExecutionControlProtocol directly (no changes needed)
Distributed systems can implement ControlContract (Redis, HTTP, K8s)
DefaultControlPlugin bridges the two for compatibility

LIMITATIONS (Current Implementation):
-------------------------------------
- checkpoint() creates metadata only, does NOT capture full AgentState
- restore_checkpoint() validates checkpoint_id but does NOT restore state
- Full checkpoint/restore requires workflow_agent.py integration (future)

For full checkpoint/restore implementation, workflow_agent.py needs to:
1. Pass AgentState to control plugin on checkpoint
2. Accept restored AgentState from control plugin on restore
3. Replace current reified AgentState with restored state

Current implementation is METADATA-ONLY (timestamp, label, checkpoint_id).

Example Usage:
--------------
# Local agent (existing code, no changes)
agent = WorkflowAgent(control_protocol=FileBasedControlPlane())

# With ControlContract plugin (future, distributed)
redis_control = RedisControlPlugin(redis_url="redis://localhost")
agent = WorkflowAgent(plugins=[redis_control])
"""

import logging
import time
from pathlib import Path
from typing import Any, Dict, Optional

from mas.runtime.contracts.agent_state import AgentState
from mas.runtime.contracts.control_contract import ControlContract
from mas.runtime.control_protocol import ExecutionControlProtocol

from .core_plugins import BasePlugin

logger = logging.getLogger(__name__)


class DefaultControlPlugin(ControlContract, BasePlugin):
    """Default implementation of ControlContract using ExecutionControlProtocol.
    
    Bridges:
    - ControlContract (plugin interface, async-ready)
    - ExecutionControlProtocol (internal interface, sync)
    
    Wraps FileBasedControlPlane (existing implementation).
    """
    
    def __init__(self, protocol: ExecutionControlProtocol, agent_id: Optional[str] = None):
        """Initialize with ExecutionControlProtocol implementation.
        
        Args:
            protocol: ExecutionControlProtocol implementation (e.g., FileBasedControlPlane)
            agent_id: Agent ID (optional, for multi-agent scenarios)
        """
        super().__init__()
        self.protocol = protocol
        self.agent_id = agent_id or "default-agent"
        self.checkpoints: Dict[str, Dict[str, Any]] = {}  # checkpoint_id -> state snapshot
        self.checkpoint_counter = 0
        self._steering_queues: Dict[str, list] = {}  # agent_id -> list of directive dicts
    
    # ControlContract implementation
    
    def pause(self, reason: Optional[str] = None, agent_id: Optional[str] = None) -> None:
        """Pause execution by creating pause.signal file.
        
        Args:
            reason: Reason for pause (logged to console)
            agent_id: Target agent (ignored in file-based implementation)
        """
        self.pre_control_action("pause", reason, agent_id)
        
        try:
            # File-based pause: create pause.signal in run directory
            if hasattr(self.protocol, "run_dir") and self.protocol.run_dir:
                pause_file = self.protocol.run_dir / "pause.signal"
                pause_file.write_text(reason or "Paused by control plugin")
                logger.info("[DefaultControlPlugin] Created pause.signal: %s", reason)
                success = True
            else:
                logger.warning("[DefaultControlPlugin] No run_dir, cannot pause")
                success = False
        except Exception as e:
            logger.error("[DefaultControlPlugin] pause() failed: %s", e)
            success = False
        
        self.post_control_action("pause", success, agent_id)
    
    def resume(self, agent_id: Optional[str] = None) -> None:
        """Resume execution by removing pause.signal file.
        
        Args:
            agent_id: Target agent (ignored in file-based implementation)
        """
        self.pre_control_action("resume", None, agent_id)
        
        try:
            # File-based resume: remove pause.signal
            if hasattr(self.protocol, "run_dir") and self.protocol.run_dir:
                pause_file = self.protocol.run_dir / "pause.signal"
                if pause_file.exists():
                    pause_file.unlink()
                    logger.info("[DefaultControlPlugin] Removed pause.signal")
                    success = True
                else:
                    logger.info("[DefaultControlPlugin] No pause.signal to remove")
                    success = True
            else:
                logger.warning("[DefaultControlPlugin] No run_dir, cannot resume")
                success = False
        except Exception as e:
            logger.error("[DefaultControlPlugin] resume() failed: %s", e)
            success = False
        
        self.post_control_action("resume", success, agent_id)
    
    def abort(self, reason: Optional[str] = None, agent_id: Optional[str] = None) -> None:
        """Abort execution by creating abort.signal file.
        
        Args:
            reason: Reason for abort (logged to console)
            agent_id: Target agent (ignored in file-based implementation)
        """
        self.pre_control_action("abort", reason, agent_id)
        
        try:
            # File-based abort: create abort.signal
            if hasattr(self.protocol, "run_dir") and self.protocol.run_dir:
                abort_file = self.protocol.run_dir / "abort.signal"
                abort_file.write_text(reason or "Aborted by control plugin")
                logger.info("[DefaultControlPlugin] Created abort.signal: %s", reason)
                success = True
            else:
                logger.warning("[DefaultControlPlugin] No run_dir, cannot abort")
                success = False
        except Exception as e:
            logger.error("[DefaultControlPlugin] abort() failed: %s", e)
            success = False
        
        self.post_control_action("abort", success, agent_id)
    
    def checkpoint(self, label: Optional[str] = None) -> Dict[str, Any]:
        """Create checkpoint snapshot (METADATA ONLY - no state capture yet).
        
        LIMITATION: This creates checkpoint metadata (timestamp, label, ID) but does
                    NOT capture full AgentState (step_index, history, variables).
        
        For full implementation, workflow_agent.py needs to pass AgentState to this
        method. Currently used for testing control plane operations.
        
        Args:
            label: Human-readable checkpoint label
        
        Returns:
            Checkpoint metadata (checkpoint_id, timestamp, label, agent_id)
        """
        self.checkpoint_counter += 1
        checkpoint_id = f"ckpt-{self.checkpoint_counter:06d}"
        
        # LIMITATION: Metadata only, no AgentState capture
        # Full implementation would receive AgentState and serialize it
        checkpoint_data = {
            "checkpoint_id": checkpoint_id,
            "timestamp": time.time(),
            "label": label or f"checkpoint-{self.checkpoint_counter}",
            "agent_id": self.agent_id,
            "state_size_bytes": 0,  # Would be len(serialized_state) with full impl
            "note": "METADATA ONLY - full state capture requires workflow_agent integration"
        }
        
        self.checkpoints[checkpoint_id] = checkpoint_data
        logger.info("[DefaultControlPlugin] Created checkpoint %s: %s", checkpoint_id, label)
        logger.warning("[DefaultControlPlugin] checkpoint() is metadata-only, no state captured")
        
        return checkpoint_data
    
    def restore_checkpoint(self, checkpoint_id: str) -> None:
        """Restore to previous checkpoint (VALIDATION ONLY - no state restoration yet).
        
        LIMITATION: This validates checkpoint_id exists but does NOT restore AgentState.
        
        For full implementation, workflow_agent.py needs to:
        1. Call this method to get restored AgentState
        2. Replace its current AgentState with restored state
        3. Resume execution from restored step_index
        
        Currently used for testing checkpoint_id validation.
        
        Args:
            checkpoint_id: Checkpoint ID from checkpoint() return value
        
        Raises:
            ValueError: If checkpoint_id not found
        """
        if checkpoint_id not in self.checkpoints:
            raise ValueError(f"Checkpoint {checkpoint_id} not found")
        
        checkpoint_data = self.checkpoints[checkpoint_id]
        logger.info("[DefaultControlPlugin] Validating checkpoint %s: %s", checkpoint_id, checkpoint_data['label'])
        logger.warning("[DefaultControlPlugin] restore_checkpoint() is validation-only, no state restored")
        
        # LIMITATION: Validation only, no AgentState restoration
        # Full implementation would deserialize and return AgentState

    # ------------------------------------------------------------------
    # Steering — mid-flight directive injection
    # ------------------------------------------------------------------

    def steer(
        self,
        directive: str,
        agent_id: Optional[str] = None,
        priority: str = "normal",
    ) -> None:
        """Inject a steering directive into a running agent's context.

        Directives are queued in memory (keyed by agent_id) and consumed
        the next time the agent calls ``drain_steering()`` inside its
        ``pre_llm_call`` hook.

        Priority order: ``preempt`` > ``high`` > ``normal`` > ``low``.
        """
        _PRIORITY_ORDER = {"preempt": 0, "high": 1, "normal": 2, "low": 3}
        target = agent_id or self.agent_id
        queue = self._steering_queues.setdefault(target, [])
        queue.append({
            "directive": directive,
            "priority": priority,
            "priority_order": _PRIORITY_ORDER.get(priority, 2),
            "ts": time.time(),
        })
        queue.sort(key=lambda d: (d["priority_order"], d["ts"]))
        directive_str = str(directive)
        logger.info(
            f"[DefaultControlPlugin] steer agent={target} priority={priority}: "
            f"{directive_str[:80]}{'...' if len(directive_str) > 80 else ''}"
        )

    def drain_steering(self, agent_id: Optional[str] = None) -> "list[dict]":
        """Consume and return all pending steering directives for an agent."""
        target = agent_id or self.agent_id
        directives = self._steering_queues.pop(target, [])
        if directives:
            logger.info(
                f"[DefaultControlPlugin] drain_steering agent={target}: "
                f"{len(directives)} directive(s)"
            )
        return directives
