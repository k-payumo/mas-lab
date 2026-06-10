"""MemoryMachine — Mealy Machine for MemoryContract (Capability Layer)

LAYER: L2-L4 — Capability (persistent read/write/query state)

The MemoryContract governs persistent state operations:
  - Search: query → facts (vector search, KG traversal, SQL query)
  - Store: fact → ack (insert, update)
  - Recall: fact_id → fact (direct lookup)
  - Forget: fact_id → ack (delete, TTL expiry)

States
======
- IDLE: No memory operation in progress
- QUERYING: Search/recall in flight
- STORING: Write operation in flight
- FORGETTING: Delete operation in flight
- DONE: Operation complete, result ready
- ERROR: Operation failed (storage unavailable, quota exceeded)

Inputs
======
Memory lifecycle events:
- memory_query: Agent requests search/recall
- memory_store: Agent requests write
- memory_forget: Agent requests delete
- memory_result: Operation completed
- storage_timeout: Operation exceeded deadline

Outputs
======
- QUERY_VECTOR: Execute vector search
- QUERY_KG: Execute KG traversal (SPARQL)
- QUERY_SQL: Execute SQL query
- STORE_FACT: Write to storage
- DELETE_FACT: Remove from storage
- EMIT_RESULT: Return query results
- EMIT_ACK: Return write acknowledgment
- EMIT_ERROR: Return error (fail-open)
- NO_OUTPUT: Silent checkpoint

Formal Properties
=================

Determinism: ∀ (state, input, query), unique (results, metadata).
Verified by:
  1. No side-effects in guards (storage backend immutable)
  2. Deterministic query ordering (reproducible results)
  3. Same query → same results (at same storage snapshot)

Persistence contract: memory operations ONLY if:
  - Storage backend available
  - Quota not exceeded (from governance)
  - Query is well-formed (valid syntax)

Fail-open: storage failures (timeout, unavailable, quota exceeded) never crash agent.
Always return ERROR output with details, agent can skip or retry.

Reference: §6 of contracts/DESIGN_SPACE.md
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


class MemoryState(Enum):
    """States of the memory machine."""
    
    IDLE = "idle"
    QUERYING = "querying"
    STORING = "storing"
    FORGETTING = "forgetting"
    DONE = "done"
    ERROR = "error"


class MemoryOutput(Enum):
    """Outputs of the memory machine."""
    
    QUERY_VECTOR = "query_vector"
    QUERY_KG = "query_kg"
    QUERY_SQL = "query_sql"
    STORE_FACT = "store_fact"
    DELETE_FACT = "delete_fact"
    EMIT_RESULT = "emit_result"
    EMIT_ACK = "emit_ack"
    EMIT_ERROR = "emit_error"
    NO_OUTPUT = "no_output"


def create_memory_machine(backend: str = "vector") -> MealyMachine:
    """Create the memory Mealy machine.
    
    Implements the memory persistence policy:
    1. IDLE → QUERYING on memory_query
    2. IDLE → STORING on memory_store
    3. IDLE → FORGETTING on memory_forget
    4. QUERYING → DONE on memory_result
    5. STORING → DONE on memory_result
    6. FORGETTING → DONE on memory_result
    7. DONE → IDLE after emitting result/ack
    8. Any state → ERROR on storage_timeout or storage unavailable
    
    All transitions are *pure* functions with no side-effects.
    The actual storage operations are handled by MemoryProvider,
    which interprets the QUERY_*/STORE_*/DELETE_* outputs.
    
    Args:
        backend: Storage backend type
                 - "vector": ChromaDB, Pinecone (vector search)
                 - "kg": Neo4j, RDF store (graph traversal)
                 - "sql": PostgreSQL, SQLite (relational query)
    
    Returns:
        MealyMachine implementing MemoryContract
    """
    machine = MealyMachine(
        states={MemoryState.IDLE, MemoryState.QUERYING, MemoryState.STORING,
                MemoryState.FORGETTING, MemoryState.DONE, MemoryState.ERROR},
        initial_state=MemoryState.IDLE,
    )
    
    def always_true(context: TransitionContext) -> bool:
        """Guard that always enables (no condition)."""
        return True
    
    def storage_available(context: TransitionContext) -> bool:
        """Guard: storage backend is reachable."""
        return context.get("storage_ok", True)
    
    def quota_available(context: TransitionContext) -> bool:
        """Guard: storage quota not exceeded."""
        current_size = context.metadata.get("storage_used_mb", 0)
        max_size = context.metadata.get("storage_quota_mb", 1000)
        return current_size < max_size
    
    def is_vector_backend(context: TransitionContext) -> bool:
        """Guard: backend is vector store."""
        return backend == "vector"
    
    def is_kg_backend(context: TransitionContext) -> bool:
        """Guard: backend is knowledge graph."""
        return backend == "kg"
    
    def is_sql_backend(context: TransitionContext) -> bool:
        """Guard: backend is SQL database."""
        return backend == "sql"
    
    # Transition: IDLE → QUERYING on memory_query
    machine.add_transition(
        from_state=MemoryState.IDLE,
        input_symbol=Input.USER_MESSAGE,  # placeholder for memory_query
        to_state=MemoryState.QUERYING,
        output_symbol=MemoryOutput.QUERY_VECTOR if backend == "vector" else MemoryOutput.QUERY_KG,
        guard=lambda ctx: storage_available(ctx) and quota_available(ctx),
    )
    
    # Transition: IDLE → STORING on memory_store
    machine.add_transition(
        from_state=MemoryState.IDLE,
        input_symbol=Input.BARRIER_COMPLETE,  # placeholder for memory_store
        to_state=MemoryState.STORING,
        output_symbol=MemoryOutput.STORE_FACT,
        guard=lambda ctx: storage_available(ctx) and quota_available(ctx),
    )
    
    # Transition: IDLE → FORGETTING on memory_forget
    machine.add_transition(
        from_state=MemoryState.IDLE,
        input_symbol=Input.LLM_RESPONSE,  # placeholder for memory_forget
        to_state=MemoryState.FORGETTING,
        output_symbol=MemoryOutput.DELETE_FACT,
        guard=storage_available,
    )
    
    # Transition: QUERYING → DONE on result
    machine.add_transition(
        from_state=MemoryState.QUERYING,
        input_symbol=Input.BARRIER_COMPLETE,  # placeholder for memory_result
        to_state=MemoryState.DONE,
        output_symbol=MemoryOutput.EMIT_RESULT,
        guard=always_true,
    )
    
    # Transition: STORING → DONE on ack
    machine.add_transition(
        from_state=MemoryState.STORING,
        input_symbol=Input.BARRIER_COMPLETE,  # placeholder for memory_result
        to_state=MemoryState.DONE,
        output_symbol=MemoryOutput.EMIT_ACK,
        guard=always_true,
    )
    
    # Transition: FORGETTING → DONE on ack
    machine.add_transition(
        from_state=MemoryState.FORGETTING,
        input_symbol=Input.BARRIER_COMPLETE,  # placeholder for memory_result
        to_state=MemoryState.DONE,
        output_symbol=MemoryOutput.EMIT_ACK,
        guard=always_true,
    )
    
    # Transition: DONE → IDLE (ready for next operation)
    machine.add_transition(
        from_state=MemoryState.DONE,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=MemoryState.IDLE,
        output_symbol=Output.NO_OUTPUT,
        guard=always_true,
    )
    
    # Transition: Any state → ERROR on storage failure
    for state in [MemoryState.QUERYING, MemoryState.STORING, MemoryState.FORGETTING]:
        machine.add_transition(
            from_state=state,
            input_symbol=Input.USER_MESSAGE,  # placeholder for storage_timeout
            to_state=MemoryState.ERROR,
            output_symbol=MemoryOutput.EMIT_ERROR,
            guard=lambda ctx: not storage_available(ctx),
        )
    
    # Transition: ERROR → IDLE (reset)
    machine.add_transition(
        from_state=MemoryState.ERROR,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=MemoryState.IDLE,
        output_symbol=Output.NO_OUTPUT,
        guard=always_true,
    )
    
    return machine
