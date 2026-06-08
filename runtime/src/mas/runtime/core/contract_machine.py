"""ContractMachine — lightweight Mealy machine for contract-call envelopes.

Unlike ``MealyMachine`` (which uses the closed ``Input`` enum), a
``ContractMachine`` accepts **any hashable string** as input symbol.  This
lets each contract define its own alphabet without touching the core enums.

The machine is intentionally minimal:
  - States are plain strings.
  - Inputs are plain strings (from ``contract_symbols.py``).
  - Outputs are plain strings or ``Output`` enum values.
  - Guards are ``Callable[[TransitionContext], bool]``.

The ``GuardedProductComposer`` already accepts any hashable as input symbol
(it indexes by the raw value).  ``ContractMachine`` is therefore a drop-in
replacement for ``MealyMachine`` inside the product.

Reference: automaton-product-model.md §2, §3.4
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from .mealy_machine import Output, TransitionContext

logger = logging.getLogger(__name__)

# Sentinel — returned when no transition fires (machine stays silent)
_NO_TRANSITION = object()


@dataclass
class ContractTransition:
    """One edge in a ContractMachine."""

    from_state: str
    input_symbol: str
    to_state: str
    output: Any  # Output enum value or plain string
    guard: Optional[Callable[[TransitionContext], bool]] = None

    def can_fire(self, ctx: TransitionContext) -> bool:
        return self.guard is None or self.guard(ctx)


class ContractMachine:
    """Mealy machine with a string-based open alphabet.

    Usage::

        m = ContractMachine(initial_state="IDLE")
        m.add("IDLE", "model_generate_start", "OPEN",   Output.AUDIT_LOG)
        m.add("OPEN", "governance_authorize",  "OPEN",   Output.AUDIT_LOG)
        m.add("OPEN", "model_generate_end",    "IDLE",   Output.AUDIT_LOG)

    The machine is compatible with ``GuardedProductComposer.add_machine()``.
    It exposes the same ``transitions`` dict shape that the composer reads:
    ``{(state, input_symbol): [ContractTransition, ...]}``
    and the same ``initial_state`` / ``current_state`` attributes.
    """

    def __init__(self, initial_state: str = "IDLE") -> None:
        self.initial_state: str = initial_state
        self.current_state: str = initial_state
        # Same shape as MealyMachine.transitions — composer reads this dict
        self.transitions: Dict[Tuple[str, str], List[ContractTransition]] = {}
        self.trace: List[Tuple[str, str, Any]] = []

    # ------------------------------------------------------------------
    # Builder API
    # ------------------------------------------------------------------

    def add(
        self,
        from_state: str,
        input_symbol: str,
        to_state: str,
        output: Any = Output.NO_OUTPUT,
        guard: Optional[Callable[[TransitionContext], bool]] = None,
    ) -> "ContractMachine":
        """Add a transition (fluent — returns self)."""
        t = ContractTransition(from_state, input_symbol, to_state, output, guard)
        key = (from_state, input_symbol)
        self.transitions.setdefault(key, []).append(t)
        return self

    # Alias matching MealyMachine API used by tests
    def add_transition(
        self,
        from_state: str,
        input_symbol: str,
        to_state: str,
        output_symbol: Any = Output.NO_OUTPUT,
        guard: Optional[Callable[[TransitionContext], bool]] = None,
    ) -> None:
        self.add(from_state, input_symbol, to_state, output_symbol, guard)

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    def step(
        self,
        input_symbol: str,
        context: Optional[TransitionContext] = None,
    ) -> Any:
        """Fire the first enabled transition for (current_state, input_symbol).

        Returns the output value, or ``Output.NO_OUTPUT`` if no transition
        is defined (machine stays silent — not an error).
        """
        if context is None:
            context = TransitionContext(agent_id="unknown", current_input=input_symbol)

        key = (self.current_state, input_symbol)
        candidates = self.transitions.get(key, [])

        for t in candidates:
            if t.can_fire(context):
                prev = self.current_state
                self.current_state = t.to_state
                self.trace.append((prev, input_symbol, t.output))
                return t.output

        # No transition — silent (not an error; machine stays in current state)
        return Output.NO_OUTPUT

    def reset(self) -> None:
        self.current_state = self.initial_state
        self.trace.clear()

    # ------------------------------------------------------------------
    # Compatibility shim for GuardedProductComposer
    # ------------------------------------------------------------------

    @property
    def states(self) -> set:
        """All states mentioned in transitions (plus initial)."""
        s: set = {self.initial_state}
        for (fs, _), ts_list in self.transitions.items():
            s.add(fs)
            for t in ts_list:
                s.add(t.to_state)
        return s
