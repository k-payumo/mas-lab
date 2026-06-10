"""SessionMachine — Mealy Machine for SessionContract (Infrastructure Layer)

LAYER: L0-L1 — Infrastructure (execution lifecycle, checkpointing)

The SessionContract governs agent execution lifecycle:
  - Begin: start_session → session_id
  - Checkpoint: save_state → ack
  - Restore: session_id → state
  - End: finalize_session → summary

States
======
- IDLE: No session active
- ACTIVE: Session running
- CHECKPOINTING: Saving state snapshot
- RESTORING: Loading state from snapshot
- FINALIZING: Session ending, cleanup in progress
- DONE: Session complete
- ERROR: Session failure (storage error, corruption)

Inputs
======
Session lifecycle events:
- start_session: Agent begins execution
- checkpoint_request: Agent requests state save
- restore_request: Agent requests state load
- finalize_session: Agent ends execution
- storage_error: Checkpoint/restore failed

Outputs
======
- CREATE_SESSION: Initialize new session
- SAVE_CHECKPOINT: Write state snapshot
- LOAD_CHECKPOINT: Read state snapshot
- FINALIZE: Cleanup resources
- EMIT_SESSION_ID: Return session identifier
- EMIT_STATE: Return restored state
- EMIT_SUMMARY: Return session summary
- EMIT_ERROR: Return error (fail-open)
- NO_OUTPUT: Silent checkpoint

Formal Properties
=================

Determinism: ∀ (state, input, session_id), unique (checkpoint, metadata).
Verified by:
  1. No side-effects in guards (session config immutable)
  2. Deterministic checkpoint format (reproducible snapshots)
  3. Same state → same checkpoint bytes

Persistence contract: checkpointing ONLY if:
  - Storage backend available
  - State is serializable
  - Quota not exceeded

Fail-open: session failures (checkpoint failed, restore failed) never crash agent.
Always return ERROR output, agent can continue without checkpointing.

Reference: §2 of contracts/DESIGN_SPACE.md (Infrastructure)
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict

from mas.runtime.core.mealy_machine import (
    AgentState,
    Input,
    MealyMachine,
    Output,
    TransitionContext,
)


class SessionState(Enum):
    """States of the session machine."""
    
    IDLE = "idle"
    ACTIVE = "active"
    CHECKPOINTING = "checkpointing"
    RESTORING = "restoring"
    FINALIZING = "finalizing"
    DONE = "done"
    ERROR = "error"


class SessionOutput(Enum):
    """Outputs of the session machine."""
    
    CREATE_SESSION = "create_session"
    SAVE_CHECKPOINT = "save_checkpoint"
    LOAD_CHECKPOINT = "load_checkpoint"
    FINALIZE = "finalize"
    EMIT_SESSION_ID = "emit_session_id"
    EMIT_STATE = "emit_state"
    EMIT_SUMMARY = "emit_summary"
    EMIT_ERROR = "emit_error"
    NO_OUTPUT = "no_output"


def create_session_machine(checkpointing: bool = True) -> MealyMachine:
    """Create the session Mealy machine.
    
    Implements the session lifecycle policy:
    1. IDLE → ACTIVE on start_session
    2. ACTIVE → CHECKPOINTING on checkpoint_request (if enabled)
    3. CHECKPOINTING → ACTIVE on checkpoint saved
    4. ACTIVE → FINALIZING on finalize_session
    5. FINALIZING → DONE on cleanup complete
    6. DONE → IDLE (ready for next session)
    7. IDLE → RESTORING on restore_request
    8. RESTORING → ACTIVE on state loaded
    9. Any state → ERROR on storage_error
    
    All transitions are *pure* functions with no side-effects.
    The actual checkpoint I/O is handled by SessionProvider,
    which interprets the SAVE_*/LOAD_* outputs.
    
    Args:
        checkpointing: Enable checkpointing (disable for stateless agents)
    
    Returns:
        MealyMachine implementing SessionContract
    """
    machine = MealyMachine(
        states={SessionState.IDLE, SessionState.ACTIVE, SessionState.CHECKPOINTING,
                SessionState.RESTORING, SessionState.FINALIZING, SessionState.DONE,
                SessionState.ERROR},
        initial_state=SessionState.IDLE,
    )
    
    def always_true(context: TransitionContext) -> bool:
        """Guard that always enables (no condition)."""
        return True
    
    def storage_available(context: TransitionContext) -> bool:
        """Guard: checkpoint storage is reachable."""
        return context.get("storage_ok", True)
    
    def is_checkpointing_enabled(context: TransitionContext) -> bool:
        """Guard: checkpointing is enabled."""
        return checkpointing
    
    def state_serializable(context: TransitionContext) -> bool:
        """Guard: current state can be serialized."""
        state = context.get("current_state", {})
        # Check for non-serializable objects (lambdas, file handles, etc.)
        # Simplified: assume serializable unless explicitly marked
        return state.get("serializable", True)
    
    # Transition: IDLE → ACTIVE on start_session
    machine.add_transition(
        from_state=SessionState.IDLE,
        input_symbol=Input.USER_MESSAGE,  # placeholder for start_session
        to_state=SessionState.ACTIVE,
        output_symbol=SessionOutput.CREATE_SESSION,
        guard=always_true,
    )
    
    # Transition: ACTIVE → CHECKPOINTING on checkpoint_request (if enabled)
    machine.add_transition(
        from_state=SessionState.ACTIVE,
        input_symbol=Input.BARRIER_COMPLETE,  # placeholder for checkpoint_request
        to_state=SessionState.CHECKPOINTING,
        output_symbol=SessionOutput.SAVE_CHECKPOINT,
        guard=lambda ctx: is_checkpointing_enabled(ctx) and storage_available(ctx) and state_serializable(ctx),
    )
    
    # Transition: ACTIVE → ACTIVE (skip checkpoint if disabled/unavailable)
    machine.add_transition(
        from_state=SessionState.ACTIVE,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=SessionState.ACTIVE,
        output_symbol=Output.NO_OUTPUT,
        guard=lambda ctx: not (is_checkpointing_enabled(ctx) and storage_available(ctx)),
    )
    
    # Transition: CHECKPOINTING → ACTIVE on save complete
    machine.add_transition(
        from_state=SessionState.CHECKPOINTING,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=SessionState.ACTIVE,
        output_symbol=Output.NO_OUTPUT,
        guard=always_true,
    )
    
    # Transition: ACTIVE → FINALIZING on finalize_session
    machine.add_transition(
        from_state=SessionState.ACTIVE,
        input_symbol=Input.LLM_RESPONSE,  # placeholder for finalize_session
        to_state=SessionState.FINALIZING,
        output_symbol=SessionOutput.FINALIZE,
        guard=always_true,
    )
    
    # Transition: FINALIZING → DONE on cleanup complete
    machine.add_transition(
        from_state=SessionState.FINALIZING,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=SessionState.DONE,
        output_symbol=SessionOutput.EMIT_SUMMARY,
        guard=always_true,
    )
    
    # Transition: DONE → IDLE (ready for next session)
    machine.add_transition(
        from_state=SessionState.DONE,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=SessionState.IDLE,
        output_symbol=Output.NO_OUTPUT,
        guard=always_true,
    )
    
    # Transition: IDLE → RESTORING on restore_request
    machine.add_transition(
        from_state=SessionState.IDLE,
        input_symbol=Input.BARRIER_COMPLETE,  # placeholder for restore_request
        to_state=SessionState.RESTORING,
        output_symbol=SessionOutput.LOAD_CHECKPOINT,
        guard=storage_available,
    )
    
    # Transition: RESTORING → ACTIVE on state loaded
    machine.add_transition(
        from_state=SessionState.RESTORING,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=SessionState.ACTIVE,
        output_symbol=SessionOutput.EMIT_STATE,
        guard=always_true,
    )
    
    # Transition: RESTORING → ERROR on restore failed
    machine.add_transition(
        from_state=SessionState.RESTORING,
        input_symbol=Input.USER_MESSAGE,  # placeholder for storage_error
        to_state=SessionState.ERROR,
        output_symbol=SessionOutput.EMIT_ERROR,
        guard=always_true,
    )
    
    # Transition: CHECKPOINTING → ERROR on save failed
    machine.add_transition(
        from_state=SessionState.CHECKPOINTING,
        input_symbol=Input.USER_MESSAGE,  # placeholder for storage_error
        to_state=SessionState.ERROR,
        output_symbol=SessionOutput.EMIT_ERROR,
        guard=always_true,
    )
    
    # Transition: ERROR → ACTIVE (recover, continue without checkpoint)
    machine.add_transition(
        from_state=SessionState.ERROR,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=SessionState.ACTIVE,
        output_symbol=Output.NO_OUTPUT,
        guard=always_true,
    )
    
    return machine
