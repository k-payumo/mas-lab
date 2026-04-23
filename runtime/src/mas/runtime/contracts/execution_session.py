"""ExecutionSession — Mealy layer execution state for one concurrent agent session.

Design Rationale
----------------
Analogous to a TCP socket: the agent *process* is the executor (the TCP stack),
and each ``ExecutionSession`` is an independent connection with its own state.

This object is intentionally SEPARATE from two other state containers:

* ``SessionState`` (session_contract.py) — durable *conversation* state: who said
  what, in which channel.  Persisted to an external store (Redis, in-memory, etc.).
* ``AgentState`` (agent_state.py) — ephemeral hook-notification context: passed to
  plugin hooks (``on_pre_llm_call``, etc.) for read access during a single step.

``ExecutionSession`` is the *Mealy layer* state:

  * current Mealy machine state (IDLE → REASONING → ACTING → …)
  * design pattern state (``dp_state``) — **per session**, NOT per agent
  * in-flight calls (tool or delegation) for the future barrier / Petri net
  * step budget and call type disambiguation

Key invariants
--------------
1. ``dp_state`` belongs to the session, not to the agent.  This is what makes
   multiple concurrent sessions possible — each carries its own DP state.
2. ``pending_calls`` records every call dispatched but not yet resolved.
   All pending calls share the same ``call_type`` within a step.
3. ``mealy_state`` always reflects the *current* state of the Mealy machine
   for this session; it must be updated on every transition.

State portability / resilience
-------------------------------
An ``ExecutionSession`` can be serialised (``to_dict()`` / ``from_dict()``) and
handed to another agent instance so it can resume the session mid-execution.
This is the foundation for agent fail-over and horizontal scaling.

Pending feature — barrier for N concurrent calls (Petri net / MAS level)
--------------------------------------------------------------------------
When parallel tool or delegation calls are introduced, ``pending_calls`` will
hold all dispatched, unresolved calls.  The runtime must wait until
``len(pending_calls) == 0`` before advancing to the next step.  This barrier
should be coordinated at the MAS level (via a Petri-net style mechanism),
NOT by blocking inside the agent process.  This is left for a later iteration.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set


class CallType(Enum):
    """The category of the most recent (or current) external call.

    Used to emit the right Mealy output symbol:
    * ``TOOL``       → ``Output.TOOL_CALL``
    * ``DELEGATION`` → ``Output.DELEGATION_CALL``
    * ``NONE``       — no call in progress (IDLE / REASONING)
    """

    NONE = "none"
    TOOL = "tool"
    DELEGATION = "delegation"


@dataclass
class PendingCall:
    """One in-flight external call (tool or agent delegation).

    ``call_id``   — unique identifier for this call (maps to tool_call_id in
                    OpenAI function-calling format, or a UUID for pattern-driven calls).
    ``call_type`` — TOOL or DELEGATION.
    ``name``      — tool name or delegate agent id.
    ``arguments`` — the arguments sent to the callee.
    ``dispatched_at`` — Unix epoch when the call was dispatched.
    """

    call_id: str
    call_type: CallType
    name: str
    arguments: Dict[str, Any] = field(default_factory=dict)
    dispatched_at: float = field(default_factory=time.time)


@dataclass
class ExecutionSession:
    """Mealy layer execution state for one concurrent agent session.

    One ``ExecutionSession`` is created (or restored) per ``handle_task()``
    invocation when a session_id is available.  Concurrent tasks with different
    session_ids each own their own ``ExecutionSession``, isolated on the agent.

    Fields
    ------
    session_id:
        Unique identifier for this session.  Sourced from the task payload
        (``task["session_id"]``) when available; otherwise a fresh UUID is
        generated.  Mirrors  the ``session_id`` in ``SessionState`` and
        ``AgentState`` so all three can be correlated.

    agent_id:
        The agent executing this session.

    run_id:
        Unique per-invocation identifier (``config["run_id"]`` or UUID).

    mealy_state:
        Current Mealy machine state (string enum value, e.g. ``"idle"``,
        ``"reasoning"``, ``"acting"``).  Using a string rather than the enum
        keeps this serialisable without importing ``mealy_machine`` here.

    step_index / max_steps:
        Step budget: current step and maximum allowed steps.

    input_prompt:
        The user-facing prompt for this invocation.

    dp_state:
        Live ``DPState`` for the active design pattern.  **Session-scoped** —
        isolates concurrent sessions from each other.  ``None`` when no
        design pattern is registered.

    pending_calls:
        In-flight external calls dispatched but not yet resolved.
        Empty at step boundaries.  Populated when the pattern issues a
        ``tool`` or ``delegation`` action; cleared when the result arrives.

    completed_calls:
        Resolved calls from this session (append-only).  Available for
        observability and post-step analysis.

    variables:
        Free-form scratch state for the active design pattern
        (moved out of ``AgentState.variables`` to be session-scoped).

    delegated_context:
        Shared context forwarded by the orchestrator when this agent is a
        delegee.  Injected into the system prompt by the runtime.

    messages:
        The LLM conversation context (list of ``{role, content}`` dicts).
        Maintained here (rather than as a local variable in ``handle_task()``)
        so the session can be resumed after a failure or handed off.

    token_usage:
        Accumulated token counts for this session invocation.

    created_at / updated_at:
        Unix epoch timestamps for traceability.
    """

    session_id: str
    agent_id: str
    run_id: str

    # --- Mealy machine ---
    mealy_state: str = "idle"   # matches MealyMachine.AgentState value

    # --- Step budget ---
    step_index: int = 0
    max_steps: int = 1

    # --- Task ---
    input_prompt: "Content" = ""  # str or List[ContentPart] for multimodal

    # --- Design pattern state (session-scoped, not agent-scoped) ---
    dp_state: Optional[Any] = None

    # --- In-flight call tracking ---
    pending_calls: List[PendingCall] = field(default_factory=list)
    completed_calls: List[Dict[str, Any]] = field(default_factory=list)

    # --- Parallel call barrier ---
    #
    # A barrier groups a set of call IDs that must all resolve before the
    # session may advance to the next Mealy transition (BARRIER_COMPLETE).
    # This allows N parallel tool/delegation calls to be dispatched in one
    # step and treated as a single logical unit by the reasoning loop.
    #
    # Lifecycle:
    #   1. open_barrier(call_ids) — declare the set at dispatch time; returns barrier_id
    #   2. add_barrier_result(call_id, result) — register results as they arrive
    #   3. barrier_satisfied() — True when all IDs have results
    #   4. close_barrier() — consume and reset (called after BARRIER_COMPLETE)
    #
    # ``barrier_id`` is a stable UUID assigned to the whole parallel batch.
    # It is propagated into each ``tool_call_start`` KG event so the trajectory
    # renderer can identify co-dispatched calls from the KG alone — no
    # timestamp heuristics needed.
    #
    # The barrier state is **transient** (step-scoped) and is intentionally
    # excluded from to_dict / from_dict serialisation.  A resumed session
    # restarts its current step with an empty barrier.
    barrier_call_ids: Set[str] = field(default_factory=set)
    barrier_results: Dict[str, Any] = field(default_factory=dict)
    barrier_order: List[str] = field(default_factory=list)  # original dispatch order
    barrier_id: Optional[str] = None  # stable UUID for this parallel batch; None when inactive

    # --- DP scratch state ---
    variables: Dict[str, Any] = field(default_factory=dict)

    # --- Delegation context from orchestrator ---
    delegated_context: Dict[str, Any] = field(default_factory=dict)

    # --- LLM conversation context ---
    #
    # Storing messages here (instead of as a local in handle_task) is the key
    # enabler for session resumability: any agent that receives this session
    # object already has the complete conversation context.
    messages: List[Dict[str, Any]] = field(default_factory=list)

    # --- Token accounting ---
    token_usage: Dict[str, int] = field(default_factory=lambda: {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
    })

    # --- Suspension / interrupt state ---
    #
    # paused:           set by session.pause(); the step loop checks this flag
    #                   at the top of each iteration and suspends gracefully.
    # interrupt_reason: set by session.interrupt(reason); signals a policy-based
    #                   soft stop (budget, max_steps).  Non-None → status="interrupted".
    # parallel_pending: number of in-flight parallel tool results still expected.
    #                   Decremented by the runtime as each result arrives.
    #                   0  → single-tool (ACTING) or all done.
    #                   >0 → barrier is open (COLLECTING).
    paused: bool = False
    interrupt_reason: Optional[str] = None
    parallel_pending: int = 0

    # --- Tracing ---
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @property
    def is_delegated(self) -> bool:
        """True when this session has an orchestrator-supplied delegated_context."""
        return bool(self.delegated_context)

    def dispatch_call(
        self,
        name: str,
        call_type: CallType,
        arguments: Optional[Dict[str, Any]] = None,
        call_id: Optional[str] = None,
    ) -> PendingCall:
        """Record a newly dispatched external call as pending.

        Args:
            name:      Tool name or delegate agent id.
            call_type: TOOL or DELEGATION.
            arguments: Call arguments.
            call_id:   Optional explicit id (e.g. OpenAI tool_call_id).
                       Defaults to a fresh UUID.

        Returns:
            The created ``PendingCall``.
        """
        pending = PendingCall(
            call_id=call_id or str(uuid.uuid4()),
            call_type=call_type,
            name=name,
            arguments=arguments or {},
        )
        self.pending_calls.append(pending)
        self.updated_at = time.time()
        return pending

    def resolve_call(self, call_id: str, result: Any) -> Optional[PendingCall]:
        """Mark a pending call as resolved and move it to completed_calls.

        Args:
            call_id: The id of the call to resolve.
            result:  The result returned by the callee.

        Returns:
            The resolved ``PendingCall``, or ``None`` if not found.
        """
        for i, call in enumerate(self.pending_calls):
            if call.call_id == call_id:
                self.pending_calls.pop(i)
                self.completed_calls.append({
                    "call_id": call_id,
                    "call_type": call.call_type.value,
                    "name": call.name,
                    "arguments": call.arguments,
                    "result": result,
                    "resolved_at": time.time(),
                })
                self.updated_at = time.time()
                return call
        return None

    def has_pending(self) -> bool:
        """True when there are unresolved in-flight calls."""
        return len(self.pending_calls) > 0

    def touch(self) -> None:
        """Update the ``updated_at`` timestamp."""
        self.updated_at = time.time()

    # ------------------------------------------------------------------
    # Suspension helpers
    # ------------------------------------------------------------------

    def pause(self) -> None:
        """Request a graceful suspension of the step loop.

        The runtime checks ``self.paused`` at the top of each step iteration
        and breaks out of the loop without emitting an error.  This is the
        debugger / HITL (human-in-the-loop) entry point.

        A paused session enters ``AgentState.PAUSED`` in the Mealy model.  It
        can be resumed by calling :meth:`resume` and resubmitting the task.
        """
        self.paused = True
        self.mealy_state = "paused"
        self.updated_at = time.time()

    def resume(self) -> None:
        """Clear the pause flag and return the session to REASONING.

        The caller is responsible for re-entering the step loop (e.g. by
        resubmitting the task to ``handle_task()``).
        """
        self.paused = False
        self.mealy_state = "reasoning"
        self.updated_at = time.time()

    def interrupt(self, reason: str) -> None:
        """Record a policy-based soft stop.

        Unlike a hard error, an interrupt preserves the partial conversation
        context.  The runtime catches this and returns ``status="interrupted"``
        to the caller instead of routing to ``AgentState.ERROR``.

        Args:
            reason: Human-readable description of why the run was interrupted
                    (e.g. ``"Budget exhausted: tokens — used 5000 / limit 5000"``).
        """
        self.interrupt_reason = reason
        self.mealy_state = "interrupted"
        self.updated_at = time.time()

    # ------------------------------------------------------------------
    # Parallel call barrier
    # ------------------------------------------------------------------

    def open_barrier(self, call_ids: List[str]) -> str:
        """Declare the set of call IDs that must all resolve before BARRIER_COMPLETE.

        Call this just before dispatching N parallel tool/delegation calls so that
        the session knows exactly what it is waiting for.

        Returns:
            A stable UUID string (``barrier_id``) that identifies this parallel
            batch.  Callers should pass it into each tool call context so the
            observability plugin can embed it in ``tool_call_start`` KG events.
        """
        self.barrier_id = str(uuid.uuid4())
        self.barrier_call_ids = set(call_ids)
        self.barrier_order = list(call_ids)
        self.barrier_results = {}
        return self.barrier_id

    def add_barrier_result(self, call_id: str, result: Any) -> None:
        """Register the result for one barrier call as it arrives."""
        self.barrier_results[call_id] = result

    def barrier_satisfied(self) -> bool:
        """True when every call declared in ``open_barrier`` has a result."""
        return bool(self.barrier_call_ids) and self.barrier_call_ids.issubset(
            self.barrier_results
        )

    def close_barrier(self) -> List[Dict[str, Any]]:
        """Consume the barrier and return results in original dispatch order.

        Resets all barrier fields so the session is ready for the next batch.
        Should be called after the BARRIER_COMPLETE Mealy transition is fired.

        Returns:
            Ordered list of ``{"call_id": str, "result": Any}`` dicts.
        """
        ordered = [
            {"call_id": cid, "result": self.barrier_results.get(cid)}
            for cid in self.barrier_order
        ]
        self.barrier_call_ids = set()
        self.barrier_results = {}
        self.barrier_order = []
        self.barrier_id = None
        return ordered

    # ------------------------------------------------------------------
    # Serialisation (for state portability / resilience)
    # ------------------------------------------------------------------

    def to_dict(self) -> Dict[str, Any]:
        """Serialise the session state to a plain dict (JSON-safe).

        The ``dp_state`` field is intentionally excluded from serialisation
        because ``DPState`` objects are not guaranteed to be JSON-serialisable
        (they reference callbacks, etc.).  Resuming a session from another
        agent restarts the DP from its initial state for the current step.
        Extend this method when serialisable DPState support is required.
        """
        return {
            "session_id": self.session_id,
            "agent_id": self.agent_id,
            "run_id": self.run_id,
            "mealy_state": self.mealy_state,
            "step_index": self.step_index,
            "max_steps": self.max_steps,
            "input_prompt": self.input_prompt,
            "pending_calls": [
                {
                    "call_id": c.call_id,
                    "call_type": c.call_type.value,
                    "name": c.name,
                    "arguments": c.arguments,
                    "dispatched_at": c.dispatched_at,
                }
                for c in self.pending_calls
            ],
            "completed_calls": self.completed_calls,
            "variables": self.variables,
            "delegated_context": self.delegated_context,
            "messages": self.messages,
            "token_usage": self.token_usage,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "paused": self.paused,
            "interrupt_reason": self.interrupt_reason,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ExecutionSession":
        """Restore an ``ExecutionSession`` from a serialised dict.

        The ``dp_state`` is always ``None`` on restore — the runtime will
        re-initialise it via ``pattern.start()`` on the first step.
        """
        session = cls(
            session_id=data["session_id"],
            agent_id=data["agent_id"],
            run_id=data["run_id"],
            mealy_state=data.get("mealy_state", "idle"),
            step_index=data.get("step_index", 0),
            max_steps=data.get("max_steps", 1),
            input_prompt=data.get("input_prompt", ""),
            variables=data.get("variables", {}),
            delegated_context=data.get("delegated_context", {}),
            messages=data.get("messages", []),
            token_usage=data.get("token_usage", {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
            }),
            created_at=data.get("created_at", time.time()),
            updated_at=data.get("updated_at", time.time()),
            paused=data.get("paused", False),
            interrupt_reason=data.get("interrupt_reason"),
        )
        for c in data.get("pending_calls", []):
            session.pending_calls.append(PendingCall(
                call_id=c["call_id"],
                call_type=CallType(c["call_type"]),
                name=c["name"],
                arguments=c.get("arguments", {}),
                dispatched_at=c.get("dispatched_at", time.time()),
            ))
        session.completed_calls = data.get("completed_calls", [])
        return session

    def __repr__(self) -> str:
        return (
            f"ExecutionSession(session_id={self.session_id!r}, "
            f"agent_id={self.agent_id!r}, "
            f"mealy_state={self.mealy_state!r}, "
            f"step={self.step_index}/{self.max_steps}, "
            f"pending={len(self.pending_calls)})"
        )
