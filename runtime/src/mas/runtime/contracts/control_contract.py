"""
Control Contract - Pluggable execution control plane.

Enables swappable control implementations:
- DefaultControlPlugin: Local file-based control (wraps ExecutionControlProtocol)
- RedisControlPlugin: Shared control for multi-agent coordination
- HTTPControlPlugin: Remote control via REST API
- K8sControlPlugin: Kubernetes-native pause/resume/checkpoint

Coexistence with ExecutionControlProtocol:
---------------------------------------------
ExecutionControlProtocol: Internal interface (workflow_agent.py uses this directly)
ControlContract: External plugin interface (swappable implementations)

DefaultControlPlugin bridges the two:
    ControlContract (plugin) → ExecutionControlProtocol (internal)

This pattern enables:
1. workflow_agent.py continues using ExecutionControlProtocol (no changes)
2. Plugins can implement ControlContract for distributed control (Redis, HTTP, K8s)
3. DefaultControlPlugin connects them by implementing ControlContract and delegating to ExecutionControlProtocol

Why Both Exist:
- ExecutionControlProtocol: Sync protocol for internal workflow control
- ControlContract: Async-ready plugin interface for distributed systems

Example Future Usage:
---------------------
# agent-runtime continues using ExecutionControlProtocol
agent = WorkflowAgent(control_protocol=FileBasedControlPlane())

# Multi-agent system uses RedisControlPlugin (implements ControlContract)
redis_control = RedisControlPlugin(redis_url="redis://localhost")
redis_control.pause_all_agents(reason="Emergency stop")

# K8s system uses K8sControlPlugin (implements ControlContract)
k8s_control = K8sControlPlugin(namespace="prod")
k8s_control.checkpoint("checkpoint-v1.2.3")
"""

import logging
from abc import ABC, abstractmethod
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


class ControlContract(ABC):
    """Pluggable control plane for execution flow management.
    
    Implementations:
    - DefaultControlPlugin: Wraps ExecutionControlProtocol (file-based)
    - RedisControlPlugin: Shared control for multi-agent coordination
    - HTTPControlPlugin: Remote control via REST API
    - K8sControlPlugin: Kubernetes-native control
    
    Design Philosophy: TWO LEVELS
    --------------------------------
    This contract exists alongside ExecutionControlProtocol (not replacing it).
    
    INTERNAL: ExecutionControlProtocol (sync, used by workflow_agent)
    EXTERNAL: ControlContract (async-ready, used by distributed systems)
    
    DefaultControlPlugin bridges them.
    """
    
    @abstractmethod
    def pause(self, reason: Optional[str] = None, agent_id: Optional[str] = None) -> None:
        """Pause execution.
        
        Local implementation: Sets pause.signal file
        Distributed implementation: Sets pause flag in Redis/K8s
        
        Args:
            reason: Human-readable reason for pause (logged, auditable)
            agent_id: Specific agent to pause (None = all agents)
        
        Hook Integration:
            Called from pre_tool / pre_llm hooks for:
            - Human-in-the-loop approval (pause before dangerous tool)
            - Rate limiting (pause to respect API quotas)
            - Circuit breaker (pause after N failures)
        
        Examples:
            # Pause single agent before destructive operation
            control.pause(reason="Human approval required for delete", agent_id="agent-123")
            
            # Pause all agents (emergency stop)
            control.pause(reason="System maintenance")
        """
        raise NotImplementedError
    
    @abstractmethod
    def resume(self, agent_id: Optional[str] = None) -> None:
        """Resume paused execution.
        
        Local implementation: Removes pause.signal file
        Distributed implementation: Clears pause flag in Redis/K8s
        
        Args:
            agent_id: Specific agent to resume (None = all agents)
        
        Examples:
            # Resume specific agent after approval
            control.resume(agent_id="agent-123")
            
            # Resume all agents after maintenance
            control.resume()
        """
        raise NotImplementedError
    
    @abstractmethod
    def abort(self, reason: Optional[str] = None, agent_id: Optional[str] = None) -> None:
        """Abort execution (non-recoverable).
        
        Local implementation: Sets abort.signal file
        Distributed implementation: Sets abort flag in Redis/K8s
        
        Args:
            reason: Human-readable reason for abort (logged, auditable)
            agent_id: Specific agent to abort (None = all agents)
        
        Abort vs Pause:
            - Pause: Temporary, resumable (wait for approval, rate limit)
            - Abort: Permanent, non-recoverable (invalid state, governance violation)
        
        Hook Integration:
            Called from:
            - Guardrail violations (out-of-scope request)
            - Circuit breaker (too many failures)
            - Resource exhaustion (token limit exceeded)
        
        Examples:
            # Abort specific agent due to governance violation
            control.abort(reason="Out-of-scope request detected", agent_id="agent-123")
            
            # Abort all agents (critical failure)
            control.abort(reason="Database connection lost")
        """
        raise NotImplementedError
    
    @abstractmethod
    def checkpoint(self, label: Optional[str] = None) -> Dict[str, Any]:
        """Create execution checkpoint (for crash recovery).
        
        Captures:
        - Agent state (step_index, history, variables)
        - Plugin state (memory, context, config)
        - Timestamp, checkpoint ID, provenance
        
        Args:
            label: Human-readable checkpoint label (e.g., "before-dangerous-tool")
        
        Returns:
            Checkpoint metadata:
            {
                "checkpoint_id": "ckpt-abc123",
                "timestamp": 1234567890.123,
                "label": "before-dangerous-tool",
                "agent_id": "agent-123",
                "step_index": 5,
                "state_size_bytes": 4096
            }
        
        Hook Integration:
            Called from:
            - pre_tool (checkpoint before destructive operation)
            - pre_agent_communication (checkpoint before delegation)
            - Periodic background task (auto-checkpoint every N steps)
        
        Examples:
            # Checkpoint before dangerous operation
            ckpt = control.checkpoint(label="before-delete")
            
            # Checkpoint for A/B testing
            ckpt = control.checkpoint(label="experiment-variant-A")
        """
        raise NotImplementedError
    
    @abstractmethod
    def restore_checkpoint(self, checkpoint_id: str) -> None:
        """Restore execution to previous checkpoint.
        
        Args:
            checkpoint_id: Checkpoint ID from checkpoint() return value
        
        Raises:
            ValueError: If checkpoint_id not found
        
        Hook Integration:
            Called from:
            - Error recovery (tool failed, restore to pre-tool state)
            - User request (rollback to previous decision point)
            - A/B testing (restore to branch point)
        
        Examples:
            # Restore after failed tool execution
            control.restore_checkpoint("ckpt-abc123")
        """
        raise NotImplementedError
    
    # Hook methods for validation and logging
    
    @abstractmethod
    def steer(
        self,
        directive: str,
        agent_id: Optional[str] = None,
        priority: str = "normal",
    ) -> None:
        """Inject a steering directive into an active running session.

        Steering is *mid-flight intervention* — it does not pause or abort
        the agent but injects a message into the agent's context so the next
        LLM step "sees" the directive without waiting for the current turn to
        finish.  This is the mechanism for real-time human corrections,
        operator commands, and autonomous planner overrides.

        Use cases:
        - Human operator: "Stop — the customer is a VIP, upgrade to premium"
        - Safety layer: "Your last action was flagged; revise the plan"
        - Test harness: inject scenario overrides mid-run
        - Planner override: higher-level agent corrects a sub-agent's trajectory

        Steering vs Pause
        -----------------
        Pause (``pause()``) halts execution and waits for explicit ``resume()``.
        Steer injects context and continues — the agent self-corrects.
        Use pause when *approval* is needed.  Use steer when *correction* is
        needed without blocking.

        Args:
            directive:  The steering message to inject into the agent's context.
            agent_id:   Target agent (None = current/all agents).
            priority:   ``"low"``, ``"normal"``, ``"high"``, ``"preempt"``.
                        ``"preempt"`` inserts the directive at the *front* of
                        the context window (highest urgency).

        Hook integration::

            # In pre_llm_call hook:
            pending = control.drain_steering(agent_id=self.agent_id)
            for directive in pending:
                state.variables.setdefault("steering_queue", []).append(directive)

        Example::

            control.steer(
                "The user is VIP — switch to premium support workflow",
                agent_id="support-agent-1",
                priority="high",
            )
        """
        raise NotImplementedError

    @abstractmethod
    def drain_steering(self, agent_id: Optional[str] = None) -> "list[dict]":
        """Consume and return all pending steering directives for an agent.

        Called by the runtime inside the ``pre_llm_call`` hook to inject
        pending directives into the agent's context before the next LLM step.

        Returns:
            List of directive dicts::

                [{"directive": str, "priority": str, "ts": float}, ...]

            Ordered by priority (``preempt`` first), then insertion time.
            Returns ``[]`` when no directives are pending.
        """
        raise NotImplementedError

    def pre_control_action(self, action: str, reason: Optional[str], agent_id: Optional[str]) -> None:
        """Hook called BEFORE control action (pause/resume/abort).
        
        Override to:
        - Validate control action (require authorization)
        - Log control action to audit trail
        - Emit telemetry event (OpenTelemetry span)
        
        Args:
            action: "pause" | "resume" | "abort"
            reason: Human-readable reason
            agent_id: Target agent (None = all)
        
        Example:
            def pre_control_action(self, action, reason, agent_id):
                # Require authorization for abort
                if action == "abort" and not self.auth.can_abort(agent_id):
                    raise PermissionError("Abort requires admin role")
                
                # Log to audit trail
                self.audit_log.append({
                    "action": action,
                    "reason": reason,
                    "agent_id": agent_id,
                    "timestamp": time.time(),
                    "user": self.current_user
                })
        """
        logger.info("[ControlContract] pre_control_action: %s (reason: %s, agent: %s)", action, reason, agent_id)
    
    def post_control_action(self, action: str, success: bool, agent_id: Optional[str]) -> None:
        """Hook called AFTER control action completes.
        
        Override to:
        - Emit telemetry event (OpenTelemetry span)
        - Update UI status (agent paused/resumed/aborted)
        - Trigger downstream actions (notify other agents)
        
        Args:
            action: "pause" | "resume" | "abort"
            success: Whether action succeeded
            agent_id: Target agent (None = all)
        
        Example:
            def post_control_action(self, action, success, agent_id):
                # Emit telemetry
                self.recorder.emit({
                    "event_type": "control_action",
                    "action": action,
                    "success": success,
                    "agent_id": agent_id
                })
                
                # Update UI
                self.ui.update_status(agent_id, f"Agent {action}ed")
        """
        logger.info("[ControlContract] post_control_action: %s (success: %s, agent: %s)", action, success, agent_id)
