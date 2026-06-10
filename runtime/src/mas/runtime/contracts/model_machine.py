"""ModelMachine — Mealy Machine for ModelContract (Capability Layer)

LAYER: L2-L4 — Capability (LLM inference, completion, embeddings)

The ModelContract governs LLM inference calls:
  - Completion: messages → text response
  - Embeddings: text → vector
  - Classification: text → label + confidence
  - Streaming: messages → SSE stream

States
======
- IDLE: No inference in progress
- VALIDATING: Checking model availability, token budget, rate limits
- CALLING: LLM API call in flight
- STREAMING: Receiving streaming response chunks
- DONE: Response ready
- ERROR: Call failed (timeout, rate limit, invalid response)

Inputs
======
Model lifecycle events:
- llm_call: Agent requests LLM completion
- stream_chunk: Streaming response chunk received
- llm_response: Complete response received
- rate_limit: Rate limit hit, need backoff
- model_timeout: Call exceeded deadline

Outputs
======
- VALIDATE_BUDGET: Check token budget available
- CALL_MODEL: Execute LLM API call
- EMIT_CHUNK: Return streaming chunk
- EMIT_RESPONSE: Return complete response
- EMIT_ERROR: Return error (fail-open)
- BACKOFF: Wait before retry (rate limit)
- NO_OUTPUT: Silent checkpoint

Formal Properties
=================

Determinism: ∀ (state, input, messages), unique (response, usage).
Verified by:
  1. No side-effects in guards (model registry immutable)
  2. Deterministic model selection (no random fallback)
  3. Same messages → same response (with temperature=0)

Budget contract: LLM call ONLY if:
  - Model exists in registry
  - Token budget available (from governance)
  - Rate limit not exceeded

Fail-open: LLM failures (timeout, API error, quota exceeded) never crash agent.
Always return ERROR output with details, agent can retry or skip.

Reference: §5 of contracts/DESIGN_SPACE.md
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


class ModelState(Enum):
    """States of the model machine."""
    
    IDLE = "idle"
    VALIDATING = "validating"
    CALLING = "calling"
    STREAMING = "streaming"
    DONE = "done"
    ERROR = "error"


class ModelOutput(Enum):
    """Outputs of the model machine."""
    
    VALIDATE_BUDGET = "validate_budget"
    CALL_MODEL = "call_model"
    EMIT_CHUNK = "emit_chunk"
    EMIT_RESPONSE = "emit_response"
    EMIT_ERROR = "emit_error"
    BACKOFF = "backoff"
    NO_OUTPUT = "no_output"


def create_model_machine(streaming: bool = False) -> MealyMachine:
    """Create the model Mealy machine.
    
    Implements the model inference policy:
    1. IDLE → VALIDATING on llm_call
    2. VALIDATING → CALLING if budget OK, model available
    3. VALIDATING → ERROR if budget exhausted or model not found
    4. CALLING → STREAMING (if streaming=True) or DONE (if streaming=False)
    5. STREAMING → STREAMING on stream_chunk (emit each chunk)
    6. STREAMING → DONE on llm_response (streaming complete)
    7. DONE → IDLE after emitting response
    8. ERROR → IDLE after backoff (rate limit) or immediate (other errors)
    
    All transitions are *pure* functions with no side-effects.
    The actual LLM call is handled by ModelProvider,
    which interprets the CALL_MODEL output and queries the LLM API.
    
    Args:
        streaming: Enable streaming mode (chunks emitted incrementally)
    
    Returns:
        MealyMachine implementing ModelContract
    """
    machine = MealyMachine(
        states={ModelState.IDLE, ModelState.VALIDATING, ModelState.CALLING,
                ModelState.STREAMING, ModelState.DONE, ModelState.ERROR},
        initial_state=ModelState.IDLE,
    )
    
    def always_true(context: TransitionContext) -> bool:
        """Guard that always enables (no condition)."""
        return True
    
    def model_exists(context: TransitionContext) -> bool:
        """Guard: model exists in registry."""
        model_name = context.get("model_name", "")
        model_registry = context.get("model_registry", {})
        return model_name in model_registry
    
    def budget_available(context: TransitionContext) -> bool:
        """Guard: token budget available."""
        # Read from governance annotations
        current_tokens = context.metadata.get("tokens_used", 0)
        max_tokens = context.metadata.get("max_tokens", 100000)
        return current_tokens < max_tokens
    
    def rate_limit_ok(context: TransitionContext) -> bool:
        """Guard: rate limit not exceeded."""
        # Read from governance annotations
        rate_limit_hit = context.metadata.get("rate_limit_hit", False)
        return not rate_limit_hit
    
    def is_streaming_enabled(context: TransitionContext) -> bool:
        """Guard: streaming mode enabled."""
        return streaming
    
    # Transition: IDLE → VALIDATING on llm_call
    machine.add_transition(
        from_state=ModelState.IDLE,
        input_symbol=Input.USER_MESSAGE,  # placeholder for llm_call
        to_state=ModelState.VALIDATING,
        output_symbol=ModelOutput.VALIDATE_BUDGET,
        guard=always_true,
    )
    
    # Transition: VALIDATING → CALLING if all checks pass
    machine.add_transition(
        from_state=ModelState.VALIDATING,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=ModelState.CALLING,
        output_symbol=ModelOutput.CALL_MODEL,
        guard=lambda ctx: model_exists(ctx) and budget_available(ctx) and rate_limit_ok(ctx),
    )
    
    # Transition: VALIDATING → ERROR if checks fail
    machine.add_transition(
        from_state=ModelState.VALIDATING,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=ModelState.ERROR,
        output_symbol=ModelOutput.EMIT_ERROR,
        guard=lambda ctx: not (model_exists(ctx) and budget_available(ctx) and rate_limit_ok(ctx)),
    )
    
    # Transition: CALLING → STREAMING (if streaming enabled)
    machine.add_transition(
        from_state=ModelState.CALLING,
        input_symbol=Input.BARRIER_COMPLETE,  # placeholder for stream_start
        to_state=ModelState.STREAMING,
        output_symbol=Output.NO_OUTPUT,
        guard=is_streaming_enabled,
    )
    
    # Transition: CALLING → DONE (if streaming disabled)
    machine.add_transition(
        from_state=ModelState.CALLING,
        input_symbol=Input.BARRIER_COMPLETE,  # placeholder for llm_response
        to_state=ModelState.DONE,
        output_symbol=ModelOutput.EMIT_RESPONSE,
        guard=lambda ctx: not is_streaming_enabled(ctx),
    )
    
    # Transition: STREAMING → STREAMING on chunk (self-loop, emit each chunk)
    machine.add_transition(
        from_state=ModelState.STREAMING,
        input_symbol=Input.BARRIER_COMPLETE,  # placeholder for stream_chunk
        to_state=ModelState.STREAMING,
        output_symbol=ModelOutput.EMIT_CHUNK,
        guard=always_true,
    )
    
    # Transition: STREAMING → DONE on complete
    machine.add_transition(
        from_state=ModelState.STREAMING,
        input_symbol=Input.LLM_RESPONSE,  # placeholder for stream_complete
        to_state=ModelState.DONE,
        output_symbol=ModelOutput.EMIT_RESPONSE,
        guard=always_true,
    )
    
    # Transition: DONE → IDLE (ready for next call)
    machine.add_transition(
        from_state=ModelState.DONE,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=ModelState.IDLE,
        output_symbol=Output.NO_OUTPUT,
        guard=always_true,
    )
    
    # Transition: ERROR → IDLE (after backoff if rate limit)
    machine.add_transition(
        from_state=ModelState.ERROR,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=ModelState.IDLE,
        output_symbol=ModelOutput.BACKOFF,
        guard=lambda ctx: not rate_limit_ok(ctx),
    )
    
    # Transition: ERROR → IDLE (immediate if other error)
    machine.add_transition(
        from_state=ModelState.ERROR,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=ModelState.IDLE,
        output_symbol=Output.NO_OUTPUT,
        guard=rate_limit_ok,
    )
    
    return machine
