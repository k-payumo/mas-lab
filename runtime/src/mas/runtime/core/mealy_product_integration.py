"""Mealy Machine Product Integration: Unified Composition of All Sub-Machines

LAYER: L1 — Mealy Machine Core (fully replaces L2 HookPlane)

This module composes all contract-implementing sub-Mealy machines into a single
product machine. Instead of using hook phases (SECURITY → TRANSFORMATION →
OBSERVABILITY), we define one machine per contract and compose them explicitly.

Architecture
============

Each contract (governance, observability, transformation, etc.) is implemented as
a deterministic Mealy machine with:
  - Explicit states (e.g., UNCHECKED, AUTHORIZED, DENIED for governance)
  - Pure transition guards (no side-effects, no global state)
  - Deterministic outputs (same input → same output always)

The product machine is the synchronous product of all sub-machines:
  - Product state: (gov_state, obs_state, transform_state, ...)
  - Product step: all sub-machines step together on same input
  - Product output: union of individual outputs

Guarantees
==========

1. Determinism: Same execution trace → same outputs at all steps
   (verified offline via ProductMealyComposer)

2. Fail-open observability: Observability machine never raises exceptions to
   caller (isolated via ERROR state), ensuring governance/transformation are
   never blocked by observability failures.

3. No phase magic: Ordering is explicit in code (machine registration order),
   not implicit in phase numbers (≤19, 20-79, ≥80).

4. Verifiable: Product can be statically analyzed for invariants:
   - "Governance never reaches (DENIED, PROCESSING)"
   - "Observability always stays in {IDLE, RECORDING, ERROR}"
   - etc.

Usage
=====

Create the product once at agent startup:

    product = MealyProductIntegration()
    agent._main_loop.set_product(product)

Step the product at each agent iteration:

    for event in input_stream:
        ctx = TransitionContext(metadata={...})
        outputs = product.step(event, ctx)
        # outputs = {
        #   "governance": (new_gov_state, gov_output),
        #   "observability": (new_obs_state, obs_output),
        #   "transformation": (new_transform_state, transform_output),
        # }

Composition Strategy
====================

We use ProductMealyComposer (not ParallelMealyComposer) here because:
  1. All sub-machines must step together synchronously
  2. We need offline property checking (formal verification)
  3. The product state space is small (≤3×4×3 = 36 states for governance×observability×transformation)

Reference: formal_governance_and_ops.md §16.1, §19.4
"""

from __future__ import annotations

import logging
from typing import Dict, Optional, Tuple

from .mealy_machine import (
    AgentState,
    Input,
    MealyMachine,
    Output,
    TransitionContext,
)
from .mealy_composition import ProductMealyComposer

logger = logging.getLogger(__name__)


class MealyProductIntegration:
    """Synchronous product of all contract-implementing Mealy machines.

    Replaces the HookPlane (L2) entirely. Each contract is now a self-contained
    Mealy machine; the product orchestrates them.

    Attributes:
        composer: ProductMealyComposer building the product of all sub-machines
        machines: Dict[machine_id → MealyMachine] for reference
        product: The built product machine (created in build())
    """

    def __init__(self) -> None:
        """Initialize with empty product."""
        self.composer: ProductMealyComposer = ProductMealyComposer()
        self.machines: Dict[str, MealyMachine] = {}

    def register_machine(
        self, machine_id: str, machine: MealyMachine
    ) -> None:
        """Register a sub-Mealy machine.

        Call this for each contract-implementing machine:
          - register_machine("governance", governance_machine)
          - register_machine("observability", observability_machine)
          - register_machine("transformation", transformation_machine)

        Args:
            machine_id: Unique identifier (e.g., "governance")
            machine: MealyMachine instance
        """
        self.machines[machine_id] = machine
        self.composer.add_machine(machine_id, machine)
        logger.debug(f"Registered machine: {machine_id}")

    def build(self) -> None:
        """Build the product machine.

        Must be called after all machines are registered.

        Raises:
            ValueError: If no machines are registered
        """
        if not self.machines:
            raise ValueError("No sub-machines registered; cannot build product")

        self.composer.build()
        logger.info(
            f"Built product machine with {len(self.machines)} "
            f"sub-machines: {list(self.machines.keys())}"
        )

    def step(
        self, input_symbol: Input, context: Optional[TransitionContext] = None
    ) -> Dict[str, Tuple[AgentState, Output]]:
        """Advance the product by one input symbol.

        All sub-machines step synchronously on the same input.

        Args:
            input_symbol: The input (e.g., Input.LLM_RESPONSE)
            context: TransitionContext with metadata (agent_id, security_annotations, etc.)

        Returns:
            Dict mapping machine_id → (new_state, output)
            Example:
              {
                "governance": (AgentState.AUTHORIZATION, Output.NO_OUTPUT),
                "observability": (AgentState.RECORDING, Output.AUDIT_LOG),
                "transformation": (AgentState.PROCESSING, Output.NO_OUTPUT),
              }

        Raises:
            RuntimeError: If product not built, or if step fails
        """
        if not self.composer._built:
            raise RuntimeError("Product not built; call build() first")

        try:
            # Composer.step() returns List[(machine_id, new_state, output)]
            result_list = self.composer.step(input_symbol, context)
            
            # Convert to Dict[machine_id → (new_state, output)]
            result_dict = {
                machine_id: (new_state, output)
                for machine_id, new_state, output in result_list
            }
            
            logger.debug(
                f"Product step: input={input_symbol}, "
                f"result={result_dict}"
            )
            return result_dict
        except Exception as e:
            logger.error(f"Product step failed: {e}", exc_info=True)
            raise

    def reset(self) -> None:
        """Reset all sub-machines to their initial states."""
        self.composer.reset()
        logger.debug("Reset all sub-machines")

    @property
    def current_states(self) -> Dict[str, AgentState]:
        """Get current state of each sub-machine.

        Returns:
            Dict mapping machine_id → current state
            Example:
              {
                "governance": AgentState.AUTHORIZATION,
                "observability": AgentState.RECORDING,
                "transformation": AgentState.PROCESSING,
              }
        """
        if not self.composer._built:
            raise RuntimeError("Product not built; call build() first")
        return self.composer.current_states

    def __repr__(self) -> str:
        """String representation."""
        if not self.composer._built:
            return f"MealyProductIntegration(machines={list(self.machines.keys())}, built=False)"
        states = self.composer.current_states
        return (
            f"MealyProductIntegration("
            f"machines={list(self.machines.keys())}, "
            f"built=True, "
            f"current_states={states})"
        )


# Factory function for agent startup
def create_agent_product(
    governance_machine: MealyMachine,
    observability_machine: MealyMachine,
    transformation_machine: Optional[MealyMachine] = None,
) -> MealyProductIntegration:
    """Create and build the agent product machine.

    This is the main entry point for integrating Mealy machines into the agent.

    Args:
        governance_machine: GovernanceMachine instance
        observability_machine: ObservabilityMachine instance
        transformation_machine: Optional TransformationMachine instance

    Returns:
        Built MealyProductIntegration ready to step

    Example:
        product = create_agent_product(
            governance_machine=GovernancePlugin().machine,
            observability_machine=ObservabilityPlugin().machine,
        )
        agent._main_loop.product = product
        # Now use: outputs = product.step(input, context)
    """
    integration = MealyProductIntegration()

    # Register in order: governance (SECURITY-equivalent) first,
    # then observability (fail-open, doesn't block governance),
    # then transformation (reads security_annotations from metadata)
    integration.register_machine("governance", governance_machine)
    integration.register_machine("observability", observability_machine)

    if transformation_machine is not None:
        integration.register_machine("transformation", transformation_machine)

    integration.build()
    logger.info("Agent product initialized and built")
    return integration
