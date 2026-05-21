"""Governance contracts — POLICY over capabilities.

All contracts in this sub-package enforce constraints on what an agent is
ALLOWED to do.  They are applied by the runtime as cross-cutting concerns
at hook boundaries — not consumed by plugins.

Each governance contract:
  - Extends ``GovernanceContract`` (which extends ``ContractBase``)
  - Raises ``PolicyViolation`` (or a domain subclass) when a check fails
  - Maintains monotonically-decreasing counters (never reset mid-run)
  - Is topology-NEUTRAL — can be added/removed without touching the Mealy
    machine structure or capability contract implementations

Registered contract IDs
────────────────────────
  budget   → BudgetContract   (token / cost / call-rate ceilings)
  sandbox  → SandboxContract  (filesystem + shell + network policy)
  tbac     → TBACContract     (task-based access control)

Petri net rate limits vs GovernanceContract
────────────────────────────────────────────
Petri net place-bounded transitions:
  - Enforce FLOW RATE — tokens are restored after each firing
  - Structural: baked into the machine topology
  - Temporary blocking: machine resumes when tokens replenish

GovernanceContract:
  - Enforces LIFETIME CEILINGS — counters decrement, never reset
  - Cross-cutting: applied via hook composition, topology-neutral
  - Terminal transition: exhaustion → S_BUDGET_EXHAUSTED (no recovery)

See §28 of formal_governance_and_ops.md for the formal proof of orthogonality.
"""

from mas.runtime.contracts.budget_contract import (
    BudgetContract,
    BudgetExhausted,
    BudgetUsage,
)
from mas.runtime.contracts.sandbox_contract import (
    SandboxContract,
    SandboxPolicy,
    SandboxViolation,
    IsolationLevel,
    EgressRule,
)
from mas.runtime.contracts.tbac_contract import (
    TBACContract,
    TBACViolation,
    LocalTBACPlugin,
    TaskContext,
    TaskType,
)
from mas.runtime.contracts.base import PolicyViolation
from mas.runtime.contracts.routing_contract import RoutingContract
from mas.runtime.contracts.governance.policy_engine import (
    GovernancePolicyEngine,
    PolicyDefinition,
    PolicyTrigger,
    ConditionEvaluator,
    HITLRequest,
    GovernancePolicyEvent,
)

__all__ = [
    # Base
    "PolicyViolation",
    # Budget
    "BudgetContract",
    "BudgetExhausted",
    "BudgetUsage",
    # Sandbox
    "SandboxContract",
    "SandboxPolicy",
    "SandboxViolation",
    "IsolationLevel",
    "EgressRule",
    # TBAC
    "TBACContract",
    "TBACViolation",
    "LocalTBACPlugin",
    "TaskContext",
    "TaskType",
    # Routing
    "RoutingContract",
    # Policy Engine
    "GovernancePolicyEngine",
    "PolicyDefinition",
    "PolicyTrigger",
    "ConditionEvaluator",
    "HITLRequest",
    "GovernancePolicyEvent",
]
