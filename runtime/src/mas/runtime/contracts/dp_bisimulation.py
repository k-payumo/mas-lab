"""DPBisimulation — formal behavioural equivalence for DesignPattern phase machines.

Formal foundation
-----------------
Two labelled transition systems (LTS) ``M1`` and ``M2`` are **bisimilar** iff
there exists a bisimulation relation ``R ⊆ S1 × S2`` such that for every
``(p, q) ∈ R`` and every action label ``a``:

1. If ``p --a--> p'`` then ``∃ q': q --a--> q'`` and ``(p', q') ∈ R``
2. If ``q --a--> q'`` then ``∃ p': p --a--> p'`` and ``(p', q') ∈ R``
3. ``p`` is terminal iff ``q`` is terminal

Because ``DPPhaseMachine`` is **deterministic** (at most one ``p' = δ(p, a)``
for each ``(p, a)`` pair), bisimilarity coincides with **language equivalence**
(Hopcroft-Karp, 1971; confirmed for deterministic LTS).

Algorithm implemented
---------------------
**Hopcroft-Karp (HK)** bisimulation / equality checker for deterministic LTS:

    HK(p₀, q₀, δ):
      UF ← fresh union-find structure over S1 ∪ S2
      stack ← [(p₀, q₀)]
      while stack ≠ ∅:
        (p, q) ← stack.pop()
        p̄, q̄ ← UF.find(p), UF.find(q)         // canonical representatives
        if p̄ = q̄: continue                       // already proved equivalent
        if terminal(p̄) ≠ terminal(q̄): FAIL       // one accepts, other rejects
        for a ∈ Σ:                               // Σ = union of both alphabets
          p' = δ(p̄, a),  q' = δ(q̄, a)
          if p' = None ∧ q' = None: continue     // both silent on a — OK
          if p' = None ∨ q' = None: FAIL         // one moves, other silent — FAIL
          stack.push((p', q'))
        UF.merge(p̄, q̄)
      return PASS

Cost: O(n · α(n)) where n = |S1| + |S2| and α is the inverse-Ackermann factor.

Contributions
-------------
1. ``is_bisimilar(m1, m2)``         — True / False bisimilarity test
2. ``find_distinguishing_trace(m1, m2)`` — shortest word ``w`` s.t. exactly one
   machine accepts ``w`` (BFS on product DFA); returns ``None`` if bisimilar
3. ``minimize(m)``                  — quotient ``DPPhaseMachine`` under bisimilarity
   (minimal canonical form); reduces redundant intermediate phases
4. ``bisimulation_classes(m1, m2)`` — full partition of S1 ∪ S2 into equivalence
   classes; useful for DP refactoring proofs

Usage::

    from mas.runtime.contracts.dp_bisimulation import is_bisimilar, find_distinguishing_trace, minimize

    # Prove v2 is a safe drop-in for v1
    ok = is_bisimilar(react_phase_machine("dp:react@v1"), react_phase_machine("dp:react@v2"))
    assert ok, "ReactDP v2 breaks v1's phase contract"

    # Debug why two DPs diverge
    trace = find_distinguishing_trace(m1, m2)
    # trace = [("llm_call",), ("llm_response",), ...] — sequence of actions

    # Compute minimal canonical machine (no redundant phases)
    minimal = minimize(accumulator_phase_machine())

Relation to ``ProductMealyComposer``
-------------------------------------
``ProductMealyComposer`` in ``mas.runtime.core`` computes the **synchronous
product** of N Mealy machines for a *single* agent — useful for reachability
over combined states.  ``DPBisimulation`` works on the *quotient* side: given
two deterministic phase machines, it checks whether they are behaviourally
interchangeable.  The two perspectives are dual: product = forward (compose),
bisimulation = backward (simplify / verify equivalence).
"""
from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass, field
from typing import  Dict, FrozenSet, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)

# Lazy import guard — avoid circular at module level
_TDPPhaseMachine = None  # filled by _load_dppm()


def _load_dppm():
    global _TDPPhaseMachine
    if _TDPPhaseMachine is None:
        from mas.runtime.contracts.dp_phase_machine import DPPhaseMachine  # noqa: PLC0415
        _TDPPhaseMachine = DPPhaseMachine
    return _TDPPhaseMachine


# ---------------------------------------------------------------------------
# Internal Union-Find (path-compressed, union-by-rank)
# ---------------------------------------------------------------------------

class _UF:
    """Lightweight union-find over arbitrary hashable keys."""

    def __init__(self):
        self._parent: Dict = {}
        self._rank:   Dict[any, int] = {}

    def _ensure(self, x):
        if x not in self._parent:
            self._parent[x] = x
            self._rank[x] = 0

    def find(self, x):
        self._ensure(x)
        root = x
        while self._parent[root] is not root:
            root = self._parent[root]
        # Path compression
        while self._parent[x] is not x:
            nxt = self._parent[x]
            self._parent[x] = root
            x = nxt
        return root

    def union(self, x, y):
        rx, ry = self.find(x), self.find(y)
        if rx is ry:
            return
        # Union by rank
        if self._rank[rx] < self._rank[ry]:
            rx, ry = ry, rx
        self._parent[ry] = rx
        if self._rank[rx] == self._rank[ry]:
            self._rank[rx] += 1

    def same(self, x, y) -> bool:
        return self.find(x) == self.find(y)

    def equivalent_classes(self, elements) -> List[FrozenSet]:
        """Group ``elements`` into equivalence classes under current UF."""
        groups: Dict = {}
        for e in elements:
            rep = self.find(e)
            groups.setdefault(rep, []).append(e)
        return [frozenset(v) for v in groups.values()]


# ---------------------------------------------------------------------------
# Result dataclasses
# ---------------------------------------------------------------------------

@dataclass
class BisimulationResult:
    """Result of a bisimulation check between two ``DPPhaseMachine`` instances.

    Attributes:
        bisimilar:          True iff the two machines are behaviourally equivalent.
        distinguishing_trace: Non-empty list of action labels that disambiguates
                            the machines (only set when ``bisimilar=False``).
                            The trace starts from both initial states; one machine
                            accepts it (reaches terminal), the other does not.
        classes:            Partition of S1 ∪ S2 into bisimulation equivalence
                            classes (both machines).  Each frozenset contains
                            prefixed state names: "L.<phase>" for m1 and
                            "R.<phase>" for m2.
        witness_pair:       The first ``(p, q)`` pair that falsified bisimulation
                            (only set when ``bisimilar=False``).
    """
    bisimilar: bool
    distinguishing_trace: List[str] = field(default_factory=list)
    classes: List[FrozenSet[str]] = field(default_factory=list)
    witness_pair: Optional[Tuple[str, str]] = None

    def __repr__(self) -> str:
        if self.bisimilar:
            return f"BisimulationResult(bisimilar=True, classes={len(self.classes)})"
        return (
            f"BisimulationResult(bisimilar=False, "
            f"witness={self.witness_pair}, "
            f"trace={self.distinguishing_trace})"
        )


# ---------------------------------------------------------------------------
# Core algorithm helpers
# ---------------------------------------------------------------------------

def _transitions_of(m) -> Dict[Tuple[str, str], str]:
    """Return the ``{(from_phase, action): to_phase}`` table of a DPPhaseMachine."""
    return dict(m._edges)  # already the right format


def _is_terminal(m, state: str) -> bool:
    return state == m.terminal_phase


def _joint_alphabet(m1, m2) -> Set[str]:
    """Union of action labels from both machines."""
    acts: Set[str] = set()
    for (_fp, act) in m1._edges:
        acts.add(act)
    for (_fp, act) in m2._edges:
        acts.add(act)
    return acts


# ---------------------------------------------------------------------------
# Hopcroft-Karp bisimulation check
# ---------------------------------------------------------------------------

def check_bisimulation(m1, m2) -> BisimulationResult:
    """Run the Hopcroft-Karp bisimulation algorithm on two ``DPPhaseMachine`` instances.

    States from ``m1`` are prefixed ``"L."`` and from ``m2`` with ``"R."`` to
    form a disjoint union.

    Returns a :class:`BisimulationResult` with full detail.
    """
    _load_dppm()

    def L(s: str) -> str: return f"L.{s}"   # m1 state label
    def R(s: str) -> str: return f"R.{s}"   # m2 state label

    delta1 = _transitions_of(m1)
    delta2 = _transitions_of(m2)
    alphabet = _joint_alphabet(m1, m2)

    uf = _UF()
    stack: List[Tuple[str, str]] = [(L(m1.initial_phase), R(m2.initial_phase))]

    # Ensure all states are seeded in UF
    for s in m1._phases:
        uf._ensure(L(s))
    for s in m2._phases:
        uf._ensure(R(s))

    while stack:
        lp, rq = stack.pop()
        p_rep = uf.find(lp)
        q_rep = uf.find(rq)
        if p_rep == q_rep:
            continue  # already proved equivalent

        # Get raw state names
        p = p_rep.split(".", 1)[1]    # strip "L." or "R."
        q = q_rep.split(".", 1)[1]    # strip "R." or "L."
        p_side = p_rep[0]             # "L" or "R"
        q_side = q_rep[0]

        # Resolve to correct machine
        m_p = m1 if p_side == "L" else m2
        m_q = m1 if q_side == "L" else m2

        p_terminal = _is_terminal(m_p, p)
        q_terminal = _is_terminal(m_q, q)

        if p_terminal != q_terminal:
            # Terminal mismatch → not bisimilar
            trace = _find_distinguishing_trace(m1, m2, alphabet)
            classes = _build_classes(m1, m2, uf, L, R)
            return BisimulationResult(
                bisimilar=False,
                distinguishing_trace=trace,
                classes=classes,
                witness_pair=(p_rep, q_rep),
            )

        for a in alphabet:
            p_next = delta1.get((p, a)) if p_side == "L" else delta2.get((p, a))
            q_next = delta2.get((q, a)) if q_side == "R" else delta1.get((q, a))

            if p_next is None and q_next is None:
                continue  # both silent on a — OK

            if p_next is None or q_next is None:
                # One machine moves, the other doesn't → distinguishable
                raw_p_next = (L if p_side == "L" else R)(p_next) if p_next else None
                raw_q_next = (R if q_side == "R" else L)(q_next) if q_next else None
                witness = (raw_p_next or p_rep, raw_q_next or q_rep)
                trace = _find_distinguishing_trace(m1, m2, alphabet)
                classes = _build_classes(m1, m2, uf, L, R)
                return BisimulationResult(
                    bisimilar=False,
                    distinguishing_trace=trace,
                    classes=classes,
                    witness_pair=witness,
                )

            # Both move — push successor pair
            p_label = L(p_next) if p_side == "L" else R(p_next)
            q_label = R(q_next) if q_side == "R" else L(q_next)
            stack.append((p_label, q_label))

        uf.union(p_rep, q_rep)

    # Build final equivalence classes
    classes = _build_classes(m1, m2, uf, L, R)
    return BisimulationResult(bisimilar=True, classes=classes)


def _build_classes(m1, m2, uf, L, R) -> List[FrozenSet[str]]:
    all_states = [L(s) for s in m1._phases] + [R(s) for s in m2._phases]
    return uf.equivalent_classes(all_states)


# ---------------------------------------------------------------------------
# BFS distinguishing trace
# ---------------------------------------------------------------------------

def _find_distinguishing_trace(m1, m2, alphabet) -> List[str]:
    """BFS on the product DFA M1 × M2 to find the shortest distinguishing word.

    A word ``w`` distinguishes ``m1`` from ``m2`` iff the run of ``w`` from
    ``m1.initial_phase`` reaches a terminal state in exactly one of the two
    machines (one accepts, one rejects).

    Returns ``[]`` when no distinguishing word exists (machines are bisimilar).
    """
    from collections import deque as _dq

    delta1 = _transitions_of(m1)
    delta2 = _transitions_of(m2)

    s1_0 = m1.initial_phase
    s2_0 = m2.initial_phase

    # BFS state: (s1, s2, trace_so_far)
    visited: Set[Tuple[str, str]] = set()
    queue = _dq()
    queue.append((s1_0, s2_0, []))

    while queue:
        s1, s2, path = queue.popleft()

        key = (s1, s2)
        if key in visited:
            continue
        visited.add(key)

        t1 = s1 == m1.terminal_phase
        t2 = s2 == m2.terminal_phase
        if t1 != t2:
            return path  # this word distinguishes

        for a in sorted(alphabet):  # sorted for determinism
            n1 = delta1.get((s1, a))
            n2 = delta2.get((s2, a))
            if n1 is None and n2 is None:
                continue
            # Use sink state "__sink__" for missing transitions
            sink = "__sink__"
            e1 = n1 if n1 is not None else sink
            e2 = n2 if n2 is not None else sink
            if (e1, e2) not in visited:
                queue.append((e1, e2, path + [a]))

    return []  # bisimilar — no distinguishing word


# ---------------------------------------------------------------------------
# Minimization (quotient machine under bisimulation)
# ---------------------------------------------------------------------------

def minimize(m) -> "DPPhaseMachine":
    """Return the minimal bisimulation quotient of a single ``DPPhaseMachine``.

    The quotient machine has exactly one state per bisimulation equivalence
    class.  Redundant intermediate phases (states reachable only by different
    routes but with identical future behaviour) are merged.

    The result is the **canonical minimal form** of ``m``.  Two DPs
    ``m1``, ``m2`` are bisimilar iff ``minimize(m1)`` and ``minimize(m2)``
    are isomorphic (same state/transition tables up to labelling).

    The canonical representative of each class is its lexicographically
    smallest member.

    Algorithm
    ---------
    Compute bisimulation classes within ``m`` alone (self-bisimulation a.k.a.
    minimisation via Hopcroft partition refinement):

    1. Initial partition: ``{terminal_phase}`` and ``{all_other_phases}``
    2. Refine: for each action label ``a``, split a block ``B`` if some states
       in ``B`` transition on ``a`` to one class and others to a different class
       (or one transitions and the other does not).
    3. Repeat until stable.
    4. Build quotient machine over the resulting partition.
    """
    DPPhaseMachine = _load_dppm()

    alphabet = {act for (_fp, act) in m._edges}
    states = list(m._phases)
    delta = _transitions_of(m)

    # --- Step 1: initial partition ---
    terminal = {m.terminal_phase}
    non_terminal = m._phases - terminal

    # Use lists-of-frozensets as partition
    partition: List[FrozenSet[str]] = []
    if non_terminal:
        partition.append(frozenset(non_terminal))
    if terminal:
        partition.append(frozenset(terminal))

    # --- Step 2: Hopcroft partition refinement ---
    changed = True
    while changed:
        changed = False
        new_partition: List[FrozenSet[str]] = []
        # Build block lookup: state → index
        block_of: Dict[str, int] = {}
        for idx, blk in enumerate(partition):
            for s in blk:
                block_of[s] = idx

        for blk in partition:
            # Try to split blk by action a
            splits = _split_block(blk, alphabet, delta, block_of)
            if len(splits) > 1:
                changed = True
            new_partition.extend(splits)

        partition = new_partition

    # --- Step 3: Build canonical representatives ---
    # canonical name = lexicographically smallest state in the class
    block_of_final: Dict[str, int] = {}
    for idx, blk in enumerate(partition):
        for s in blk:
            block_of_final[s] = idx

    canon_name: Dict[int, str] = {}
    for blk_idx, blk in enumerate(partition):
        canon_name[blk_idx] = min(blk)  # lex smallest

    # --- Step 4: Build quotient machine ---
    init_class = block_of_final[m.initial_phase]
    term_class = block_of_final[m.terminal_phase]
    quotient_id = f"{m.dp_id}#min"

    qm = DPPhaseMachine(
        dp_id=quotient_id,
        initial_phase=canon_name[init_class],
        terminal_phase=canon_name[term_class],
    )
    seen: Set[Tuple[str, str, str]] = set()
    for s in states:
        for a, t in [(act, delta.get((s, act))) for act in alphabet]:
            if t is None:
                continue
            cs = canon_name[block_of_final[s]]
            ct = canon_name[block_of_final[t]]
            key = (cs, a, ct)
            if key not in seen:
                seen.add(key)
                qm.add_transition(cs, a, ct)

    return qm


def _split_block(
    blk: FrozenSet[str],
    alphabet: Set[str],
    delta: Dict[Tuple[str, str], str],
    block_of: Dict[str, int],
) -> List[FrozenSet[str]]:
    """Split ``blk`` into sub-blocks by action labels.

    Two states ``s1, s2 ∈ blk`` are kept together iff for every action ``a``:
    - both are undefined on ``a``, OR
    - both are defined AND ``δ(s1, a)`` and ``δ(s2, a)`` are in the same block.
    """
    # Signature: state → tuple[(a, block_of[δ(s,a)] or None) for a in sorted alphabet]
    def sig(s: str) -> tuple:
        return tuple(
            (a, block_of.get(delta[(s, a)], -1) if (s, a) in delta else None)
            for a in sorted(alphabet)
        )

    groups: Dict[tuple, List[str]] = {}
    for s in blk:
        g = sig(s)
        groups.setdefault(g, []).append(s)

    return [frozenset(g) for g in groups.values()]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def is_bisimilar(m1, m2) -> bool:
    """Return True iff ``m1`` and ``m2`` are behaviourally equivalent.

    Two ``DPPhaseMachine`` instances are bisimilar iff no input sequence
    can distinguish them: for every word ``w``, ``w`` is accepted by ``m1``
    iff it is accepted by ``m2`` (with acceptance = reaching the terminal phase).

    Practical interpretation: if ``ReactDP_v2.get_phase_machine()`` is
    bisimilar to ``ReactDP_v1.get_phase_machine()``, then v2 is a safe
    drop-in replacement for v1 — no existing test over phase sequences will
    distinguish them.
    """
    return check_bisimulation(m1, m2).bisimilar


def find_distinguishing_trace(m1, m2) -> Optional[List[str]]:
    """Return the shortest sequence of action labels that distinguishes ``m1`` from ``m2``.

    Returns ``None`` if ``m1`` and ``m2`` are bisimilar (no distinguishing trace exists).

    The trace ``[a1, a2, …, ak]`` is the shortest word ``w`` such that starting
    from the initial phases, one machine reaches the terminal phase after processing
    ``w`` and the other does not.

    This is directly useful for debugging DP version mismatches:
    if refactoring ``ReactDP`` accidentally changes its phase contract, the
    distinguishing trace points to the exact action sequence that breaks it.
    """
    result = check_bisimulation(m1, m2)
    if result.bisimilar:
        return None
    return result.distinguishing_trace or None


def bisimulation_classes(m1, m2) -> List[FrozenSet[str]]:
    """Return the full partition of S1 ∪ S2 into bisimulation equivalence classes.

    States from ``m1`` are prefixed ``"L."`` and from ``m2`` with ``"R."``.

    A class containing both ``"L.observe"`` and ``"R.observe"`` means both
    machines treat the ``observe`` phase identically.  A class with only
    ``"L.ready"`` (no ``"R."`` counterpart) means that phase has no equivalent
    in ``m2``.

    Useful for:
    - DP refactoring proofs: show every L-state has an R-counterpart in its class
    - Phase renaming: identify states that are structurally identical but named differently
    """
    return check_bisimulation(m1, m2).classes
