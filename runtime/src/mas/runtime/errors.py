"""Runtime errors for MAS Framework.

This module defines custom exceptions used throughout the runtime.
"""

from __future__ import annotations


class GovernanceError(Exception):
    """Raised when governance denies authorization or validation fails.
    
    This error is raised by MealyProductIntegration.execute_contract_call()
    when the governance machine returns a DENY decision during:
    - Authorization check (before contract execution)
    - Validation check (after contract execution)
    
    Example:
        >>> try:
        ...     result = product.execute_contract_call(
        ...         contract_type="tool",
        ...         operation="execute",
        ...         execute_fn=lambda: tool.execute(args)
        ...     )
        ... except GovernanceError as e:
        ...     logger.error(f"Governance denied: {e}")
    """
    pass


class ContractError(Exception):
    """Base class for contract-related errors."""
    pass


class InvalidTransitionError(Exception):
    """Raised when a Mealy machine transition is invalid.
    
    This can occur when:
    - No transition exists for (current_state, input) pair
    - Guard condition evaluates to False
    - Product machine is in an inconsistent state
    """
    pass
