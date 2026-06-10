# LAYER: L2 — Hook Bus + Phase Scheduler  (OS analogue: Syscall Dispatch + VFS)
# Standard hook point definitions used by the hook bus to dispatch to plugins.
"""Hook definitions for plugin lifecycle integration."""

from dataclasses import dataclass, field
from typing import Any, Dict, Optional

# ---------------------------------------------------------------------------
# Hook → Contract + Event annotations  (MASF-08 v2)
#
# Each HookPoint declares the contract it guards and whether it fires on the
# "pre_call" or "post_call" event of that contract.  The dispatch engine uses
# these annotations (together with ContractBinding on each plugin) to route
# plugins into the correct role-sub-loop of the 7-point interception chain:
#
#   point 1  witness   pre-call,  pre-governance
#   point 2  governance pre-call  (blocking)
#   point 3  witness   pre-call,  post-governance
#   point 4  CONTRACT CALL
#   point 5  witness   post-call, pre-governance
#   point 6  governance post-call (non-blocking)
#   point 7  witness   post-call, post-governance
#
# Plugins that declare no ContractBinding fall back to priority-sorted
# single-loop dispatch for backward compatibility.
#
# Deprecated — kept only as fallback for un-migrated plugins:
#   PHASE_SECURITY       (priority 0–19)
#   PHASE_TRANSFORMATION (priority 20–79)
#   PHASE_OBSERVABILITY  (priority 80+)
# ---------------------------------------------------------------------------

PHASE_SECURITY: range = range(0, 20)        # DEPRECATED — use ROLE_GOVERNANCE
PHASE_TRANSFORMATION: range = range(20, 80) # DEPRECATED — use ROLE_TRANSFORM
PHASE_OBSERVABILITY: range = range(80, 10_000)  # DEPRECATED — use ROLE_WITNESS


@dataclass
class AgentCommunicationEvent:
    """Canonical payload for ``pre_agent_communication`` / ``post_agent_communication`` hooks.

    All callers MUST build this dict and pass it as the ``data`` positional
    argument to ``execute_hooks``.  No routing-specific fields in ``**context``.

    ``pre_agent_communication`` callers set all fields.
    ``post_agent_communication`` callers additionally set ``result`` and ``status``.

    Fields
    ------
    source_agent_id : ID of the sending agent.
    target_agent_id : ID of the receiving agent.
    message_type    : ``"delegation"`` (DelegationContract / tool_delegate),
                      or a custom transport string (e.g. ``"http"``, ``"grpc"``).
    task            : The task description or content being sent.
    correlation_id  : UUID used to pair pre/post calls; empty string if not set.
    context         : Opaque extra payload (e.g. original arguments, metadata).

    Post-only fields
    ----------------
    status          : ``"success"`` | ``"error"`` | ``"sent"`` | ``"queued"``.
    result          : The response returned by the target agent (may be None).
    blocked         : Security plugins set this to ``True`` in-place to veto.
    """

    source_agent_id: str
    target_agent_id: str
    message_type: str
    task: Any
    correlation_id: str = ""
    context: Optional[Dict[str, Any]] = None
    # post fields
    status: str = ""
    result: Any = None
    blocked: bool = False

    def to_dict(self) -> Dict[str, Any]:
        """Return a plain dict suitable for passing as hook ``data``."""
        return {
            "source_agent_id": self.source_agent_id,
            "target_agent_id": self.target_agent_id,
            "message_type": self.message_type,
            "task": self.task,
            "correlation_id": self.correlation_id,
            "context": self.context or {},
            "status": self.status,
            "result": self.result,
            "blocked": self.blocked,
        }


@dataclass
class HookPoint:
    """Represents a hook execution point in the agent lifecycle."""

    name: str
    description: str
    allows_modification: bool = False
    is_blocking: bool = False
    method_name: Optional[str] = None
    """Override the dispatch method name (default: ``on_<name>``)."""
    contract: str = ""
    """Contract class name this hook guards (e.g. ``"ModelContract"``).

    Used by the dispatch engine to route plugins into the correct sub-loop of
    the 7-point interception chain via their :attr:`ContractBinding` declarations.
    Empty string means the hook has no specific contract (legacy hooks).
    """
    event: str = ""
    """Whether this hook fires on the pre- or post-call event of the contract.

    ``"pre_call"``  — fires before the contract method is invoked.
    ``"post_call"`` — fires after the contract method returns.
    Empty string for hooks that don't map to a single contract event.
    """


STANDARD_HOOKS = {
    "pre_execution": HookPoint(
        name="pre_execution",
        description="Called before agent execution starts",
        is_blocking=True,
        contract="ExecutionSessionContract", event="pre_call",
    ),
    "post_execution": HookPoint(
        name="post_execution",
        description="Called after agent execution completes",
        is_blocking=False,
        contract="ExecutionSessionContract", event="post_call",
    ),
    "pre_context_assembly": HookPoint(
        name="pre_context_assembly",
        description="Called before typed context parts are assembled into messages",
        allows_modification=True,
        is_blocking=True,
        contract="ContextContract", event="pre_call",
    ),
    "post_context_assembly": HookPoint(
        name="post_context_assembly",
        description="Called after typed context assembly but before the LLM call",
        allows_modification=False,
        is_blocking=False,
        contract="ContextContract", event="post_call",
    ),
    "pre_prompt_build": HookPoint(
        name="pre_prompt_build",
        description="Called before prompt construction",
        is_blocking=False,
        contract="ContextContract", event="pre_call",
    ),
    "post_prompt_build": HookPoint(
        name="post_prompt_build",
        description="Called after prompt construction (allows modification)",
        allows_modification=True,
        is_blocking=False,
        contract="ContextContract", event="post_call",
    ),
    "pre_llm_call": HookPoint(
        name="pre_llm_call",
        description="Called before LLM API call",
        is_blocking=True,
        allows_modification=True,
        contract="ModelContract", event="pre_call",
    ),
    "post_llm_call": HookPoint(
        name="post_llm_call",
        description="Called after LLM API call (observability, accounting, soft modification)",
        allows_modification=True,
        is_blocking=False,  # Observers must not crash the agent; safety gates belong in pre_llm_call.
        contract="ModelContract", event="post_call",
    ),
    "pre_tool_call": HookPoint(
        name="pre_tool_call",
        description="Called before tool execution",
        is_blocking=True,
        contract="ToolContract", event="pre_call",
    ),
    "collect_tools": HookPoint(
        name="collect_tools",
        description=(
            "Aggregate available tools from all registered plugins. "
            "Use collect_results() — a broken plugin skips rather than aborts."
        ),
        allows_modification=False,
        is_blocking=False,
        contract="ToolContract", event="pre_call",
    ),
    "execute_tool": HookPoint(
        name="execute_tool",
        description="Called to execute a specific tool",
        is_blocking=True,
        contract="ToolContract", event="pre_call",
    ),
    "collect_models": HookPoint(
        name="collect_models",
        description=(
            "Aggregate available model providers from all registered plugins. "
            "Use collect_results() — a broken plugin skips rather than aborts."
        ),
        allows_modification=False,
        is_blocking=False,
        contract="ModelContract", event="pre_call",
    ),
    "post_tool_call": HookPoint(
        name="post_tool_call",
        description="Called after tool execution (allows modification)",
        allows_modification=True,
        is_blocking=False,
        contract="ToolContract", event="post_call",
    ),
    "tool_event": HookPoint(
        name="tool_event",
        description="Called for each event emitted by a stream/session tool result",
        allows_modification=False,
        is_blocking=False,
        contract="ToolContract", event="post_call",
    ),
    "pre_network_call": HookPoint(
        name="pre_network_call",
        description="Called before network communication",
        is_blocking=False,
        contract="TransportContract", event="pre_call",
    ),
    "post_network_call": HookPoint(
        name="post_network_call",
        description="Called after network communication",
        is_blocking=False,
        contract="TransportContract", event="post_call",
    ),
    "pre_memory_store": HookPoint(
        name="pre_memory_store",
        description="Called before storing memory",
        is_blocking=False,
        contract="MemoryContract", event="pre_call",
    ),
    "pre_memory_read": HookPoint(
        name="pre_memory_read",
        description="Called before reading memory or runtime state",
        allows_modification=True,
        is_blocking=True,
        contract="MemoryContract", event="pre_call",
    ),
    "post_memory_read": HookPoint(
        name="post_memory_read",
        description="Called after reading memory or runtime state",
        allows_modification=True,
        is_blocking=False,
        contract="MemoryContract", event="post_call",
    ),
    "post_memory_store": HookPoint(
        name="post_memory_store",
        description="Called after storing memory",
        is_blocking=False,
        contract="MemoryContract", event="post_call",
    ),
    "pre_skill_execution": HookPoint(
        name="pre_skill_execution",
        description="Called before executing a skill",
        is_blocking=True,
        contract="CapabilityContract", event="pre_call",
    ),
    "post_skill_execution": HookPoint(
        name="post_skill_execution",
        description="Called after executing a skill (allows modification)",
        allows_modification=True,
        is_blocking=False,
        contract="CapabilityContract", event="post_call",
    ),
    # Communication Plane (Inter-Agent)
    # data: AgentCommunicationEvent.to_dict() — all fields in data, no extra kwargs
    "pre_agent_communication": HookPoint(
        name="pre_agent_communication",
        description="Called before sending message to another agent (Communication Plane)",
        is_blocking=True,
        contract="RoutingContract", event="pre_call",
    ),
    "post_agent_communication": HookPoint(
        name="post_agent_communication",
        description="Called after sending/receiving message (Communication Plane)",
        is_blocking=False,
        contract="RoutingContract", event="post_call",
    ),
    # Action Plane (Agent-to-Infra)
    # Context required: source_id, target_tool, action_type
    "pre_agent_action": HookPoint(
        name="pre_agent_action",
        description="Called before executing external action/tool (Action Plane)",
        is_blocking=True,
        contract="ToolContract", event="pre_call",
    ),
    "post_agent_action": HookPoint(
        name="post_agent_action",
        description="Called after executing external action/tool (Action Plane)",
        allows_modification=True,
        is_blocking=False,
        contract="ToolContract", event="post_call",
    ),
    # State Plane (Intra-Agent)
    # Context required: source_id, target_store, update_type
    "pre_agent_state_update": HookPoint(
        name="pre_agent_state_update",
        description="Called before modifying internal state/memory (State Plane)",
        is_blocking=True,
        contract="MemoryContract", event="pre_call",
    ),
    "post_agent_state_update": HookPoint(
        name="post_agent_state_update",
        description="Called after modifying internal state/memory (State Plane)",
        is_blocking=False,
        contract="MemoryContract", event="post_call",
    ),
    # User Interaction Hooks
    "user_input": HookPoint(
        name="user_input",
        description="Called when receiving input from a user or external ingress",
        allows_modification=True,
        is_blocking=True,
        contract="SurfaceAdapter", event="pre_call",
    ),
    "user_output": HookPoint(
        name="user_output",
        description="Called when sending output to a user or external egress",
        allows_modification=True,
        is_blocking=True,
        contract="SurfaceAdapter", event="post_call",
    ),
    # Object Model Hooks (for Knowledge Graph events)
    "object_model_event": HookPoint(
        name="object_model_event",
        description="Called when object model is updated (upsert, link, etc.)",
        is_blocking=False,
        contract="ContextContract", event="post_call",
    ),
    # Skills/Capabilities Hooks
    "skills_check": HookPoint(
        name="skills_check",
        description="Called when checking skill availability",
        is_blocking=False,
        contract="CapabilityContract", event="pre_call",
    ),
    # Context-assembly plane
    # Plugins that implement ContextContract return List[ContextPart] here.
    # The ContextAssemblerPlugin collects all parts and builds messages[].
    # method_name="collect_context" bypasses the on_ convention: plugins
    # implement collect_context() directly (no on_collect_context indirection).
    "collect_context": HookPoint(
        name="collect_context",
        description=(
            "Aggregate typed context parts from all registered ContextContract "
            "plugins. Results are stitched by the ContextAssemblerPlugin into "
            "the final messages[] list. Use collect_results() — a broken "
            "context provider skips rather than aborts assembly."
        ),
        allows_modification=False,  # contributors return; assembler writes once
        is_blocking=False,
        method_name="collect_context",
        contract="ContextContract", event="pre_call",
    ),
    # ── L8 Evolution hooks ──────────────────────────────────────────────────
    "pre_evolution": HookPoint(
        name="pre_evolution",
        description=(
            "Fired before an agent self-modifies (acquire skill, mutate "
            "manifest, tune parameter, spawn). Governance plugins raise "
            "PolicyViolation to deny the mutation."
        ),
        allows_modification=False,
        is_blocking=True,
        contract="GovernanceContract", event="pre_call",
    ),
    "post_evolution": HookPoint(
        name="post_evolution",
        description=(
            "Fired after a successful evolution mutation. Non-blocking; "
            "used for observability, lineage tracking, and audit."
        ),
        allows_modification=False,
        is_blocking=False,
        contract="GovernanceContract", event="post_call",
    ),
    # ── Governance observability ────────────────────────────────────────────
    "governance_event": HookPoint(
        name="governance_event",
        description=(
            "Fired after a governance check completes (allowed or denied). "
            "Non-blocking; used by OTel and observability plugins to emit "
            "governance spans without coupling to the recorder."
        ),
        allows_modification=False,
        is_blocking=False,
        contract="GovernanceContract", event="post_call",
    ),
}


def register_custom_hook(
    name: str,
    description: str,
    allows_modification: bool = False,
    is_blocking: bool = False,
) -> None:
    """Register a custom hook point."""
    if name in STANDARD_HOOKS:
        raise ValueError(f"Hook '{name}' is already registered")

    STANDARD_HOOKS[name] = HookPoint(
        name=name,
        description=description,
        allows_modification=allows_modification,
        is_blocking=is_blocking,
    )
