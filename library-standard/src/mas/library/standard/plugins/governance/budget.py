"""Budget Plugin — concrete implementation of BudgetContract.

Drop-in plugin for ``agent.yaml``::

    plugins:
      - class: BudgetPlugin
        config:
          max_tokens: 200000        # total in+out tokens for the run
          max_cost_usd: 2.00        # hard money ceiling
          max_tool_calls: 100       # prevent runaway ReAct loops
          max_llm_calls: 50
          on_exhausted: raise       # raise | abort | warn
          model_prices:             # optional override
            gpt-4o: [0.000005, 0.000015]   # [$/input-token, $/output-token]

Token deduction
---------------
Token counts are read from the ``response.usage`` object returned by the LLM
adapter.  The hook ``on_post_llm_call`` inspects the standard OpenAI API
``usage`` dict: ``{"prompt_tokens": N, "completion_tokens": M}``.  Unknown
response shapes fall back to character-count heuristics.

Cost estimation
---------------
Default prices (USD/token, as of Q1 2026 — update as needed):

  Model prefix          in $/tok    out $/tok
  ─────────────────────────────────────────────
  gpt-4o                0.000005    0.000015
  gpt-4o-mini           0.00000015  0.00000060
  gpt-4-turbo           0.00001     0.00003
  gpt-4                 0.00003     0.00006
  gpt-3.5-turbo         0.0000005   0.0000015
  claude-3-5-sonnet     0.000003    0.000015
  claude-3-5-haiku      0.0000008   0.000004
  claude-3-opus         0.000015    0.000075
  gemini-1.5-pro        0.00000125  0.000005
  gemini-1.5-flash      0.000000075 0.0000003
  vertex_ai/*           (same as Gemini by prefix)
  *                     0.000002    0.000006   (conservative default)
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from mas.runtime.contracts.budget_contract import BudgetContract, BudgetExhausted, BudgetInterrupt, BudgetUsage

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Default price table  [input $/token, output $/token]
# ---------------------------------------------------------------------------

_DEFAULT_PRICES: List[Tuple[str, float, float]] = [
    # OpenAI
    ("gpt-4o-mini",           0.00000015, 0.00000060),
    ("gpt-4o",                0.000005,   0.000015),
    ("gpt-4-turbo",           0.00001,    0.00003),
    ("gpt-4",                 0.00003,    0.00006),
    ("gpt-3.5-turbo",         0.0000005,  0.0000015),
    # Anthropic Claude
    ("claude-3-5-haiku",      0.0000008,  0.000004),
    ("claude-3-5-sonnet",     0.000003,   0.000015),
    ("claude-3-opus",         0.000015,   0.000075),
    ("claude-3-haiku",        0.00000025, 0.00000125),
    ("claude-3-sonnet",       0.000003,   0.000015),
    # Google
    ("gemini-1.5-flash",      0.000000075, 0.0000003),
    ("gemini-1.5-pro",        0.00000125,  0.000005),
    ("gemini-2.0-flash",      0.0000001,   0.0000004),
    ("vertex_ai/",            0.00000125,  0.000005),   # prefix match
    # Fallback
    ("",                      0.000002,    0.000006),   # conservative default
]


def _price_for(model: str) -> Tuple[float, float]:
    """Return (price_in, price_out) for a model name by prefix matching."""
    model_lower = (model or "").lower()
    for prefix, p_in, p_out in _DEFAULT_PRICES:
        if not prefix or model_lower.startswith(prefix):
            return p_in, p_out
    return (0.000002, 0.000006)  # fallback


# ---------------------------------------------------------------------------
# BudgetPlugin
# ---------------------------------------------------------------------------

class BudgetPlugin(BudgetContract):
    """Concrete budget enforcement plugin.

    Parameters
    ----------
    max_tokens:     Hard ceiling on total (input + output) tokens.
    max_cost_usd:   Hard ceiling on estimated cost in USD.
    max_tool_calls: Hard ceiling on tool call count.
    max_llm_calls:  Hard ceiling on LLM call count.
    on_exhausted:   ``"raise"`` (default) | ``"abort"`` | ``"warn"`` | ``"interrupt"``.
    model_prices:   Override dict ``{model_prefix: [price_in, price_out]}``.
    """

    # Plugin metadata
    plugin_id   = "budget_plugin@v1"
    implements  = ["budget"]   # fulfills BudgetContract
    requires    = []           # self-contained
    governed_by = []           # IS a governance plugin; not governed by others

    def __init__(
        self,
        max_tokens: Optional[int] = None,
        max_cost_usd: Optional[float] = None,
        max_tool_calls: Optional[int] = None,
        max_llm_calls: Optional[int] = None,
        on_exhausted: str = "raise",
        model_prices: Optional[Dict[str, List[float]]] = None,
    ) -> None:
        super().__init__()
        self._max_tokens = max_tokens
        self._max_cost_usd = max_cost_usd
        self._max_tool_calls = max_tool_calls
        self._max_llm_calls = max_llm_calls
        self._on_exhausted = on_exhausted
        self._price_overrides: List[Tuple[str, float, float]] = []
        if model_prices:
            for prefix, prices in model_prices.items():
                self._price_overrides.append((prefix, prices[0], prices[1]))

        # Counters (mutable, lock-protected for thread safety)
        self._tokens_in = 0
        self._tokens_out = 0
        self._cost_usd = 0.0
        self._tool_calls = 0
        self._llm_calls = 0
        self._start_time = time.monotonic()
        self._lock = threading.Lock()

    # ---- BudgetContract abstract ----------------------------------------

    def check_llm_call(self, prompt: Any, **kwargs: Any) -> Optional[Any]:
        """Check budget before LLM call (called directly by runtime after assembly)."""
        if self._max_llm_calls and self._llm_calls >= self._max_llm_calls:
            self._handle("llm_calls", self._llm_calls, self._max_llm_calls)
        if self._max_tokens and (self._tokens_in + self._tokens_out) >= self._max_tokens:
            self._handle("tokens", self._tokens_in + self._tokens_out, self._max_tokens)
        if self._max_cost_usd and self._cost_usd >= self._max_cost_usd:
            self._handle("cost_usd", self._cost_usd, self._max_cost_usd)
        return None  # proceed

    def record_llm_call(self, prompt: Any, response: Any, **kwargs: Any) -> None:
        """Record token/cost usage after LLM response (called directly by runtime)."""
        n_in, n_out = self._extract_usage(response)
        model = self._extract_model(response, kwargs)
        p_in, p_out = self._effective_price(model)
        with self._lock:
            self._llm_calls += 1
            self._tokens_in += n_in
            self._tokens_out += n_out
            self._cost_usd += n_in * p_in + n_out * p_out
            calls = self._llm_calls
            total_tok = self._tokens_in + self._tokens_out
            total_cost = self._cost_usd
        logger.debug(
            "[BudgetPlugin] call #%d: +%d/%d tok, +$%.6f | total %.0f tok / $%.4f",
            calls, n_in, n_out, n_in * p_in + n_out * p_out, total_tok, total_cost,
        )

    def on_pre_tool_call(
        self, tool_name: str, arguments: Dict[str, Any], **kwargs: Any
    ) -> Optional[Dict[str, Any]]:
        """Block tool call if tool-call budget is exceeded."""
        with self._lock:
            if self._max_tool_calls and self._tool_calls >= self._max_tool_calls:
                self._handle("tool_calls", self._tool_calls, self._max_tool_calls)
            self._tool_calls += 1
        return None  # proceed

    def get_usage(self) -> BudgetUsage:
        return BudgetUsage(
            tokens_in=self._tokens_in,
            tokens_out=self._tokens_out,
            cost_usd=self._cost_usd,
            tool_calls=self._tool_calls,
            llm_calls=self._llm_calls,
            wall_seconds=time.monotonic() - self._start_time,
            max_tokens=self._max_tokens,
            max_cost_usd=self._max_cost_usd,
            max_tool_calls=self._max_tool_calls,
            max_llm_calls=self._max_llm_calls,
        )

    def is_exhausted(self) -> bool:
        u = self.get_usage()
        if self._max_tokens and u.tokens_total >= self._max_tokens:
            return True
        if self._max_cost_usd and u.cost_usd >= self._max_cost_usd:
            return True
        if self._max_tool_calls and u.tool_calls >= self._max_tool_calls:
            return True
        if self._max_llm_calls and u.llm_calls >= self._max_llm_calls:
            return True
        return False

    def reset(self) -> None:
        with self._lock:
            self._tokens_in = self._tokens_out = self._tool_calls = self._llm_calls = 0
            self._cost_usd = 0.0
            self._start_time = time.monotonic()

    # ---- helpers ---------------------------------------------------------

    def _handle(self, dimension: str, used: float, limit: float) -> None:
        usage = self.get_usage()
        if self._on_exhausted == "raise":
            raise BudgetExhausted(dimension, used, limit)
        elif self._on_exhausted == "interrupt":
            # Soft policy stop: the runtime catches BudgetInterrupt before the
            # generic exception handler and routes to INTERRUPTED (not ERROR).
            raise BudgetInterrupt(dimension, used, limit)
        elif self._on_exhausted == "warn":
            logger.warning(
                "[BudgetPlugin] CEILING REACHED: %s — %.2f / %.2f. "
                "Full usage: %s", dimension, used, limit, usage.to_dict()
            )
        # "abort" uses ControlContract; requires injection — logged for now
        elif self._on_exhausted == "abort":
            logger.error(
                "[BudgetPlugin] Budget abort: %s — %.2f / %.2f", dimension, used, limit
            )
            raise BudgetExhausted(dimension, used, limit)

    def _extract_usage(self, response: Any) -> Tuple[int, int]:
        """Extract (prompt_tokens, completion_tokens) from response."""
        # Standard OpenAI SDK response
        if hasattr(response, "usage") and response.usage:
            u = response.usage
            return (
                getattr(u, "prompt_tokens", 0) or 0,
                getattr(u, "completion_tokens", 0) or 0,
            )
        # Dict form (litellm, proxied)
        if isinstance(response, dict) and "usage" in response:
            u = response["usage"]
            return u.get("prompt_tokens", 0), u.get("completion_tokens", 0)
        # Heuristic fallback: character count / 4
        text = str(response)
        return 0, max(1, len(text) // 4)

    def _extract_model(self, response: Any, kwargs: Dict[str, Any]) -> str:
        """Best-effort model name extraction."""
        if hasattr(response, "model"):
            return response.model or ""
        if isinstance(response, dict) and "model" in response:
            return response["model"] or ""
        return kwargs.get("model", "") or ""

    def _effective_price(self, model: str) -> Tuple[float, float]:
        model_lower = (model or "").lower()
        for prefix, p_in, p_out in self._price_overrides:
            if not prefix or model_lower.startswith(prefix):
                return p_in, p_out
        return _price_for(model)
