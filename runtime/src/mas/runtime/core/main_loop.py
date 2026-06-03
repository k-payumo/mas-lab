# LAYER: L1 — Mealy Machine Core  (OS analogue: Kernel / Scheduler)
# -------------------------------------------------------------------
# AgentMainLoop: minimal event dispatcher that orchestrates the Mealy
# machine without containing any pattern logic (no ReAct, no CoT, etc.).
#
# Responsibilities (exhaustive list — nothing else belongs here):
#   1. Lifecycle management  — startup, shutdown, signal handling
#   2. Event dispatch        — receive events, route to machines
#   3. State machine execution — advance composer, track transitions
#   4. Hook invocation       — call L2 HookPlane at transition boundaries
#   5. Error recovery        — catch faults, transition to ERROR state
#
# What the main loop does NOT do (implemented by L4 plugins):
#   - LLM reasoning (Design Pattern plugins: ReAct, CoT, Planning)
#   - Tool selection / execution (ToolContract plugins)
#   - Prompt construction (PromptContract plugins)
#   - Memory management (MemoryContract plugins)
#
# Reference: §2 (Main Loop), §3 (Mealy Machine) in
# docs/RUNTIME_ARCHITECTURE_REFERENCE.md
# Reference: §16.1 in paper-agent-runtime-cais26/notes/formal_governance_and_ops.md

from __future__ import annotations

import logging
import signal
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .hook_plane import HookPlane
from .mealy_composition import MealyComposer, ParallelMealyComposer
from .mealy_machine import (
    AgentState,
    Input,
    Output,
    TransitionContext,
    create_standard_agent_machine,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Event: the discrete inputs that drive the Mealy machine
# ---------------------------------------------------------------------------

@dataclass
class Event:
    """A discrete input event fed to the main loop.

    ``type``     maps to an :class:`~.mealy_machine.Input` symbol.
    ``payload``  carries the raw data (LLM response text, tool result dict,
                 user message string, etc.) — interpreted by L4 plugins only.
    ``metadata`` optional routing / tracing data (session_id, span_id, …).
    """

    type: Input
    payload: Any = None
    metadata: Dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# AgentMainLoop
# ---------------------------------------------------------------------------

class AgentMainLoop:
    """Minimal main loop — pure orchestrator of the Mealy composer.

    Usage
    -----
    The simplest integration: pass a single :class:`~.mealy_machine.MealyMachine`
    (wrapped in :class:`~.mealy_composition.ParallelMealyComposer`) and a
    callable ``event_source`` that yields :class:`Event` objects::

        loop = AgentMainLoop.from_agent(agent)
        loop.start()   # blocks; call loop.stop() from another thread or hook

    TypeB plugins (sub-Mealy) register their own machines at agent startup via
    :meth:`register_machine`, extending the parallel composition::

        loop.register_machine("governance", my_governance_machine)

    Replacing the composition strategy
    ------------------------------------
    Pass a custom :class:`~.mealy_composition.MealyComposer` at construction
    time to swap the strategy::

        product_composer = ProductMealyComposer()
        product_composer.add_machine("base", create_standard_agent_machine())
        product_composer.build()
        loop = AgentMainLoop(agent=agent, composer=product_composer)
    """

    def __init__(
        self,
        agent: Any,
        composer: Optional[MealyComposer] = None,
        hook_plane: Optional[HookPlane] = None,
    ) -> None:
        self.agent = agent
        self.hook_plane = hook_plane or HookPlane()

        # Default: parallel composition with one base machine
        if composer is None:
            self.composer: MealyComposer = ParallelMealyComposer()
            self.composer.add_machine("base", create_standard_agent_machine())
        else:
            self.composer = composer

        self._running = False

    # -- Convenience constructor -------------------------------------------

    @classmethod
    def from_agent(
        cls,
        agent: Any,
        composer: Optional[MealyComposer] = None,
    ) -> "AgentMainLoop":
        """Create a main loop wired to an existing agent's hook_plane (if any)."""
        hook_plane = getattr(agent, "hook_plane", None)
        return cls(agent=agent, composer=composer, hook_plane=hook_plane)

    # -- TypeB plugin integration ------------------------------------------

    def register_machine(
        self,
        machine_id: str,
        machine: Any,  # MealyMachine
    ) -> None:
        """Register an additional Mealy machine (from a TypeB plugin).

        Called by TypeB (sub-Mealy) plugins during ``attach_agent``::

            class GovernancePlugin(TypeBPlugin):
                def attach_agent(self, agent):
                    super().attach_agent(agent)
                    if hasattr(agent, "_main_loop"):
                        agent._main_loop.register_machine("governance", self.machine)
        """
        self.composer.add_machine(machine_id, machine)
        logger.debug("AgentMainLoop: registered machine '%s'", machine_id)

    # -- Main loop ---------------------------------------------------------

    def start(self) -> None:
        """Start the main loop (blocking).

        Registers signal handlers for SIGTERM / SIGINT for graceful shutdown.
        Runs until a terminal state is reached or :meth:`stop` is called.
        """
        self._running = True
        self.composer.reset()

        signal.signal(signal.SIGTERM, self._handle_shutdown)
        signal.signal(signal.SIGINT, self._handle_shutdown)

        # L2: pre-execution hook
        self.hook_plane.check_control({"event": "pre_execution"}, agent_id=self.agent.agent_id)

        try:
            while self._running:
                event = self._wait_for_event()
                if event is None:
                    break

                self._process_event(event)

                # Check if any machine has reached a terminal state
                states = self.composer.current_states
                if any(
                    s in {AgentState.TERMINATED, AgentState.ERROR}
                    for s in states.values()
                ):
                    self._running = False

        except Exception:
            logger.exception("AgentMainLoop: unhandled exception — transitioning to ERROR")
            self._process_event(Event(type=Input.ERROR_SIGNAL))
        finally:
            self.hook_plane.check_control(
                {"event": "post_execution"},
                agent_id=self.agent.agent_id,
            )

    def stop(self) -> None:
        """Request graceful shutdown (thread-safe)."""
        self._running = False

    def send_event(self, event: Event) -> List[Any]:
        """Process a single event synchronously and return the outputs.

        This is the push-based alternative to the blocking :meth:`start` loop.
        Useful for integration tests and controller-driven step execution.
        """
        return self._process_event(event)

    # -- Internal -----------------------------------------------------------

    def _process_event(self, event: Event) -> List[Any]:
        """Advance all Mealy machines by one event and invoke L2 hooks."""
        context = TransitionContext(
            agent_id=self.agent.agent_id,
            current_input=event.payload,
            metadata=event.metadata,
        )

        # L2 pre-action hook (before state transition)
        self.hook_plane.pre_input(event.payload, event_type=event.type.value)

        previous_states = dict(self.composer.current_states)

        # L1 core: advance of all machines
        results = self.composer.step(event.type, context)

        # L2 post-result and write_state hooks (after transition)
        for machine_id, new_state, output in results:
            old_state = previous_states.get(machine_id)
            logger.debug(
                "AgentMainLoop [%s]: %s + %s → %s / %s",
                machine_id,
                old_state,
                event.type.value,
                new_state.value,
                output.value,
            )

            if output in {Output.TOOL_CALL, Output.AUTHORIZATION_REQUEST}:
                self.hook_plane.pre_action(
                    {"output": output.value},
                    machine_id=machine_id,
                    from_state=old_state.value if old_state else None,
                    to_state=new_state.value,
                )
            elif output in {Output.AGENT_RESPONSE, Output.AUDIT_LOG}:
                self.hook_plane.post_result(
                    {"output": output.value},
                    machine_id=machine_id,
                    to_state=new_state.value,
                )
            elif output in {Output.PAUSE_EXECUTION, Output.ABORT_EXECUTION}:
                self.hook_plane.check_control(
                    {"output": output.value},
                    machine_id=machine_id,
                    to_state=new_state.value,
                )

            self.hook_plane.write_state(
                {"state": new_state.value},
                machine_id=machine_id,
                agent_id=self.agent.agent_id,
            )

        return [(mid, ns, out) for mid, ns, out in results]

    def _wait_for_event(self) -> Optional[Event]:
        """Wait for the next event from the agent's event queue.

        The implementation depends on the deployment mode:
        - CLI / local: polls the agent's inbox queue
        - Remote mode: blocks on a network message queue
        - Controller mode: receives IPC signals

        Returns ``None`` when no event source is available (loop exits).
        """
        # Delegate to the agent — it knows how to receive events for its
        # deployment mode (local queue, network, etc.).
        recv = getattr(self.agent, "recv_event", None)
        if recv is None:
            return None
        return recv()

    def _handle_shutdown(self, signum: int, frame: Any) -> None:
        """Signal handler for SIGTERM / SIGINT."""
        logger.info("AgentMainLoop: shutdown signal %d received", signum)
        self.stop()
        self._process_event(Event(type=Input.SHUTDOWN))
