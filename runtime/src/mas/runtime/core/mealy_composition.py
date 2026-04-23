# LAYER: L1 — Mealy Machine Core  (OS analogue: Kernel / Scheduler)
# -------------------------------------------------------------------
# Mealy machine composition strategies.
#
# The agent runtime can have N Mealy machines active simultaneously —
# the base agent machine plus any TypeB (sub-Mealy) plugins that bring
# their own state machine (e.g. a governance machine, a planning machine).
#
# Two composition strategies (pluggable via MealyComposer ABC):
#
#   ParallelMealyComposer  — DEFAULT
#     Evolves each machine independently on the same input.
#     No product explosion.  Joint output = union of individual outputs.
#     O(N · |S|) step cost.
#
#   ProductMealyComposer   — ALTERNATIVE (not used by default)
#     Computes the synchronous product Q1 × Q2 × … × QN up-front.
#     Joint state is a tuple; single machine thereafter.
#     Exponential in N but admits offline property proofs over the full
#     product (e.g. "no path in the product reaches (ACTING, BLOCKED)").
#
# Selection is pluggable: any class implementing MealyComposer can be
# passed to AgentMainLoop.  The default is ParallelMealyComposer.
#
# Reference: §16.1, §19.4 of formal_governance_and_ops.md

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from itertools import product as _cartesian
from typing import Callable, ClassVar, Dict, List, Optional, Set, Tuple, Type, Union

from .mealy_machine import (
    AgentState,
    Input,
    MealyMachine,
    Output,
    TransitionContext,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Abstract composer interface
# ---------------------------------------------------------------------------

class MealyComposer(ABC):
    """Abstract composition strategy for N Mealy machines.

    Implementors decide *how* multiple machines are stepped together.
    The interface is intentionally minimal — a single :meth:`step` and
    a :meth:`reset`.
    """

    @abstractmethod
    def add_machine(self, machine_id: str, machine: MealyMachine) -> None:
        """Register a machine under a unique identifier."""

    @abstractmethod
    def step(
        self,
        input_symbol: Input,
        context: Optional[TransitionContext] = None,
    ) -> List[Tuple[str, AgentState, Output]]:
        """Advance all machines by one input symbol.

        Returns:
            List of ``(machine_id, new_state, output)`` triples — one per
            machine that successfully fired a transition.  Machines that have
            no enabled transition for the given input are skipped (their state
            is unchanged).
        """

    @abstractmethod
    def reset(self) -> None:
        """Reset all machines to their initial states."""

    @property
    @abstractmethod
    def current_states(self) -> Dict[str, AgentState]:
        """Snapshot of each machine's current state."""


# ---------------------------------------------------------------------------
# Parallel composition (DEFAULT)
# ---------------------------------------------------------------------------

class ParallelMealyComposer(MealyComposer):
    """Evolve N machines in parallel on the same input stream.

    This is the default composition strategy.  Each machine is stepped
    independently; their outputs are collected and returned together.

    No product space is ever computed, so the step cost grows linearly with
    the number of registered machines — safe for the 3–5 machines typical of
    a production agent.

    Machines that raise ``ValueError`` for a given input (no enabled
    transition) are silently skipped and remain in their current state.
    This matches the semantics of an optional sub-Mealy plugin: if a plugin's
    machine has nothing to say about an input, it stays idle.

    **Equivalence with ProductMealyComposer**:
    The two strategies produce the same per-component state transitions *only*
    when all transitions are unguarded.  This composer is the runtime-correct
    choice: guards are evaluated at step time against the live
    ``TransitionContext``, so runtime-dependent conditions (``tool_requested``,
    ``approved``, etc.) are respected.  The product composer drops guards
    at build time and is therefore an under-approximation; use it for offline
    model checking only.

    Determinism contract: if *all* machines are deterministic (see
    ``MealyMachine.is_deterministic()``), the parallel composition is also
    deterministic — each machine uniquely maps (state, input) to output.
    The joint output sequence is the concatenation of the individual output
    sequences in machine registration order.
    """

    def __init__(self) -> None:
        # Ordered dict so registration order is preserved
        self._machines: Dict[str, MealyMachine] = {}
        # Input-alphabet index: maps each Input symbol to the list of machine_ids
        # that declare AT LEAST ONE transition for that symbol (from any state).
        # Machines absent from the index for a given symbol have no transitions
        # for it whatsoever and are skipped in step(), eliminating useless lookup.
        self._input_index: Dict[Input, List[str]] = {}

    def add_machine(self, machine_id: str, machine: MealyMachine) -> None:
        if machine_id in self._machines:
            raise ValueError(
                f"Machine '{machine_id}' already registered. "
                "Use a unique id per machine."
            )
        self._machines[machine_id] = machine
        # Update the input-alphabet index incrementally
        inputs_seen: set = set()
        for (_, input_sym) in machine.transitions:
            if input_sym not in inputs_seen:
                inputs_seen.add(input_sym)
                self._input_index.setdefault(input_sym, []).append(machine_id)
        logger.debug(
            "ParallelMealyComposer: registered machine '%s' (handles %d input symbols)",
            machine_id, len(inputs_seen),
        )

    def step(
        self,
        input_symbol: Input,
        context: Optional[TransitionContext] = None,
    ) -> List[Tuple[str, AgentState, Output]]:
        results: List[Tuple[str, AgentState, Output]] = []

        # Only iterate machines that have at least one transition for this
        # input symbol anywhere in their transition table.  Machines not in
        # the index would raise ValueError in step() regardless — skip them.
        target_ids = self._input_index.get(input_symbol)
        if target_ids is None:
            return []  # No machine handles this input symbol at all

        for machine_id in target_ids:
            machine = self._machines[machine_id]
            try:
                output = machine.step(input_symbol, context)
                results.append((machine_id, machine.current_state, output))
            except ValueError:
                # Current state has no enabled transition for this input even
                # though the machine declares the input in another state.
                pass

        return results

    def reset(self) -> None:
        for machine in self._machines.values():
            machine.reset()

    @property
    def current_states(self) -> Dict[str, AgentState]:
        return {mid: m.current_state for mid, m in self._machines.items()}

    def __repr__(self) -> str:
        ids = list(self._machines.keys())
        return f"ParallelMealyComposer(machines={ids})"


# ---------------------------------------------------------------------------
# Product composition (ALTERNATIVE — not used by default)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ProductState:
    """A joint state in the synchronous product Q1 × Q2 × … × QN."""

    components: Tuple[AgentState, ...]  # one per registered machine, in order

    def __str__(self) -> str:
        return "(" + ", ".join(s.value for s in self.components) + ")"


@dataclass
class ProductTransition:
    """A transition in the product machine."""

    from_state: ProductState
    input_symbol: Input
    to_state: ProductState
    outputs: Tuple[Output, ...]  # one per component; NO_OUTPUT where no transition fires


class ProductMealyComposer(MealyComposer):
    """Synchronous product composition.

    Computes Q = Q1 × Q2 × … × QN up-front during :meth:`build`.  After
    building, the composed machine is a single ``MealyMachine``-like object
    over ``ProductState`` values.

    **When to use**: offline property verification.  The product machine
    can be exported to DOT / TAPAAL and fed to a model checker that needs
    to reason over the *joint* reachable state space — e.g. "no product state
    with base=ACTING and governance=BLOCKED is reachable from the initial
    state".  Such properties require the cross-product to be materialised.

    **Equivalence with ParallelMealyComposer**:
    The two strategies are equivalent *only* when all transitions are
    unguarded.  The parallel composer evaluates guards at runtime against the
    live ``TransitionContext``; the product composer runs offline and silently
    drops guarded transitions (treating them as absent).  A guarded transition
    that would fire at runtime simply does not exist in the product graph.

    Consequence: if you use guarded transitions in the standard agent machine
    (which the real runtime does), the product graph is an *under-approximation*
    of the actual state space.  This is acceptable for offline safety proofs
    (proving "no forbidden state is reachable in the unguarded skeleton") but
    the product must not be used as the live runtime composer if guards carry
    runtime-dependent logic.

    **Scalability**: state space is |Q1| × |Q2| × … × |QN|.  For a base
    agent machine (8 states) + one governance machine (4 states): 32 product
    states — manageable.  For 5 machines of 8 states each: 32 768 states.
    Do not use at runtime for large N.

    **Not used by default** — pass ``ProductMealyComposer`` to
    ``AgentMainLoop`` only when you need offline model checking.
    """

    def __init__(self) -> None:
        self._source_machines: Dict[str, MealyMachine] = {}
        self._machine_order: List[str] = []   # stable insertion order
        self._built = False
        self._has_guards = False  # set to True in build() if guarded transitions detected

        # Product machine state
        self._product_transitions: Dict[Tuple[ProductState, Input], ProductState] = {}
        self._product_outputs: Dict[Tuple[ProductState, Input], Tuple[Output, ...]] = {}
        self._initial_state: Optional[ProductState] = None
        self._current_state: Optional[ProductState] = None

    # -- Registration (before build) ----------------------------------------

    def add_machine(self, machine_id: str, machine: MealyMachine) -> None:
        if self._built:
            raise RuntimeError(
                "Cannot add machines after ProductMealyComposer.build() has been called."
            )
        self._source_machines[machine_id] = machine
        self._machine_order.append(machine_id)

    # -- Product construction -----------------------------------------------

    def build(self) -> None:
        """Compute the synchronous product.

        Must be called once before :meth:`step`.  Enumerates all reachable
        product states via BFS over the individual transition tables.
        """
        if not self._source_machines:
            raise RuntimeError("No machines registered — nothing to build.")

        machines = [self._source_machines[mid] for mid in self._machine_order]

        # Initial product state
        initial = ProductState(
            components=tuple(m.initial_state for m in machines)
        )
        self._initial_state = initial
        self._current_state = initial

        # BFS over product states
        visited: Set[ProductState] = set()
        frontier = [initial]

        while frontier:
            ps = frontier.pop()
            if ps in visited:
                continue
            visited.add(ps)

            # Try every input symbol
            for input_sym in Input:
                next_components: List[AgentState] = []
                out_components: List[Output] = []
                any_fired = False

                for i, machine in enumerate(machines):
                    key = (ps.components[i], input_sym)
                    if key in machine.transitions:
                        # Use first enabled transition (deterministic assumption)
                        for t in machine.transitions[key]:
                            if t.guard is None:
                                next_components.append(t.to_state)
                                out_components.append(t.output_symbol)
                                any_fired = True
                                break
                        else:
                            # All transitions guarded — keep current
                            next_components.append(ps.components[i])
                            out_components.append(Output.NO_OUTPUT)
                    else:
                        # No transition for this input in this machine
                        next_components.append(ps.components[i])
                        out_components.append(Output.NO_OUTPUT)

                if any_fired:
                    ns = ProductState(components=tuple(next_components))
                    pk = (ps, input_sym)
                    self._product_transitions[pk] = ns
                    self._product_outputs[pk] = tuple(out_components)
                    if ns not in visited:
                        frontier.append(ns)

        self._built = True
        n_states = len(visited)

        # Detect guarded transitions — product graph is an under-approximation
        # when guards are present and must NOT be used at runtime.
        self._has_guards: bool = any(
            t.guard is not None
            for m in machines
            for ts in m.transitions.values()
            for t in ts
        )
        if self._has_guards:
            logger.warning(
                "ProductMealyComposer.build(): %d machine(s) contain guarded transitions. "
                "Guards were DROPPED — the product graph is an under-approximation. "
                "Use GuardedProductComposer for runtime execution with guards, or "
                "restrict ProductMealyComposer to offline model checking / DOT export.",
                len(machines),
            )

        logger.info(
            "ProductMealyComposer: built product with %d states over %d machines%s",
            n_states, len(machines),
            " [GUARDS DROPPED]" if self._has_guards else "",
        )

    # -- Runtime interface --------------------------------------------------

    def step(
        self,
        input_symbol: Input,
        context: Optional[TransitionContext] = None,
    ) -> List[Tuple[str, AgentState, Output]]:
        if not self._built:
            raise RuntimeError(
                "Call ProductMealyComposer.build() before step()."
            )
        if self._has_guards:
            raise RuntimeError(
                "ProductMealyComposer cannot be used at runtime when source machines "
                "contain guarded transitions: guards were silently dropped during "
                "build() and the product graph is an under-approximation of actual "
                "behavior.\n"
                "\u2022 For runtime execution with guards → use GuardedProductComposer.\n"
                "\u2022 For offline model checking / DOT export → call to_dot() directly "
                "(step() is not needed for that use case)."
            )
        pk = (self._current_state, input_symbol)
        if pk not in self._product_transitions:
            return []  # No joint transition

        next_ps = self._product_transitions[pk]
        outputs = self._product_outputs[pk]
        self._current_state = next_ps

        results: List[Tuple[str, AgentState, Output]] = []
        for i, machine_id in enumerate(self._machine_order):
            if outputs[i] != Output.NO_OUTPUT:
                results.append((machine_id, next_ps.components[i], outputs[i]))

        return results

    def reset(self) -> None:
        self._current_state = self._initial_state

    @property
    def current_states(self) -> Dict[str, AgentState]:
        if self._current_state is None:
            return {}
        return {
            mid: self._current_state.components[i]
            for i, mid in enumerate(self._machine_order)
        }

    def to_dot(self) -> str:
        """Export product machine as Graphviz DOT for model checking."""
        if not self._built:
            raise RuntimeError("Call build() first.")

        lines = ["digraph ProductMealy {", "  rankdir=LR;"]
        lines.append(f'  _start [shape=point];')
        lines.append(f'  "{self._initial_state}" [shape=doublecircle];')
        lines.append(f'  _start -> "{self._initial_state}";')

        for (ps, input_sym), ns in self._product_transitions.items():
            outs = self._product_outputs.get((ps, input_sym), ())
            label = f"{input_sym.value} / [{', '.join(o.value for o in outs)}]"
            lines.append(f'  "{ps}" -> "{ns}" [label="{label}"];')

        lines.append("}")
        return "\n".join(lines)

    def __repr__(self) -> str:
        return (
            f"ProductMealyComposer(machines={self._machine_order}, "
            f"built={self._built})"
        )


# ---------------------------------------------------------------------------
# Guarded product composition  (NEW — runtime-correct + O(1) warm paths)
# ---------------------------------------------------------------------------

@dataclass
class _GuardedEdge:
    """One candidate transition in the lazy product graph.

    ``guard`` is the composed AND of all per-machine guards on this edge;
    ``None`` means unconditionally enabled.  ``outputs`` is one entry per
    machine (``Output.NO_OUTPUT`` where a machine does not participate).
    """

    guard:      Optional[Callable]    # None = unconditional
    next_state: ProductState
    outputs:    Tuple[Output, ...]


class GuardedProductComposer(MealyComposer):
    """Lazy product composition that preserves guards.

    This is the **recommended runtime composer when N > 1 and guards are
    present**.  It combines the correctness of :class:`ParallelMealyComposer`
    (guards evaluated live) with the performance of
    :class:`ProductMealyComposer` (O(1) lookup after warm-up).

    How it works
    ────────────
    Product states are built **on demand** the first time a
    ``(ProductState, Input)`` pair is encountered.  The expanded edge list is
    cached so subsequent steps are a dict lookup + guard evaluation.

    Guards are **not dropped** — each entry in the edge cache stores the
    composed guard (AND of all per-machine guards) alongside the resulting
    product state.  At step time only the first edge whose guard passes is
    taken, matching the semantics of :class:`ParallelMealyComposer`.

    Comparison with existing composers
    ────────────────────────────────────
    +---------------------------+------------------+-------------------+
    |                           | ParallelMealy    | GuardedProduct    |
    +---------------------------+------------------+-------------------+
    | Guards preserved          | YES              | YES               |
    | Online runtime safe       | YES              | YES               |
    | Step cost (cold)          | O(M) per step    | O(M) + cache miss |
    | Step cost (warm)          | O(M) per step    | O(E) ≈ O(1)       |
    | DOT export                | NO               | Visited states    |
    +---------------------------+------------------+-------------------+

    Where M = machines handling the input symbol (≤ N) and
          E = edge count at the current (state, input) — usually 1–2.

    Best for: mas-lab benchmark runs and repeated execution paths where
    the same (state, input) pairs are visited many times.  Also usable in
    production — add machines before the first ``step()`` call.
    """

    def __init__(self) -> None:
        self._source_machines: Dict[str, MealyMachine] = {}
        self._machine_order: List[str] = []
        self._initial_state: Optional[ProductState] = None
        self._current_state: Optional[ProductState] = None
        # Lazy edge cache: (ProductState, Input) → expanded edge list
        self._edge_cache: Dict[Tuple[ProductState, Input], List[_GuardedEdge]] = {}

    def add_machine(self, machine_id: str, machine: MealyMachine) -> None:
        if self._initial_state is not None:
            raise RuntimeError(
                "Cannot add machines after the first step() — "
                "the initial product state is already fixed."
            )
        if machine_id in self._source_machines:
            raise ValueError(f"Machine '{machine_id}' already registered.")
        self._source_machines[machine_id] = machine
        self._machine_order.append(machine_id)
        logger.debug("GuardedProductComposer: registered machine '%s'", machine_id)

    # -- Internal -----------------------------------------------------------

    def _init_state(self) -> None:
        if self._initial_state is not None:
            return
        machines = [self._source_machines[mid] for mid in self._machine_order]
        self._initial_state = ProductState(
            components=tuple(m.initial_state for m in machines)
        )
        self._current_state = self._initial_state

    def _expand(self, ps: ProductState, input_sym: Input) -> List[_GuardedEdge]:
        """Build the edge list for (ps, input_sym) from source machine tables.

        For each machine: collect candidate transitions from its current
        component state.  Form the cartesian product over all machines' lists;
        compose guards with AND; skip combos where no machine fires.

        This is called at most once per (ps, input_sym) pair — result cached.
        """
        machines = [self._source_machines[mid] for mid in self._machine_order]

        # Per-machine candidate list: each entry is a Transition or None
        # (None = machine stays in its current component, emits NO_OUTPUT)
        per_machine: List[List] = []
        for i, machine in enumerate(machines):
            key = (ps.components[i], input_sym)
            ts = machine.transitions.get(key, [])
            per_machine.append(ts if ts else [None])

        edges: List[_GuardedEdge] = []
        for combo in _cartesian(*per_machine):
            next_components: List[AgentState] = []
            out_components:  List[Output]    = []
            guards:          List[Callable]  = []
            any_real = False

            for i, t in enumerate(combo):
                if t is None:
                    next_components.append(ps.components[i])
                    out_components.append(Output.NO_OUTPUT)
                else:
                    next_components.append(t.to_state)
                    out_components.append(t.output_symbol)
                    if t.guard is not None:
                        guards.append(t.guard)
                    any_real = True

            if not any_real:
                continue  # all machines stayed — skip no-op combo

            # Compose guards: AND of all individual guards (lazy closure)
            if not guards:
                guard = None
            elif len(guards) == 1:
                guard = guards[0]
            else:
                def _and(gs: List[Callable]) -> Callable:
                    def _fn(ctx: object) -> bool:
                        return all(g(ctx) for g in gs)
                    return _fn
                guard = _and(guards)

            edges.append(_GuardedEdge(
                guard=guard,
                next_state=ProductState(components=tuple(next_components)),
                outputs=tuple(out_components),
            ))

        return edges

    # -- MealyComposer interface --------------------------------------------

    def step(
        self,
        input_symbol: Input,
        context: Optional[TransitionContext] = None,
    ) -> List[Tuple[str, AgentState, Output]]:
        self._init_state()

        cache_key = (self._current_state, input_symbol)
        if cache_key not in self._edge_cache:
            self._edge_cache[cache_key] = self._expand(
                self._current_state, input_symbol  # type: ignore[arg-type]
            )

        ctx_arg: TransitionContext
        if context is not None:
            ctx_arg = context
        else:
            # Create a minimal context — guards that require agent_id should
            # receive a real context; callers should pass one when guards exist.
            ctx_arg = TransitionContext(agent_id="unknown", current_input=input_symbol)

        for edge in self._edge_cache[cache_key]:
            if edge.guard is None or edge.guard(ctx_arg):
                self._current_state = edge.next_state
                return [
                    (mid, edge.next_state.components[i], edge.outputs[i])
                    for i, mid in enumerate(self._machine_order)
                    if edge.outputs[i] != Output.NO_OUTPUT
                ]

        return []  # No edge passed all guards

    def reset(self) -> None:
        self._current_state = self._initial_state
        # Note: edge cache is retained — same edges, just restart traversal

    @property
    def current_states(self) -> Dict[str, AgentState]:
        if self._current_state is None:
            return {}
        return {
            mid: self._current_state.components[i]
            for i, mid in enumerate(self._machine_order)
        }

    # -- Diagnostics --------------------------------------------------------

    def cache_stats(self) -> Dict[str, int]:
        """Return cache utilisation metrics for performance tuning."""
        return {
            "cached_pairs": len(self._edge_cache),
            "num_machines": len(self._machine_order),
            "num_distinct_states": len({ps for (ps, _) in self._edge_cache}),
        }

    def to_dot(self) -> str:
        """Export visited portion of the product graph as Graphviz DOT.

        Only states actually visited during execution are included — this is
        usually much smaller than the full reachable product graph.
        """
        if not self._edge_cache:
            return "digraph GuardedProductMealy { /* no states visited yet */ }"
        lines = ["digraph GuardedProductMealy {", "  rankdir=LR;"]
        if self._initial_state:
            lines.append('  _start [shape=point];')
            lines.append(f'  "{self._initial_state}" [shape=doublecircle];')
            lines.append(f'  _start -> "{self._initial_state}";')
        for (ps, input_sym), edges in self._edge_cache.items():
            for edge in edges:
                guard_info = " [guarded]" if edge.guard is not None else ""
                outs = ", ".join(o.value for o in edge.outputs if o != Output.NO_OUTPUT)
                label = f"{input_sym.value}{guard_info} / [{outs}]"
                lines.append(f'  "{ps}" -> "{edge.next_state}" [label="{label}"];')
        lines.append("}")
        return "\n".join(lines)

    def __repr__(self) -> str:
        return (
            f"GuardedProductComposer(machines={self._machine_order}, "
            f"cached_pairs={len(self._edge_cache)})"
        )


# ---------------------------------------------------------------------------
# Composition mode registry and factory
# ---------------------------------------------------------------------------

class ComposerMode(str, Enum):
    """Selects the Mealy machine composition strategy for an agent.

    Choose based on the execution context:

    ``PARALLEL`` (default — production runtime):
        Each machine steps independently on the same input.  Guards evaluated
        live.  Step cost O(M) where M = machines that handle this input (≤N).
        Correct for all scenarios.  Pass as default to ``AgentMainLoop``.

    ``PRODUCT`` (offline model checking only):
        Pre-builds the full product Q1×…×QN.  Guards are **dropped** (product
        is an under-approximation when guards are present).  O(1) step via
        dict lookup, but exponential build cost and NOT safe at runtime if
        guards exist.  Use only for ``to_dot()`` → TAPAAL/LoLA export or for
        guard-free machines where you need the fastest possible replay.

    ``GUARDED_PRODUCT`` (benchmarks / repeated paths):
        Lazy product with guards preserved.  On first visit: O(M) expand.
        On repeated visits: O(E) dict lookup + guard evaluation (E ≈ 1–2).
        Best for mas-lab benchmarks where the same (state, input) pairs are
        visited many times.  Supports ``to_dot()`` for the visited subgraph.
    """

    PARALLEL       = "parallel"
    PRODUCT        = "product"
    GUARDED_PRODUCT = "guarded_product"


class ComposerFactory:
    """Creates :class:`MealyComposer` instances by mode.

    The factory is extensible: third-party code can register custom
    composers via :meth:`register` without modifying this module.

    Usage::

        # Default (runtime)
        composer = ComposerFactory.create()

        # Offline model checking
        composer = ComposerFactory.create(ComposerMode.PRODUCT)

        # Benchmark mode — fast warm paths
        composer = ComposerFactory.create("guarded_product")

        # Custom extension
        ComposerFactory.register("my_mode", MyComposer)
        composer = ComposerFactory.create("my_mode")
    """

    _REGISTRY: ClassVar[Dict[str, Type[MealyComposer]]] = {}

    @classmethod
    def _ensure_defaults(cls) -> None:
        if not cls._REGISTRY:
            cls._REGISTRY = {
                ComposerMode.PARALLEL:        ParallelMealyComposer,
                ComposerMode.PRODUCT:         ProductMealyComposer,
                ComposerMode.GUARDED_PRODUCT: GuardedProductComposer,
            }

    @classmethod
    def create(
        cls,
        mode: Union[str, ComposerMode] = ComposerMode.PARALLEL,
    ) -> MealyComposer:
        """Instantiate and return a fresh composer for the given mode."""
        cls._ensure_defaults()
        mode_str = mode.value if isinstance(mode, ComposerMode) else mode
        cls_obj = cls._REGISTRY.get(mode_str)
        if cls_obj is None:
            raise ValueError(
                f"Unknown composer mode {mode!r}. "
                f"Available: {sorted(cls._REGISTRY)}"
            )
        return cls_obj()

    @classmethod
    def register(cls, mode: str, composer_cls: Type[MealyComposer]) -> None:
        """Register a custom composer under a mode name.

        The mode string can then be used in manifests / overlays
        (``composer_mode: my_mode``) or passed directly to :meth:`create`.
        """
        cls._ensure_defaults()
        cls._REGISTRY[mode] = composer_cls
        logger.debug("ComposerFactory: registered mode '%s' → %s", mode, composer_cls.__name__)

    @classmethod
    def available(cls) -> List[str]:
        """Return the list of registered mode names."""
        cls._ensure_defaults()
        return sorted(cls._REGISTRY)
