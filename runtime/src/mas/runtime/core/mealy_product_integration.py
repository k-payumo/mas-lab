"""Mealy Machine Product Integration: Unified Composition of All Sub-Machines

LAYER: L1 — Mealy Machine Core (fully replaces L2 HookPlane)

This module composes contract-implementing sub-Mealy machines into a single
product machine. Instead of using hook phases (TRANSFORMATION → OBSERVABILITY),
we define one machine per contract and compose them explicitly.

Note: Governance (TBAC) is a proprietary extension, not shipped in this repo.

Architecture
============

Each contract (observability, transformation, etc.) is implemented as
a deterministic Mealy machine with:
  - Explicit states (e.g., IDLE, RECORDING for observability)
  - Pure transition guards (no side-effects, no global state)
  - Deterministic outputs (same input → same output always)

The product machine is the synchronous product of all sub-machines:
  - Product state: (obs_state, transform_state, ...)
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

We use GuardedProductComposer (not ParallelMealyComposer) here because:
  1. All sub-machines must step together synchronously
  2. Guards are preserved and evaluated at runtime (no dropping)
  3. Lazy expansion + caching provides warm-path performance
  4. Suitable for both offline analysis and production execution

GuardedProductComposer advantages:
  - O(1) warm-path step cost (after first encounter of state, input pair)
  - Full guard semantics preserved (no approximation)
  - Trace history and verification-friendly

Reference: formal_governance_and_ops.md §16.1, §19.4
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Optional, Tuple

from .mealy_machine import (
    AgentState,
    Input,
    MealyMachine,
    Output,
    TransitionContext,
)
from .mealy_composition import GuardedProductComposer
from ..errors import GovernanceError

logger = logging.getLogger(__name__)


def _check_governance_deny(
    step_outputs: Dict[str, Tuple[AgentState, Any]],
    call_label: str,
    phase: str,
) -> None:
    """Raise GovernanceError if any governance machine output signals DENY.
    
    Governance machines are registered under ids starting with "governance".
    This helper scans all governance outputs from a product step and raises
    if any machine returned Output.ABORT_EXECUTION.
    
    Args:
        step_outputs: Dict[machine_id → (new_state, output)] from product.step()
        call_label: Human-readable label for the call (e.g. "model.generate")
        phase: "authorization" or "validation"
    """
    for machine_id, (_, output) in step_outputs.items():
        if not machine_id.startswith("governance"):
            continue
        # Support both enum Output.ABORT_EXECUTION and duck-typed .decision == "DENY"
        denied = (
            output == Output.ABORT_EXECUTION
            or (hasattr(output, "decision") and output.decision == "DENY")
        )
        if denied:
            raise GovernanceError(
                f"Governance machine '{machine_id}' denied {phase} for {call_label}"
            )


# Cardinality constraints for each dimension
SINGLE_INSTANCE_DIMENSIONS = {
    "dp", "coordination", "transport", "session",
    "context", "model", "memory", "tool", "transformation",
}

MULTIPLE_INSTANCE_DIMENSIONS = {
    "governance", "observability",
}


def _get_base_dimension(machine_id: str) -> str:
    """Extract base dimension from machine_id.
    
    For multi-instance dimensions (governance, observability):
        observability_metrics -> observability
        governance_auth -> governance
    
    For single-instance dimensions:
        dp -> dp
        dp_backup -> dp (treated as base for cardinality check)
    """
    # Check multi-instance dimensions first
    for multi_dim in MULTIPLE_INSTANCE_DIMENSIONS:
        if machine_id == multi_dim or machine_id.startswith(f"{multi_dim}_"):
            return multi_dim
    
    # For single-instance, check if it starts with any known dimension
    for single_dim in SINGLE_INSTANCE_DIMENSIONS:
        if machine_id == single_dim or machine_id.startswith(f"{single_dim}_"):
            return single_dim
    
    # Unknown dimension (will be caught by registration warning)
    return machine_id


def _validate_cardinality(machines: Dict[str, MealyMachine]) -> None:
    """Validate cardinality constraints."""
    dimension_counts = {}
    for machine_id in machines.keys():
        base = _get_base_dimension(machine_id)
        dimension_counts[base] = dimension_counts.get(base, 0) + 1
    
    violations = []
    for dim, count in dimension_counts.items():
        if dim in SINGLE_INSTANCE_DIMENSIONS and count > 1:
            violations.append(f"{dim} (found {count} instances, expected 1)")
    
    if violations:
        raise ValueError(
            f"Cardinality constraint violated: {', '.join(violations)}"
        )


class MealyProductIntegration:
    """Synchronous product of all contract-implementing Mealy machines.

    Replaces the HookPlane (L2) entirely. Each contract is now a self-contained
    Mealy machine; the product orchestrates them.

    Uses GuardedProductComposer which:
      - Builds product states lazily on-demand
      - Preserves all guards (no dropping of conditions)
      - Caches expanded edges for O(1) warm-path performance
      - Safe for both offline analysis and runtime execution

    Attributes:
        composer: GuardedProductComposer building the product of all sub-machines
        machines: Dict[machine_id → MealyMachine] for reference
    """

    def __init__(self) -> None:
        """Initialize with empty product."""
        self.composer: GuardedProductComposer = GuardedProductComposer()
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
        """Initialize the product machine for stepping.

        GuardedProductComposer uses lazy initialization — the initial product
        state is built on the first step() call. This method is a no-op but
        provided for API compatibility with eager composers.

        Must be called (or not) after all machines are registered but before
        any step() calls. In practice, step() will auto-init if needed.

        Raises:
            ValueError: If no machines are registered
        """
        if not self.machines:
            raise ValueError("No sub-machines registered; cannot build product")

        # GuardedProductComposer auto-inits on first step
        logger.debug(
            f"Product machine initialized for {len(self.machines)} "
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
            RuntimeError: If step fails
        """
        if not self.machines:
            raise RuntimeError("No machines registered; product is empty")

        try:
            # Composer.step() returns List[(machine_id, new_state, output)]
            result_list = self.composer.step(input_symbol, context)
            
            # Convert to Dict[machine_id → (new_state, output)]
            result_dict = {
                machine_id: (new_state, output)
                for machine_id, new_state, output in result_list
            }
            
            # Include machines that didn't fire (stayed in current state, no output)
            for mid in self.machines.keys():
                if mid not in result_dict:
                    current_state = self.composer.current_states.get(mid)
                    if current_state is not None:
                        result_dict[mid] = (current_state, Output.NO_OUTPUT)
            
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
        return self.composer.current_states

    def execute_contract_call(
        self,
        contract_type: str,
        operation: str,
        execute_fn: Callable[[], Any],
        context: Optional[TransitionContext] = None,
    ) -> Any:
        """Execute a contract call with governance/observability wrapping.
        
        The 7-point wrapping pattern emerges naturally from the product composition:
        - Observability machines react to contract lifecycle events
        - Governance machines react to authorization/validation events
        - The product steps all machines synchronously

        The 7 input symbols emitted per contract call (see mealy-product-formal-design.md §3):

          Symbol 1:  {contract}_{op}_start          → Obs opens span; Gov notes start
          Symbol 2:  governance_authorize            → Gov checks; Obs records decision
          Symbol 3:  observability_pre_execute       → Obs records pre-execution snapshot
          [execute_fn() — outside product, preserves purity]
          Symbol 4b: {contract}_{op}_execute         → All machines notified with result
          Symbol 5:  observability_post_execute      → Obs records post-execution snapshot
          Symbol 6:  governance_validate             → Gov validates; Obs records decision
          Symbol 7:  {contract}_{op}_end             → Obs closes span

        Governance fires on symbols 2 and 6 only.
        Observability fires on all 7 symbols.
        Capability contracts fire at execute_fn() only (not a product step).

        This is formally equivalent to the former hook-plane ordering:
          pre_llm_call  (phase ≤19) → symbols 2, 3
          execute()                 → execute_fn()
          post_llm_call (phase ≥80) → symbols 4b, 5, 6

        Args:
            contract_type: Type of contract ("model", "tool", "memory", etc.)
            operation: Operation name ("generate", "execute", "read", etc.)
            execute_fn: Callable that executes the actual contract operation.
                        Called outside the product to preserve purity.
            context: TransitionContext with metadata (agent_id, etc.)

        Returns:
            The result from execute_fn()

        Raises:
            GovernanceError: If any governance machine signals DENY at symbols 2 or 6
            RuntimeError: If any product step fails
        """
        if context is None:
            context = TransitionContext(
                agent_id="unknown",
                current_input="contract_call"
            )
        
        # Enrich context with contract call metadata
        context.metadata.update({
            "contract_type": contract_type,
            "operation": operation,
        })
        
        # Symbol 1: {contract}_{op}_start — Obs opens span; Gov notes call start
        self.step(f"{contract_type}_{operation}_start", context)

        # Symbol 2: governance_authorize — Gov checks; Obs records decision
        auth_outputs = self.step("governance_authorize", context)
        _check_governance_deny(auth_outputs, f"{contract_type}.{operation}", "authorization")

        # Symbol 3: observability_pre_execute — Obs records pre-execution snapshot
        self.step("observability_pre_execute", context)

        # Symbol 4 (outside product): actual contract call — preserves product purity
        try:
            result = execute_fn()
        except Exception as e:
            context.metadata["error"] = str(e)
            self.step(f"{contract_type}_{operation}_error", context)
            raise

        context.metadata["result"] = result

        # Symbol 4b: {contract}_{op}_execute — product notified with result
        self.step(f"{contract_type}_{operation}_execute", context)

        # Symbol 5: observability_post_execute — Obs records post-execution snapshot
        self.step("observability_post_execute", context)

        # Symbol 6: governance_validate — Gov validates result; Obs records decision
        validate_outputs = self.step("governance_validate", context)
        _check_governance_deny(validate_outputs, f"{contract_type}.{operation}", "validation")

        # Symbol 7: {contract}_{op}_end — Obs closes span
        self.step(f"{contract_type}_{operation}_end", context)

        return result

    def __repr__(self) -> str:
        """String representation."""
        states = self.composer.current_states
        return (
            f"MealyProductIntegration("
            f"machines={list(self.machines.keys())}, "
            f"current_states={states})"
        )


# Factory function for agent startup
def create_agent_product(
    machines: Optional[Dict[str, MealyMachine]] = None,
    *,
    # Backward compatibility parameters (deprecated)
    governance_machine: Optional[MealyMachine] = None,
    observability_machine: Optional[MealyMachine] = None,
    transformation_machine: Optional[MealyMachine] = None,
    required: Optional[Set[str]] = None,
) -> MealyProductIntegration:
    """Create and build the agent product machine from arbitrary sub-machines.
    
    This factory supports the full design space of 10 contract dimensions:
      - Infrastructure: transport, session, observability
      - Capability: tool, model, memory, context
      - Orchestration: dp, coordination
      - Governance: governance
    
    See runtime/src/mas/runtime/contracts/DESIGN_SPACE.md for the complete taxonomy.

    Cardinality Constraints:
      - Single instance: dp, coordination, transport, session, context, model, memory, tool
      - Multiple instances: governance (multi-layer), observability (multi-channel)
      - Mandatory: observability (if no required set provided)

    Args:
        machines: Dict mapping dimension → MealyMachine instance
                  For multi-instance dimensions, use suffixes: governance_1, observability_metrics
                  Example:
                    {
                      "observability": ObservabilityMachine(),
                      "governance_authorization": GovernanceMachine(layer="auth"),
                      "governance_audit": GovernanceMachine(layer="audit"),
                      "context": ContextMachine(),
                      "tool": ToolMachine(),
                      "dp": DPMachine(pattern="ReAct"),
                    }
        required: Set of required dimension IDs (raises ValueError if missing)
                  Default: {"observability"} if not specified
        
        # DEPRECATED (backward compatibility only):
        governance_machine: Use machines={"governance": ...} instead
        observability_machine: Use machines={"observability": ...} instead  
        transformation_machine: Use machines={"transformation": ...} instead

    Returns:
        Built MealyProductIntegration ready to step

    Raises:
        ValueError: If required dimensions are missing or cardinality violated

    Example (new API):
        product = create_agent_product(
            machines={
                "observability": create_observability_machine(),
                "context": create_context_machine(),
            },
            required={"observability"},
        )

    Example (multi-instance):
        product = create_agent_product(
            machines={
                "governance_auth": create_governance_machine(layer="auth"),
                "governance_audit": create_governance_machine(layer="audit"),
                "observability_events": create_observability_machine(),
                "observability_metrics": create_observability_machine(),
            },
        )

    Example (old API, deprecated):
        product = create_agent_product(
            governance_machine=None,
            observability_machine=ObservabilityMachine(),
        )
    """
    integration = MealyProductIntegration()
    
    # Backward compatibility: convert old parameters to machines dict
    if machines is None:
        machines = {}
        if governance_machine is not None:
            machines["governance"] = governance_machine
        if observability_machine is not None:
            machines["observability"] = observability_machine
        if transformation_machine is not None:
            machines["transformation"] = transformation_machine
        
        # Log deprecation warning if old API was used
        if any([governance_machine, observability_machine, transformation_machine]):
            logger.warning(
                "create_agent_product with positional parameters is deprecated. "
                "Use machines={...} dict instead. See contracts/DESIGN_SPACE.md"
            )
    
    # Default required set if not specified
    if required is None:
        required = {"observability"}
    
    # Cardinality enforcement
    _validate_cardinality(machines)
    
    # Check required dimensions (handle multi-instance via base name)
    base_names = {_get_base_dimension(mid) for mid in machines.keys()}
    required_base = {_get_base_dimension(mid) for mid in required}
    missing = required_base - base_names
    if missing:
        raise ValueError(
            f"Required dimensions missing: {missing}. "
            f"Provided: {base_names}"
        )
    
    # Register all machines (order matters for composition semantics)
    # Standard order: infrastructure → capability → orchestration → governance
    dimension_order = [
        "transport", "session", "observability",  # Infrastructure
        "tool", "model", "memory", "context", "transformation",  # Capability
        "dp", "coordination",                     # Orchestration
        "governance",                             # Governance
    ]
    
    # Register in standard order (if present)
    for dim in dimension_order:
        if dim in machines:
            integration.register_machine(dim, machines[dim])
            logger.debug(f"Registered {dim} machine")
    
    # Register any extra machines not in standard order
    for dim, machine in machines.items():
        if dim not in dimension_order:
            integration.register_machine(dim, machine)
            logger.warning(
                f"Registered non-standard dimension '{dim}'. "
                f"Standard dimensions: {dimension_order}"
            )
    
    integration.build()
    logger.debug(
        f"Agent product initialized with {len(machines)} sub-machines: "
        f"{list(machines.keys())}"
    )
    return integration
