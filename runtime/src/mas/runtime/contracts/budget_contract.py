"""Budget Contract — token, cost, and call-rate governance boundary.

Paper reference: Section C3 (Resource Exhaustion), Section C9 (Cost Explosion).

Framing
-------
The LLM kernel is an *untrusted oracle* whose API calls carry a monetary and
capacity cost.  Left uncontrolled a single run can exhaust a monthly API budget
in minutes (ReAct with a bad termination condition, recursive delegation
spirals, accidental bulk-processing loops).  The ``BudgetContract`` places a
*formal, deterministic ceiling* on these costs at the hook boundary — before the
LLM call fires, before the tool call executes — matching the Petri Net token
bucket semantics described in the paper (§4.2, §C3).

Three dimensions of control
----------------------------
1. **Token budget**: cumulative input + output tokens across all LLM calls in a
   run.  Checked in ``on_pre_llm_call``; deducted in ``on_post_llm_call`` from
   the response ``usage`` metadata.
2. **Cost budget** (USD): estimated cost = tokens × price_per_token, derived from
   a built-in model price table that can be overridden.  Same hooks as tokens.
3. **Tool-call budget**: maximum number of tool executions per run.  Prevents
   infinite ReAct loops.  Checked in ``on_pre_tool_call``.

Exhaustion policy
-----------------
When any ceiling is hit:
- ``"raise"``  (default) — raises ``BudgetExhausted`` before the call fires.
- ``"abort"``  — calls ``ControlContract.abort()`` if a control plugin is wired.
- ``"warn"``   — logs a warning and allows the call through (monitoring mode).

Petri Net analogy
-----------------
``max_tokens`` maps to a place with token capacity ``max_tokens``.  Each LLM
call consumes ``n_tokens`` tokens from the place.  When it empties the
``on_pre_llm_call`` transition is disabled — the agent is forced into
``S_BUDGET_EXHAUSTED``.
"""
from __future__ import annotations

import time
from abc import abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from mas.runtime.contracts.base import (  # noqa: F401
    BasePlugin,  # L3->L3
    GovernanceContract,
    PolicyViolation,
    Cardinality,
)

# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class BudgetExhausted(RuntimeError):
    """Raised when a budget ceiling is reached and policy == 'raise'."""
    def __init__(self, dimension: str, used: float, limit: float) -> None:
        self.dimension = dimension
        self.used = used
        self.limit = limit
        super().__init__(
            f"Budget exhausted: {dimension} — used {used:.2f} / limit {limit:.2f}"
        )


class BudgetInterrupt(BudgetExhausted):
    """Soft sentinel raised when policy == 'interrupt'.

    The runtime catches this *before* the generic ``except Exception`` handler
    and routes to ``AgentState.INTERRUPTED`` instead of ``AgentState.ERROR``.
    This preserves the conversation context and allows the calling system to
    inspect the partial result rather than treating it as an unexpected failure.
    """
    pass


# ---------------------------------------------------------------------------
# Usage snapshot
# ---------------------------------------------------------------------------

@dataclass
class BudgetUsage:
    """Read-only snapshot of accumulated costs for a run."""

    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    tool_calls: int = 0
    llm_calls: int = 0
    wall_seconds: float = 0.0

    # Limits at snapshot time (None = unlimited)
    max_tokens: Optional[int] = None
    max_cost_usd: Optional[float] = None
    max_tool_calls: Optional[int] = None
    max_llm_calls: Optional[int] = None

    @property
    def tokens_total(self) -> int:
        return self.tokens_in + self.tokens_out

    @property
    def token_pct(self) -> Optional[float]:
        if self.max_tokens:
            return self.tokens_total / self.max_tokens * 100
        return None

    @property
    def cost_pct(self) -> Optional[float]:
        if self.max_cost_usd:
            return self.cost_usd / self.max_cost_usd * 100
        return None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tokens": {"in": self.tokens_in, "out": self.tokens_out, "total": self.tokens_total},
            "cost_usd": round(self.cost_usd, 6),
            "tool_calls": self.tool_calls,
            "llm_calls": self.llm_calls,
            "wall_seconds": round(self.wall_seconds, 2),
            "limits": {
                "max_tokens": self.max_tokens,
                "max_cost_usd": self.max_cost_usd,
                "max_tool_calls": self.max_tool_calls,
                "max_llm_calls": self.max_llm_calls,
            },
        }


# ---------------------------------------------------------------------------
# Abstract contract
# ---------------------------------------------------------------------------

class BudgetContract(GovernanceContract, BasePlugin):
    """Abstract budget governance contract.  Taxonomy: GovernanceContract.

    Enforces LIFETIME CEILINGS on token / cost / call consumption.
    Distinct from Petri net rate limits (which enforce flow throughput
    and reset per firing); these counters are monotonically decreasing
    and never reset during a run.

    Registered as ``"budget"`` in ContractRegistry (auto-registration via
    ``GovernanceContract.__init_subclass__``).

    Subclass and implement the abstract methods, or use ``BudgetPlugin``
    directly (in ``mas.runtime.plugins.budget_plugin``).

    Hook integration
    ----------------
    This contract provides lifecycle methods called explicitly by the runtime::

        check_llm_call(prompt, **kw)           → check token/cost/call budget
        record_llm_call(prompt, response, **kw) → deduct from budget
        on_pre_tool_call(tool_name, args, **kw) → check tool-call budget (hook)
        get_usage() → BudgetUsage              → query current counters
        is_exhausted() → bool                  → quick check

    ``check_llm_call`` and ``record_llm_call`` are invoked directly by the
    runtime (not via the hook bus) to ensure correct ordering: check fires
    after context assembly, record fires immediately after the LLM response.
    ``on_pre_tool_call`` remains a governance hook (blocking, fires before
    each tool execution).
    """

    contract_id = "budget"
    cardinality = Cardinality.AT_MOST_ONE

    # ---- abstract -------------------------------------------------------

    @abstractmethod
    def check_llm_call(self, prompt: Any, **kwargs: Any) -> Optional[Any]:
        """Check budget before each LLM API call.

        Called directly by the runtime after context assembly.
        Returns:
            ``None`` to proceed, or raises ``BudgetExhausted``.
        """

    @abstractmethod
    def record_llm_call(self, prompt: Any, response: Any, **kwargs: Any) -> None:
        """Record token/cost usage after each LLM API call.

        Called directly by the runtime after the LLM response is received.
        """

    @abstractmethod
    def on_pre_tool_call(
        self, tool_name: str, arguments: Dict[str, Any], **kwargs: Any
    ) -> Optional[Dict[str, Any]]:
        """Called before each tool execution.

        Returns:
            ``None`` to proceed, or raises ``BudgetExhausted``.
        """

    @abstractmethod
    def get_usage(self) -> BudgetUsage:
        """Return a snapshot of current accumulated usage."""

    @abstractmethod
    def is_exhausted(self) -> bool:
        """True if any budget dimension has been reached."""

    @abstractmethod
    def reset(self) -> None:
        """Reset all counters (e.g., start of a new session turn)."""
