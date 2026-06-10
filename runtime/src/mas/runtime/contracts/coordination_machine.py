"""CoordinationMachine — Mealy Machine for CoordinationContract (Orchestration Layer)

LAYER: L5 — Orchestration (inter-agent dispatch + convergence)

The CoordinationContract governs multi-agent coordination:
  - Supervised: LLM router selects agent, waits for result
  - Sequential: Execute agents in order
  - Graph: Execute agents following DAG topology
  - Convergence: Vote/consensus among agents

States
======
- IDLE: No coordination in progress
- ROUTING: Determining which agent(s) to invoke
- DISPATCHING: Sending messages to agents
- WAITING: Waiting for agent responses
- VOTING: Collecting votes for convergence
- CONVERGED: Consensus reached
- FINALIZING: Preparing final result
- DONE: Coordination complete
- ERROR: Coordination failed (timeout, agent failure, no consensus)

Inputs
======
Coordination lifecycle events:
- coordination_start: User provides task
- routing_decision: Router selects agent(s)
- agent_result: Agent completes task
- agent_failure: Agent fails or times out
- vote_cast: Agent submits vote
- consensus_reached: Convergence achieved
- timeout: Coordination deadline exceeded

Outputs
======
- ROUTE: Invoke LLM router to select agent
- DISPATCH_UNICAST: Send task to single agent
- DISPATCH_BROADCAST: Send task to multiple agents
- COLLECT_VOTE: Request vote from agent
- CHECK_CONSENSUS: Evaluate convergence condition
- EMIT_RESULT: Return coordination result
- EMIT_ERROR: Return error (fail-open)
- NO_OUTPUT: Silent checkpoint

Formal Properties
=================

Determinism: ∀ (state, input, topology), unique (dispatch, next_state).
Verified by:
  1. No side-effects in guards (topology immutable)
  2. Deterministic routing (no random selection with fixed seed)
  3. Same topology + task → same dispatch sequence

Termination contract: coordination MUST reach DONE state within deadline:
  - Time budget: max T seconds total
  - Round budget: max N rounds of agent invocations
  - Agent budget: max M total agent calls

Fail-open: coordination failures (timeout, agent failure, no consensus) never crash.
Always return partial result with ERROR annotation.

Reference: §9 of contracts/DESIGN_SPACE.md (Orchestration)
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


class CoordinationState(Enum):
    """States of the coordination machine."""
    
    IDLE = "idle"
    ROUTING = "routing"
    DISPATCHING = "dispatching"
    WAITING = "waiting"
    VOTING = "voting"
    CONVERGED = "converged"
    FINALIZING = "finalizing"
    DONE = "done"
    ERROR = "error"


class CoordinationOutput(Enum):
    """Outputs of the coordination machine."""
    
    ROUTE = "route"
    DISPATCH_UNICAST = "dispatch_unicast"
    DISPATCH_BROADCAST = "dispatch_broadcast"
    COLLECT_VOTE = "collect_vote"
    CHECK_CONSENSUS = "check_consensus"
    EMIT_RESULT = "emit_result"
    EMIT_ERROR = "emit_error"
    NO_OUTPUT = "no_output"


def create_coordination_machine(topology: str = "supervised") -> MealyMachine:
    """Create the coordination Mealy machine for a specific topology.
    
    Implements the coordination policy for the given topology:
    
    Supervised (LLM router):
      1. IDLE → ROUTING on coordination_start
      2. ROUTING → DISPATCHING on routing_decision
      3. DISPATCHING → WAITING on message sent
      4. WAITING → FINALIZING on agent_result
      5. WAITING → ROUTING on agent_failure (retry with different agent)
      6. FINALIZING → DONE
    
    Sequential (ordered execution):
      1. IDLE → DISPATCHING on coordination_start (first agent)
      2. DISPATCHING → WAITING on message sent
      3. WAITING → DISPATCHING on agent_result (next agent in sequence)
      4. WAITING → FINALIZING on agent_result (last agent)
      5. FINALIZING → DONE
    
    Graph (DAG topology):
      1. IDLE → DISPATCHING on coordination_start (all root agents)
      2. DISPATCHING → WAITING on messages sent
      3. WAITING → DISPATCHING on agent_result (downstream agents ready)
      4. WAITING → FINALIZING on agent_result (all leaf agents done)
      5. FINALIZING → DONE
    
    Convergence (vote-based):
      1. IDLE → DISPATCHING on coordination_start (broadcast to all)
      2. DISPATCHING → VOTING on messages sent
      3. VOTING → VOTING on vote_cast (collect votes)
      4. VOTING → CONVERGED on consensus_reached
      5. CONVERGED → FINALIZING on consensus confirmed
      6. FINALIZING → DONE
    
    All transitions are *pure* functions with no side-effects.
    The actual agent dispatch is handled by TransportProvider,
    which interprets the DISPATCH_* outputs.
    
    Args:
        topology: Coordination topology
                  - "supervised": LLM router selects agent
                  - "sequential": Execute agents in order
                  - "graph": Execute agents following DAG
                  - "convergence": Vote/consensus among agents
    
    Returns:
        MealyMachine implementing CoordinationContract for the given topology
    """
    machine = MealyMachine(
        states={CoordinationState.IDLE, CoordinationState.ROUTING,
                CoordinationState.DISPATCHING, CoordinationState.WAITING,
                CoordinationState.VOTING, CoordinationState.CONVERGED,
                CoordinationState.FINALIZING, CoordinationState.DONE,
                CoordinationState.ERROR},
        initial_state=CoordinationState.IDLE,
    )
    
    def always_true(context: TransitionContext) -> bool:
        """Guard that always enables (no condition)."""
        return True
    
    def budget_available(context: TransitionContext) -> bool:
        """Guard: time/round/agent budget not exhausted."""
        rounds = context.get("round_count", 0)
        max_rounds = context.metadata.get("max_rounds", 10)
        agent_calls = context.get("agent_call_count", 0)
        max_calls = context.metadata.get("max_agent_calls", 50)
        return rounds < max_rounds and agent_calls < max_calls
    
    def has_next_agent(context: TransitionContext) -> bool:
        """Guard: more agents in sequence."""
        current_idx = context.get("current_agent_idx", 0)
        sequence = context.get("agent_sequence", [])
        return current_idx < len(sequence) - 1
    
    def dag_has_ready_agents(context: TransitionContext) -> bool:
        """Guard: DAG has agents ready to execute (all deps satisfied)."""
        ready = context.get("ready_agents", [])
        return len(ready) > 0
    
    def all_votes_collected(context: TransitionContext) -> bool:
        """Guard: all agents have voted."""
        votes = context.get("votes", [])
        required = context.get("required_voters", 0)
        return len(votes) >= required
    
    def consensus_reached(context: TransitionContext) -> bool:
        """Guard: convergence condition met (e.g., majority vote)."""
        votes = context.get("votes", [])
        if not votes:
            return False
        # Simplified: majority vote
        vote_counts = {}
        for vote in votes:
            vote_counts[vote] = vote_counts.get(vote, 0) + 1
        max_votes = max(vote_counts.values())
        threshold = len(votes) // 2 + 1
        return max_votes >= threshold
    
    # === Supervised Topology ===
    if topology == "supervised":
        # IDLE → ROUTING on coordination_start
        machine.add_transition(
            from_state=CoordinationState.IDLE,
            input_symbol=Input.USER_MESSAGE,
            to_state=CoordinationState.ROUTING,
            output_symbol=CoordinationOutput.ROUTE,
            guard=budget_available,
        )
        
        # ROUTING → DISPATCHING on routing_decision
        machine.add_transition(
            from_state=CoordinationState.ROUTING,
            input_symbol=Input.LLM_RESPONSE,
            to_state=CoordinationState.DISPATCHING,
            output_symbol=CoordinationOutput.DISPATCH_UNICAST,
            guard=always_true,
        )
        
        # DISPATCHING → WAITING on message sent
        machine.add_transition(
            from_state=CoordinationState.DISPATCHING,
            input_symbol=Input.BARRIER_COMPLETE,
            to_state=CoordinationState.WAITING,
            output_symbol=Output.NO_OUTPUT,
            guard=always_true,
        )
        
        # WAITING → FINALIZING on agent_result (success)
        machine.add_transition(
            from_state=CoordinationState.WAITING,
            input_symbol=Input.BARRIER_COMPLETE,  # placeholder for agent_result
            to_state=CoordinationState.FINALIZING,
            output_symbol=Output.NO_OUTPUT,
            guard=always_true,
        )
        
        # WAITING → ROUTING on agent_failure (retry)
        machine.add_transition(
            from_state=CoordinationState.WAITING,
            input_symbol=Input.USER_MESSAGE,  # placeholder for agent_failure
            to_state=CoordinationState.ROUTING,
            output_symbol=CoordinationOutput.ROUTE,
            guard=budget_available,
        )
    
    # === Sequential Topology ===
    elif topology == "sequential":
        # IDLE → DISPATCHING on coordination_start (first agent)
        machine.add_transition(
            from_state=CoordinationState.IDLE,
            input_symbol=Input.USER_MESSAGE,
            to_state=CoordinationState.DISPATCHING,
            output_symbol=CoordinationOutput.DISPATCH_UNICAST,
            guard=budget_available,
        )
        
        # DISPATCHING → WAITING on message sent
        machine.add_transition(
            from_state=CoordinationState.DISPATCHING,
            input_symbol=Input.BARRIER_COMPLETE,
            to_state=CoordinationState.WAITING,
            output_symbol=Output.NO_OUTPUT,
            guard=always_true,
        )
        
        # WAITING → DISPATCHING on agent_result (next agent in sequence)
        machine.add_transition(
            from_state=CoordinationState.WAITING,
            input_symbol=Input.BARRIER_COMPLETE,
            to_state=CoordinationState.DISPATCHING,
            output_symbol=CoordinationOutput.DISPATCH_UNICAST,
            guard=has_next_agent,
        )
        
        # WAITING → FINALIZING on agent_result (last agent)
        machine.add_transition(
            from_state=CoordinationState.WAITING,
            input_symbol=Input.BARRIER_COMPLETE,
            to_state=CoordinationState.FINALIZING,
            output_symbol=Output.NO_OUTPUT,
            guard=lambda ctx: not has_next_agent(ctx),
        )
    
    # === Graph (DAG) Topology ===
    elif topology == "graph":
        # IDLE → DISPATCHING on coordination_start (all root agents)
        machine.add_transition(
            from_state=CoordinationState.IDLE,
            input_symbol=Input.USER_MESSAGE,
            to_state=CoordinationState.DISPATCHING,
            output_symbol=CoordinationOutput.DISPATCH_BROADCAST,
            guard=budget_available,
        )
        
        # DISPATCHING → WAITING on messages sent
        machine.add_transition(
            from_state=CoordinationState.DISPATCHING,
            input_symbol=Input.BARRIER_COMPLETE,
            to_state=CoordinationState.WAITING,
            output_symbol=Output.NO_OUTPUT,
            guard=always_true,
        )
        
        # WAITING → DISPATCHING on agent_result (downstream agents ready)
        machine.add_transition(
            from_state=CoordinationState.WAITING,
            input_symbol=Input.BARRIER_COMPLETE,
            to_state=CoordinationState.DISPATCHING,
            output_symbol=CoordinationOutput.DISPATCH_BROADCAST,
            guard=dag_has_ready_agents,
        )
        
        # WAITING → FINALIZING on agent_result (all leaf agents done)
        machine.add_transition(
            from_state=CoordinationState.WAITING,
            input_symbol=Input.BARRIER_COMPLETE,
            to_state=CoordinationState.FINALIZING,
            output_symbol=Output.NO_OUTPUT,
            guard=lambda ctx: not dag_has_ready_agents(ctx),
        )
    
    # === Convergence (Vote-Based) Topology ===
    elif topology == "convergence":
        # IDLE → DISPATCHING on coordination_start (broadcast to all)
        machine.add_transition(
            from_state=CoordinationState.IDLE,
            input_symbol=Input.USER_MESSAGE,
            to_state=CoordinationState.DISPATCHING,
            output_symbol=CoordinationOutput.DISPATCH_BROADCAST,
            guard=budget_available,
        )
        
        # DISPATCHING → VOTING on messages sent
        machine.add_transition(
            from_state=CoordinationState.DISPATCHING,
            input_symbol=Input.BARRIER_COMPLETE,
            to_state=CoordinationState.VOTING,
            output_symbol=CoordinationOutput.COLLECT_VOTE,
            guard=always_true,
        )
        
        # VOTING → VOTING on vote_cast (self-loop, collect votes)
        machine.add_transition(
            from_state=CoordinationState.VOTING,
            input_symbol=Input.BARRIER_COMPLETE,  # placeholder for vote_cast
            to_state=CoordinationState.VOTING,
            output_symbol=CoordinationOutput.COLLECT_VOTE,
            guard=lambda ctx: not all_votes_collected(ctx),
        )
        
        # VOTING → CONVERGED on all votes collected + consensus
        machine.add_transition(
            from_state=CoordinationState.VOTING,
            input_symbol=Input.BARRIER_COMPLETE,
            to_state=CoordinationState.CONVERGED,
            output_symbol=CoordinationOutput.CHECK_CONSENSUS,
            guard=lambda ctx: all_votes_collected(ctx) and consensus_reached(ctx),
        )
        
        # VOTING → ERROR on all votes collected + no consensus
        machine.add_transition(
            from_state=CoordinationState.VOTING,
            input_symbol=Input.BARRIER_COMPLETE,
            to_state=CoordinationState.ERROR,
            output_symbol=CoordinationOutput.EMIT_ERROR,
            guard=lambda ctx: all_votes_collected(ctx) and not consensus_reached(ctx),
        )
        
        # CONVERGED → FINALIZING
        machine.add_transition(
            from_state=CoordinationState.CONVERGED,
            input_symbol=Input.BARRIER_COMPLETE,
            to_state=CoordinationState.FINALIZING,
            output_symbol=Output.NO_OUTPUT,
            guard=always_true,
        )
    
    else:
        raise ValueError(f"Unknown coordination topology: {topology}")
    
    # === Common transitions (all topologies) ===
    
    # FINALIZING → DONE
    machine.add_transition(
        from_state=CoordinationState.FINALIZING,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=CoordinationState.DONE,
        output_symbol=CoordinationOutput.EMIT_RESULT,
        guard=always_true,
    )
    
    # DONE → IDLE (ready for next coordination)
    machine.add_transition(
        from_state=CoordinationState.DONE,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=CoordinationState.IDLE,
        output_symbol=Output.NO_OUTPUT,
        guard=always_true,
    )
    
    # Any state → ERROR on budget exhausted or timeout
    for state in [CoordinationState.ROUTING, CoordinationState.WAITING, CoordinationState.VOTING]:
        machine.add_transition(
            from_state=state,
            input_symbol=Input.USER_MESSAGE,  # placeholder for timeout/budget_exhausted
            to_state=CoordinationState.ERROR,
            output_symbol=CoordinationOutput.EMIT_ERROR,
            guard=lambda ctx: not budget_available(ctx),
        )
    
    # ERROR → FINALIZING (emit partial result)
    machine.add_transition(
        from_state=CoordinationState.ERROR,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=CoordinationState.FINALIZING,
        output_symbol=Output.NO_OUTPUT,
        guard=always_true,
    )
    
    return machine
