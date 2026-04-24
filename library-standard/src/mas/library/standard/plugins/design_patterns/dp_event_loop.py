"""EventLoopDP — Persistent event-driven design pattern.

This DP implements the "reactive chatbot / channel listener" pattern:

  WAIT_EVENT → (inbox event) → DECIDE → ACT → OBSERVE → WAIT_EVENT → ...

The loop continues indefinitely (ω-regular trace) until the session is
explicitly closed via ``close_session()`` or until ``max_turns`` is reached.

This is the correct pattern for:
- Chat assistants with persistent session (OpenClaw-style)
- Sensor-driven agents (IoT, cron, webhook)
- Peer-to-peer agent collaboration (TransportContract messages)

Design principle
----------------
All three async signal sources (sensor, operator steer, peer agent message)
are routed through the same ``on_inbox_event()`` hook inherited from
``DesignPatternContract``, making EventLoopDP the minimal-overhead composition
of SensorContract + ControlContract + TransportContract.

The ``WAIT_EVENT`` phase is NOT ``FINALIZE``:
- ``should_continue()`` returns True during ``WAIT_EVENT``
- The session remains alive; memory and history are preserved
- The Mealy machine is in IDLE state, polling the inbox each tick

Formal property
---------------
A well-formed EventLoopDP satisfies the liveness property:

    □ (inbox_nonempty → ◇ response)

i.e. "whenever the inbox is non-empty, the agent eventually responds."
This is an ω-regular liveness property, not the finite termination property
of classical DPs.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from mas.runtime.contracts.dp_contract import (
    DesignPatternContract,
    DPAction,
    DPPhase,
    DPState,
)
from ..core_plugins import TypeDPlugin


class EventLoopDP(TypeDPlugin, DesignPatternContract):
    """Persistent event-loop design pattern.

    Registered as a TypeD (TRANSFORMATION-phase) plugin.

    Parameters
    ----------
    max_turns:
        Optional ceiling on the number of completed turns (sensor event →
        response cycles). ``None`` means unlimited. Useful for tests and cost
        capping in headless scenarios.
    poll_timeout_ms:
        How long (ms) the runtime poll loop should sleep between inbox checks
        when ``WAIT_EVENT`` is active.  This is a hint to the runtime; the DP
        does not implement the sleep itself.
    system_prompt:
        Optional static system prompt injected before each LLM call.
    """

    dp_id: str = "dp:event_loop@v1"
    plugin_id: str = "dp:event_loop@v1"

    def __init__(
        self,
        max_turns: Optional[int] = None,
        poll_timeout_ms: int = 500,
        system_prompt: str = "You are a helpful assistant.",
    ) -> None:
        self.max_turns = max_turns
        self.poll_timeout_ms = poll_timeout_ms
        self.system_prompt = system_prompt

    # ------------------------------------------------------------------
    # DesignPatternContract — required abstract methods
    # ------------------------------------------------------------------

    def start(self, context: Dict[str, Any]) -> DPState:
        """Initialise state in WAIT_EVENT phase.

        The agent starts idle, waiting for the first inbox event.  If a
        ``task`` key is present in ``context``, it is stored as an initial
        system directive injected before the first LLM call.
        """
        initial_directive = context.get("task", "")
        return DPState(
            dp_id=self.dp_id,
            current_phase=DPPhase.WAIT_EVENT,
            step_id=0,
            memory={
                "turns": 0,
                "closed": False,
                "conversation": [],
                "steering_prefix": (
                    [initial_directive] if initial_directive else []
                ),
            },
            trace_id=context.get("trace_id"),
            task_id=context.get("task_id"),
            session_id=context.get("session_id"),
            metadata={"system_prompt": self.system_prompt},
        )

    def next_action(
        self,
        state: DPState,
        input_data: Dict[str, Any],
    ) -> DPAction:
        """Return the next action based on current phase.

        Phase routing
        -------------
        WAIT_EVENT
            Caller promises inbox was polled and event was placed in
            ``input_data["event"]`` (or None if empty).  Returns a
            ``wait`` action (no LLM call) when no event is present, or
            routes to ``on_inbox_event()`` when an event is available.

        DECIDE
            Assemble the prompt from conversation history + steering prefix
            and return an ``llm_call`` action.  The runtime will fire the
            LLM and then call ``on_action_result`` with the response.

        OBSERVE
            Record the assistant turn, increment the turn counter, and
            transition back to WAIT_EVENT.

        INTERRUPT
            Steer directive arrived mid-DECIDE.  Prepend to steering prefix
            and re-enter DECIDE.
        """
        phase = state.current_phase

        if phase == DPPhase.WAIT_EVENT:
            event = input_data.get("event")
            if event is None:
                # Inbox empty — stay idle
                return DPAction(
                    action_type="wait",
                    phase=DPPhase.WAIT_EVENT,
                    content=None,
                    metadata={"poll_timeout_ms": self.poll_timeout_ms},
                )
            # Route event through unified inbox hook
            event_type = input_data.get("event_type", "sensor:text")
            source = input_data.get("source", "unknown")
            return self.on_inbox_event(state, event_type, event, source=source)

        if phase == DPPhase.DECIDE:
            # Build prompt and request LLM call
            prompt = self._build_prompt(state)
            return DPAction(
                action_type="llm_call",
                phase=DPPhase.DECIDE,
                content=prompt,
                metadata={"system_prompt": self.system_prompt},
            )

        if phase == DPPhase.OBSERVE:
            # Record assistant reply and cycle back to WAIT_EVENT
            reply = input_data.get("content", "")
            state.memory["conversation"].append(
                {"role": "assistant", "content": reply}
            )
            state.memory["turns"] = state.memory.get("turns", 0) + 1
            state.step_id += 1
            state.current_phase = DPPhase.WAIT_EVENT
            return DPAction(
                action_type="internal",
                phase=DPPhase.WAIT_EVENT,
                content=reply,
                metadata={"turn": state.memory["turns"]},
            )

        if phase == DPPhase.INTERRUPT:
            # Steer arrived mid-reasoning: re-enter DECIDE with updated prefix
            # (on_inbox_event already appended the directive to steering_prefix)
            state.current_phase = DPPhase.DECIDE
            return DPAction(
                action_type="llm_call",
                phase=DPPhase.DECIDE,
                content=self._build_prompt(state),
                metadata={"interrupted": True},
            )

        if phase == DPPhase.FINALIZE:
            return DPAction(
                action_type="final",
                phase=DPPhase.FINALIZE,
                content=f"Session closed after {state.memory.get('turns', 0)} turns.",
                metadata={"session_id": state.session_id},
            )

        # Fallback: unknown phase → finalize gracefully
        state.current_phase = DPPhase.FINALIZE
        return DPAction(
            action_type="final",
            phase=DPPhase.FINALIZE,
            content=None,
            metadata={"phase_fallback": str(phase)},
        )

    def on_action_result(
        self,
        state: DPState,
        action: DPAction,
        result: Dict[str, Any],
    ) -> DPState:
        """Process the result of an LLM call or tool call.

        For EventLoopDP, LLM responses transition to OBSERVE.
        Tool call results are appended to conversation history and remain in
        DECIDE (the agent may call more tools before replying).
        """
        result_type = result.get("type", "llm_response")

        if result_type == "llm_response":
            content = result.get("content", "")
            state.memory["conversation"].append(
                {"role": "assistant_draft", "content": content}
            )
            state.current_phase = DPPhase.OBSERVE
            return state

        if result_type == "tool_result":
            tool_name = result.get("tool_name", "unknown")
            tool_output = result.get("output", "")
            state.memory["conversation"].append(
                {"role": "tool", "name": tool_name, "content": str(tool_output)}
            )
            state.current_phase = DPPhase.DECIDE
            return state

        return state

    def should_continue(self, state: DPState) -> bool:
        """Return True while the session is alive.

        The loop continues until:
        - ``state.memory["closed"]`` is set to True (explicit close), or
        - ``max_turns`` ceiling is reached.

        Crucially, ``WAIT_EVENT`` alone does NOT stop the loop.
        """
        if state.memory.get("closed", False):
            return False
        if self.max_turns is not None:
            turns = state.memory.get("turns", 0)
            if turns >= self.max_turns:
                state.current_phase = DPPhase.FINALIZE
                return False
        return True

    def finalize(self, state: DPState) -> Dict[str, Any]:
        """Close the session and return a summary."""
        state.current_phase = DPPhase.FINALIZE
        return {
            "dp_id": self.dp_id,
            "session_id": state.session_id,
            "turns_completed": state.memory.get("turns", 0),
            "conversation_length": len(state.memory.get("conversation", [])),
        }

    # ------------------------------------------------------------------
    # Optional hooks — override on_inbox_event for steer/INTERRUPT routing
    # ------------------------------------------------------------------

    def on_inbox_event(
        self,
        state: DPState,
        event_type: str,
        payload: Any,
        source: str = "unknown",
    ) -> DPAction:
        """Route inbox events with EventLoopDP-specific INTERRUPT semantics.

        Extends the base class default:
        - ``steer`` during DECIDE/ACT → ``INTERRUPT`` phase (disruptive)
        - ``steer`` during ``WAIT_EVENT`` → non-interrupting prefix (base default)
        - ``sensor:*`` / ``agent:*`` → new user turn → DECIDE (base default)
        """
        if event_type == "steer" and state.current_phase in (
            DPPhase.DECIDE,
            DPPhase.ACT,
        ):
            # Interrupting steer: prepend and re-enter DECIDE via INTERRUPT
            directive = payload if isinstance(payload, str) else str(payload)
            state.memory.setdefault("steering_prefix", []).append(directive)
            state.current_phase = DPPhase.INTERRUPT
            return DPAction(
                action_type="llm_call",
                phase=DPPhase.INTERRUPT,
                content=self._build_prompt(state),
                metadata={"steered": True, "source": source},
            )
        # All other cases: delegate to base class default
        action = super().on_inbox_event(state, event_type, payload, source=source)
        # After base class transitions to DECIDE, record event in conversation
        if state.current_phase == DPPhase.DECIDE:
            content = action.content or ""
            state.memory.setdefault("conversation", []).append(
                {"role": "user", "content": content, "source": source}
            )
        return action

    def close_session(self, state: DPState) -> None:
        """Programmatically close the session (signal should_continue → False)."""
        state.memory["closed"] = True
        state.current_phase = DPPhase.FINALIZE

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _build_prompt(self, state: DPState) -> str:
        """Assemble the full prompt from conversation history + steering prefix."""
        parts: List[str] = []

        # Prepend any accumulated steering directives as system amendments
        prefixes = state.memory.get("steering_prefix", [])
        if prefixes:
            parts.append("[System amendment] " + " | ".join(prefixes))
            # Consume directives (they are one-shot)
            state.memory["steering_prefix"] = []

        # Conversation history (last N turns to avoid context overflow)
        convo = state.memory.get("conversation", [])
        for turn in convo[-20:]:  # keep last 20 entries
            role = turn.get("role", "user")
            content = turn.get("content", "")
            if role in ("user",):
                parts.append(f"User: {content}")
            elif role in ("assistant", "assistant_draft"):
                parts.append(f"Assistant: {content}")
            elif role == "tool":
                parts.append(f"Tool({turn.get('name', '?')}): {content}")

        return "\n".join(parts)
