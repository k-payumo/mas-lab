"""TransportMachine — Mealy Machine for TransportContract (Infrastructure Layer)

LAYER: L0-L1 — Infrastructure (network/bus message delivery)

The TransportContract governs agent-to-agent message delivery:
  - Send: message → delivery_ack
  - Receive: inbox_event → message
  - Broadcast: message → delivery_acks[]
  - Subscribe: topic → stream

States
======
- IDLE: No message in flight
- SENDING: Message being sent
- WAITING_ACK: Waiting for delivery confirmation
- RECEIVING: Incoming message being processed
- DONE: Message delivered/received
- ERROR: Transport failure (network error, timeout, unreachable)

Inputs
======
Transport lifecycle events:
- send_message: Agent requests message send
- receive_message: Incoming message arrives
- delivery_ack: Send confirmed
- transport_timeout: Send/receive exceeded deadline
- network_error: Connection lost

Outputs
======
- SEND_UNICAST: Send to single agent
- SEND_BROADCAST: Send to multiple agents
- RECEIVE_MESSAGE: Process incoming message
- EMIT_ACK: Return delivery confirmation
- EMIT_MESSAGE: Return received message
- EMIT_ERROR: Return error (fail-open)
- RETRY: Attempt resend (with backoff)
- NO_OUTPUT: Silent checkpoint

Formal Properties
=================

Determinism: ∀ (state, input, message), unique (ack, metadata).
Verified by:
  1. No side-effects in guards (transport config immutable)
  2. Deterministic routing (no random selection)
  3. Same message → same route

Delivery contract: message send ONLY if:
  - Target agent is reachable (in registry)
  - Network is available
  - Message is well-formed (valid serialization)

Fail-open: transport failures (timeout, unreachable, network down) never crash agent.
Always return ERROR output with details, agent can retry or skip.

Reference: §1 of contracts/DESIGN_SPACE.md (Infrastructure)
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


class TransportState(Enum):
    """States of the transport machine."""
    
    IDLE = "idle"
    SENDING = "sending"
    WAITING_ACK = "waiting_ack"
    RECEIVING = "receiving"
    DONE = "done"
    ERROR = "error"


class TransportOutput(Enum):
    """Outputs of the transport machine."""
    
    SEND_UNICAST = "send_unicast"
    SEND_BROADCAST = "send_broadcast"
    RECEIVE_MESSAGE = "receive_message"
    EMIT_ACK = "emit_ack"
    EMIT_MESSAGE = "emit_message"
    EMIT_ERROR = "emit_error"
    RETRY = "retry"
    NO_OUTPUT = "no_output"


def create_transport_machine(protocol: str = "http") -> MealyMachine:
    """Create the transport Mealy machine.
    
    Implements the message delivery policy:
    1. IDLE → SENDING on send_message
    2. SENDING → WAITING_ACK after send initiated
    3. WAITING_ACK → DONE on delivery_ack
    4. WAITING_ACK → ERROR on transport_timeout (retry or fail)
    5. IDLE → RECEIVING on receive_message
    6. RECEIVING → DONE on message processed
    7. DONE → IDLE after emitting ack/message
    8. ERROR → IDLE after retry attempt or permanent failure
    
    All transitions are *pure* functions with no side-effects.
    The actual network I/O is handled by TransportProvider,
    which interprets the SEND_*/RECEIVE_* outputs.
    
    Args:
        protocol: Transport protocol
                  - "http": REST/HTTP (sync, request-response)
                  - "grpc": gRPC (streaming RPC)
                  - "amqp": RabbitMQ/AMQP (async pub-sub)
                  - "redis": Redis pub-sub (in-memory bus)
    
    Returns:
        MealyMachine implementing TransportContract
    """
    machine = MealyMachine(
        states={TransportState.IDLE, TransportState.SENDING, TransportState.WAITING_ACK,
                TransportState.RECEIVING, TransportState.DONE, TransportState.ERROR},
        initial_state=TransportState.IDLE,
    )
    
    def always_true(context: TransitionContext) -> bool:
        """Guard that always enables (no condition)."""
        return True
    
    def network_available(context: TransitionContext) -> bool:
        """Guard: network is reachable."""
        return context.get("network_ok", True)
    
    def target_reachable(context: TransitionContext) -> bool:
        """Guard: target agent is in registry and online."""
        target = context.get("target_agent", "")
        agent_registry = context.get("agent_registry", {})
        return target in agent_registry and agent_registry[target].get("online", False)
    
    def is_broadcast(context: TransitionContext) -> bool:
        """Guard: message is broadcast (multiple targets)."""
        targets = context.get("target_agents", [])
        return len(targets) > 1
    
    def retry_allowed(context: TransitionContext) -> bool:
        """Guard: retry attempts remaining."""
        retry_count = context.get("retry_count", 0)
        max_retries = context.get("max_retries", 3)
        return retry_count < max_retries
    
    # Transition: IDLE → SENDING on send_message (unicast)
    machine.add_transition(
        from_state=TransportState.IDLE,
        input_symbol=Input.USER_MESSAGE,  # placeholder for send_message
        to_state=TransportState.SENDING,
        output_symbol=TransportOutput.SEND_UNICAST,
        guard=lambda ctx: network_available(ctx) and target_reachable(ctx) and not is_broadcast(ctx),
    )
    
    # Transition: IDLE → SENDING on send_message (broadcast)
    machine.add_transition(
        from_state=TransportState.IDLE,
        input_symbol=Input.USER_MESSAGE,  # placeholder for send_message
        to_state=TransportState.SENDING,
        output_symbol=TransportOutput.SEND_BROADCAST,
        guard=lambda ctx: network_available(ctx) and is_broadcast(ctx),
    )
    
    # Transition: IDLE → ERROR if network/target unavailable
    machine.add_transition(
        from_state=TransportState.IDLE,
        input_symbol=Input.USER_MESSAGE,
        to_state=TransportState.ERROR,
        output_symbol=TransportOutput.EMIT_ERROR,
        guard=lambda ctx: not (network_available(ctx) and target_reachable(ctx)),
    )
    
    # Transition: SENDING → WAITING_ACK
    machine.add_transition(
        from_state=TransportState.SENDING,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=TransportState.WAITING_ACK,
        output_symbol=Output.NO_OUTPUT,
        guard=always_true,
    )
    
    # Transition: WAITING_ACK → DONE on delivery_ack
    machine.add_transition(
        from_state=TransportState.WAITING_ACK,
        input_symbol=Input.BARRIER_COMPLETE,  # placeholder for delivery_ack
        to_state=TransportState.DONE,
        output_symbol=TransportOutput.EMIT_ACK,
        guard=always_true,
    )
    
    # Transition: WAITING_ACK → ERROR on timeout
    machine.add_transition(
        from_state=TransportState.WAITING_ACK,
        input_symbol=Input.USER_MESSAGE,  # placeholder for transport_timeout
        to_state=TransportState.ERROR,
        output_symbol=TransportOutput.EMIT_ERROR,
        guard=always_true,
    )
    
    # Transition: IDLE → RECEIVING on incoming message
    machine.add_transition(
        from_state=TransportState.IDLE,
        input_symbol=Input.LLM_RESPONSE,  # placeholder for receive_message
        to_state=TransportState.RECEIVING,
        output_symbol=TransportOutput.RECEIVE_MESSAGE,
        guard=always_true,
    )
    
    # Transition: RECEIVING → DONE on message processed
    machine.add_transition(
        from_state=TransportState.RECEIVING,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=TransportState.DONE,
        output_symbol=TransportOutput.EMIT_MESSAGE,
        guard=always_true,
    )
    
    # Transition: DONE → IDLE (ready for next message)
    machine.add_transition(
        from_state=TransportState.DONE,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=TransportState.IDLE,
        output_symbol=Output.NO_OUTPUT,
        guard=always_true,
    )
    
    # Transition: ERROR → IDLE with retry
    machine.add_transition(
        from_state=TransportState.ERROR,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=TransportState.IDLE,
        output_symbol=TransportOutput.RETRY,
        guard=retry_allowed,
    )
    
    # Transition: ERROR → IDLE without retry (permanent failure)
    machine.add_transition(
        from_state=TransportState.ERROR,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=TransportState.IDLE,
        output_symbol=Output.NO_OUTPUT,
        guard=lambda ctx: not retry_allowed(ctx),
    )
    
    return machine
