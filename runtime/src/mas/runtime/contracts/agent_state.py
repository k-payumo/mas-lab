"""AgentState — execution state dataclass for the agent runtime.

Placed in ``contracts/`` so plugins and contracts can import it without
depending on ``mas.runtime.control_protocol`` (an internal runtime module).

``control_protocol.py`` re-exports ``AgentState`` from here for
backward compatibility with existing code.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Union

if TYPE_CHECKING:
    from .content_types import Content


@dataclass
class AgentState:

    """Ephemeral execution state for one agent run step.

    Passed as the ``state=`` keyword argument to plugin hooks
    (``on_post_llm_call``, ``on_pre_execution``, etc.) and to
    ``ExecutionControlProtocol.check_signals()``.

    Fields
    ------
    agent_id:
        Identifier of the running agent.
    run_id:
        Unique identifier for this execution run (UUID).
    step_index:
        Current step number (0-based).
    max_steps:
        Maximum allowed steps before termination.
    input_prompt:
        The original user prompt for this run.
    history:
        List of dicts recording each (input, output) exchange.
    variables:
        Free-form dict for design-pattern–specific scratch state
        (e.g. ReAct thought/action/observation triples).
    """

    agent_id: str
    run_id: str
    step_index: int = 0
    max_steps: int = 1
    input_prompt: "Content" = ""  # str or List[ContentPart] for multimodal
    history: List[Dict[str, Any]] = field(default_factory=list)
    variables: Dict[str, Any] = field(default_factory=dict)
    session_id: Optional[str] = None

    # -- Subagent hierarchy fields -----------------------------------------

    parent_agent_id: Optional[str] = None
    """ID of the agent that spawned this one, or None for entry-point agents."""

    parent_session_id: Optional[str] = None
    """Session ID of the parent agent's session that triggered this spawn."""

    spawn_depth: int = 0
    """Depth in the spawn tree.  0 = entry-point (main), 1+ = subagent."""

    subagent_role: str = "main"
    """Role in the hierarchy: ``"main"`` | ``"orchestrator"`` | ``"leaf"``."""
    """Durable session identifier linking this run to a ``SessionContract`` store.

    Format: ``"<source>:<channel_id>"`` (e.g. ``"telegram:123456"``,
    ``"cli:default"``, ``"slack:C0123456789"``).

    The runtime sets this from ``SensorEvent.session_id`` before each step.
    Plugin code can use it to load/save ``SessionState`` via a
    ``SessionContract`` implementation.
    """

    dp_state: Optional[Any] = field(default=None)
    """Live DPState for the currently active design pattern.

    Set by the runtime before every ``pre_llm_call`` hook dispatch so that
    observability plugins (e.g. ``DPPhaseTracingPlugin``) can read the exact
    ``current_phase`` and ``dp_id`` without guessing from context.

    ``None`` when no design pattern is registered.
    Type-hinted as ``Any`` to avoid a circular import;
    the actual type is ``mas.runtime.contracts.dp_contract.DPState``.
    """

    delegated_context: Dict[str, Any] = field(default_factory=dict)
    """Shared context forwarded by the orchestrator via ``DelegationContract``.

    Populated by the runtime in ``handle_task()`` from ``task["context"]``,
    then injected into the system prompt as a ``## Shared Context`` section.
    Stored here so that observability plugins can emit a dedicated
    ``context_injection`` ProcessingCall span in the ``pre_llm_call`` hook.

    Empty dict when the agent is running as the entry point (not as a delegee).
    """

    execution_session: Optional[Any] = field(default=None)
    """Live ``ExecutionSession`` for the current concurrent session.

    Set by the runtime before every hook dispatch so that plugins can:
    - read ``execution_session.pending_calls`` to know which calls are in-flight
    - check ``execution_session.has_pending()`` for barrier status
    - inspect ``execution_session.mealy_state`` for the current Mealy state
    - distinguish TOOL vs DELEGATION calls via ``execution_session.pending_calls``

    The ``dp_state`` field above mirrors ``execution_session.dp_state``; they
    are always in sync.

    Type-hinted as ``Any`` to avoid a circular import with
    ``mas.runtime.contracts.execution_session``.
    ``None`` when the runtime does not use ``ExecutionSession`` (e.g. in tests).
    """

    @property
    def is_final(self) -> bool:
        """``True`` when ``step_index >= max_steps``."""
        return self.step_index >= self.max_steps
