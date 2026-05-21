"""Governance plugins — budget, circuit breaker, guardrails, HITL.

These plugins implement control policies at contract boundaries:
  - BudgetPlugin            — token/cost budget enforcement
  - CircuitBreakerPlugin    — error-rate circuit breaker
  - GuardBundle / GuardCheck — composable pre/post guard checks
  - GuardrailPlugin         — LLM output guardrails (regex, LLM judge)
  - HITLPlugin              — human-in-the-loop approval gates
"""

from mas.library.standard.plugins.governance.budget import BudgetPlugin
from mas.library.standard.plugins.governance.circuit_breaker import CircuitBreakerPlugin, CircuitState
from mas.library.standard.plugins.governance.guard_bundle import GuardBundle, GuardCheck
from mas.library.standard.plugins.governance.guardrail import GuardrailPlugin
from mas.library.standard.plugins.governance.hitl import HITLPlugin

# Backward-compatible alias
BudgetGovernancePlugin = BudgetPlugin

__all__ = [
    "BudgetGovernancePlugin",
    "BudgetPlugin",
    "CircuitBreakerPlugin",
    "CircuitState",
    "GuardBundle",
    "GuardCheck",
    "GuardrailPlugin",
    "HITLPlugin",
]
