"""ContextMachine — Mealy Machine for ContextContract (Capability Layer)

LAYER: L2-L4 — Capability (prompt assembly + provenance)

The ContextContract governs how context parts are collected, filtered, assembled,
and annotated with provenance metadata. This is the "unstructured + stateful"
capability pattern (vs ToolContract = structured, ModelContract = unstructured+stateless).

Context sources:
  - Skill catalog: static prompts from skills
  - System prompts: from agent manifest
  - Conversation history: from MemoryContract
  - RAG results: from MemoryContract (query triggered by user message)
  - Tool schemas: from ToolContract registry
  - Manifest metadata: agent name, description, capabilities

States
======
- IDLE: No assembly in progress
- COLLECTING: Gathering context parts from all sources
- FILTERING: Applying token limits, relevance filters, governance rules
- ASSEMBLING: Composing final prompt with provenance annotations
- DONE: Context ready for LLM call
- ERROR: Assembly failed (e.g., token budget exhausted)

Inputs
======
Context lifecycle events from the Mealy machine:
- pre_llm_call: Agent about to make LLM call, context needed
- context_invalidated: Context became stale (e.g., memory updated)
- budget_exceeded: Token limit reached during assembly
- post_llm_call: LLM call completed, cache context for next turn

Outputs
======
- COLLECT_SKILLS: Fetch skill prompts from catalog
- COLLECT_HISTORY: Fetch conversation history from memory
- COLLECT_RAG: Run RAG query on user message
- FILTER_TOKENS: Apply token budget (truncate/prioritize)
- ASSEMBLE_PROMPT: Compose final messages[] with provenance
- EMIT_CONTEXT: Return assembled context
- CACHE_CONTEXT: Store for reuse on next turn
- NO_OUTPUT: Silent checkpoint

Formal Properties
=================

Determinism: ∀ (state, input, sources), unique (context, provenance).
Verified by:
  1. No side-effects in guards (sources are immutable during step)
  2. Deterministic assembly order (skill → system → history → rag → tools)
  3. Deterministic filtering (priority-based truncation, no random sampling)

Provenance contract: every context part MUST have:
  - source: {skill_catalog, manifest, memory, rag, tool_registry, system}
  - mechanism: {assembly, rag, tool_call, manifest}
  - cause: {context_manager, llm, human}

Fail-open: context assembly failures (budget exhausted, source timeout) degrade
gracefully. Always return PARTIAL context with warning annotation.

Reference: §7 of contracts/DESIGN_SPACE.md
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List

from mas.runtime.core.mealy_machine import (
    AgentState,
    Input,
    MealyMachine,
    Output,
    TransitionContext,
)


class ContextState(Enum):
    """States of the context machine."""
    
    IDLE = "idle"
    COLLECTING = "collecting"
    FILTERING = "filtering"
    ASSEMBLING = "assembling"
    DONE = "done"
    ERROR = "error"


class ContextOutput(Enum):
    """Outputs of the context machine."""
    
    COLLECT_SKILLS = "collect_skills"
    COLLECT_HISTORY = "collect_history"
    COLLECT_RAG = "collect_rag"
    FILTER_TOKENS = "filter_tokens"
    ASSEMBLE_PROMPT = "assemble_prompt"
    EMIT_CONTEXT = "emit_context"
    CACHE_CONTEXT = "cache_context"
    NO_OUTPUT = "no_output"


def create_context_machine(strategy: str = "standard") -> MealyMachine:
    """Create the context Mealy machine.
    
    Implements the context assembly policy:
    1. IDLE → COLLECTING on pre_llm_call
    2. COLLECTING: fetch skills, history, RAG results in parallel
    3. COLLECTING → FILTERING when all sources fetched
    4. FILTERING: apply token budget, priority rules, governance filters
    5. FILTERING → ASSEMBLING after filtering complete
    6. ASSEMBLING: compose prompt with provenance annotations
    7. ASSEMBLING → DONE when assembly complete
    8. DONE → IDLE after emitting context (or ERROR if budget exhausted)
    
    All transitions are *pure* functions with no side-effects.
    The actual source fetching is handled by ContextManager,
    which interprets the COLLECT_* outputs and queries sources.
    
    Args:
        strategy: Assembly strategy
                  - "standard": skills → system → history → rag → tools
                  - "rag-first": rag → history → skills → system → tools
                  - "minimal": system → tools only (no history/rag)
    
    Returns:
        MealyMachine implementing ContextContract
    """
    machine = MealyMachine(
        states={ContextState.IDLE, ContextState.COLLECTING, ContextState.FILTERING,
                ContextState.ASSEMBLING, ContextState.DONE, ContextState.ERROR},
        initial_state=ContextState.IDLE,
    )
    
    def always_true(context: TransitionContext) -> bool:
        """Guard that always enables (no condition)."""
        return True
    
    def all_sources_fetched(context: TransitionContext) -> bool:
        """Guard: all context sources have been queried."""
        fetched = context.get("sources_fetched", set())
        required = context.get("required_sources", {"skills", "history"})
        return required.issubset(fetched)
    
    def budget_available(context: TransitionContext) -> bool:
        """Guard: token budget not exhausted."""
        current_tokens = context.get("current_tokens", 0)
        max_tokens = context.get("max_context_tokens", 4000)
        return current_tokens < max_tokens
    
    def rag_enabled(context: TransitionContext) -> bool:
        """Guard: RAG is enabled in config."""
        return context.get("enable_rag", False)
    
    # Transition: IDLE → COLLECTING on pre_llm_call
    machine.add_transition(
        from_state=ContextState.IDLE,
        input_symbol=Input.USER_MESSAGE,  # placeholder for pre_llm_call
        to_state=ContextState.COLLECTING,
        output_symbol=ContextOutput.COLLECT_SKILLS,
        guard=always_true,
    )
    
    # Transition: COLLECTING → COLLECTING (fetch next source)
    # This is a self-loop that fires for each source
    machine.add_transition(
        from_state=ContextState.COLLECTING,
        input_symbol=Input.BARRIER_COMPLETE,  # placeholder for source_fetched
        to_state=ContextState.COLLECTING,
        output_symbol=ContextOutput.COLLECT_HISTORY,
        guard=lambda ctx: not all_sources_fetched(ctx),
    )
    
    # Transition: COLLECTING → FILTERING when all sources done
    machine.add_transition(
        from_state=ContextState.COLLECTING,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=ContextState.FILTERING,
        output_symbol=ContextOutput.FILTER_TOKENS,
        guard=all_sources_fetched,
    )
    
    # Transition: FILTERING → ASSEMBLING if budget OK
    machine.add_transition(
        from_state=ContextState.FILTERING,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=ContextState.ASSEMBLING,
        output_symbol=ContextOutput.ASSEMBLE_PROMPT,
        guard=budget_available,
    )
    
    # Transition: FILTERING → ERROR if budget exhausted
    machine.add_transition(
        from_state=ContextState.FILTERING,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=ContextState.ERROR,
        output_symbol=Output.NO_OUTPUT,
        guard=lambda ctx: not budget_available(ctx),
    )
    
    # Transition: ASSEMBLING → DONE
    machine.add_transition(
        from_state=ContextState.ASSEMBLING,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=ContextState.DONE,
        output_symbol=ContextOutput.EMIT_CONTEXT,
        guard=always_true,
    )
    
    # Transition: DONE → IDLE (cache and reset)
    machine.add_transition(
        from_state=ContextState.DONE,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=ContextState.IDLE,
        output_symbol=ContextOutput.CACHE_CONTEXT,
        guard=always_true,
    )
    
    # Transition: ERROR → IDLE (reset after error)
    machine.add_transition(
        from_state=ContextState.ERROR,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=ContextState.IDLE,
        output_symbol=Output.NO_OUTPUT,
        guard=always_true,
    )
    
    return machine


# Example: compose with observability + context
if __name__ == "__main__":
    from mas.runtime.core.mealy_product_integration import create_agent_product
    from mas.runtime.contracts.observability_machine import create_observability_machine
    
    # Compose context + observability
    product = create_agent_product(
        machines={
            "observability": create_observability_machine(),
            "context": create_context_machine(strategy="rag-first"),
        },
        required={"observability"},
    )
    
    print(f"Product initialized: {product}")
    print(f"Current states: {product.current_states}")
