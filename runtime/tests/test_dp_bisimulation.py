"""Tests for DPBisimulation — Hopcroft-Karp bisimilarity and minimization.

Coverage:
  1. Basic algebraic properties — reflexivity, symmetry, transitivity
  2. Structural equivalence — same topology, different dp_id
  3. Non-equivalence — different topologies
  4. Distinguishing trace — correct word, minimal, None when bisimilar
  5. Minimization — reduces redundant states, liveness preserved, idempotent
  6. BisimulationResult — attributes, repr
  7. bisimulation_classes — partition structure, balanced for bisimilar pairs
  8. Canonical machines — accumulator ≅ accumulator, react ≁ accumulator
  9. Edge cases — single-state machine, terminal = initial, empty alphabet
"""
from __future__ import annotations

import pytest

from mas.runtime.contracts.dp_bisimulation import (
    BisimulationResult,
    bisimulation_classes,
    check_bisimulation,
    find_distinguishing_trace,
    is_bisimilar,
    minimize,
)
from mas.runtime.contracts.dp_phase_machine import (
    DPPhaseMachine,
    accumulator_phase_machine,
    event_loop_phase_machine,
    react_phase_machine,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _linear(n: int, dp_id: str = "dp:lin@v1") -> DPPhaseMachine:
    """Linear chain: s0 --step--> s1 --step--> … --step--> sN (terminal)."""
    m = DPPhaseMachine(dp_id, f"s0", f"s{n}")
    for i in range(n):
        m.add_transition(f"s{i}", "step", f"s{i+1}")
    return m


def _two_branch(dp_id: str = "dp:2b@v1") -> DPPhaseMachine:
    """a --go--> b  and  a --skip--> c, with b and c both --done--> z (terminal).
    b and c are bisimilar → canonical quotient has 3 states."""
    m = DPPhaseMachine(dp_id, "a", "z")
    m.add_transition("a", "go",   "b")
    m.add_transition("a", "skip", "c")
    m.add_transition("b", "done", "z")
    m.add_transition("c", "done", "z")
    return m


def _simple(dp_id: str = "dp:s@v1") -> DPPhaseMachine:
    """a --go--> b --done--> c (terminal)."""
    m = DPPhaseMachine(dp_id, "a", "c")
    m.add_transition("a", "go",   "b")
    m.add_transition("b", "done", "c")
    return m


# ---------------------------------------------------------------------------
# 1. Algebraic properties
# ---------------------------------------------------------------------------

class TestBisimulationAlgebraic:
    def test_reflexivity(self):
        """A machine is bisimilar to itself."""
        m = accumulator_phase_machine()
        assert is_bisimilar(m, m) is True

    def test_reflexivity_react(self):
        m = react_phase_machine()
        assert is_bisimilar(m, m) is True

    def test_symmetry_bisimilar(self):
        """If m1 ≅ m2 then m2 ≅ m1."""
        m1 = accumulator_phase_machine("dp:a@v1")
        m2 = accumulator_phase_machine("dp:a@v2")
        assert is_bisimilar(m1, m2) == is_bisimilar(m2, m1)

    def test_symmetry_non_bisimilar(self):
        """If m1 ≁ m2 then m2 ≁ m1."""
        m1 = accumulator_phase_machine()
        m2 = react_phase_machine()
        assert is_bisimilar(m1, m2) == is_bisimilar(m2, m1)
        assert is_bisimilar(m1, m2) is False

    def test_transitivity(self):
        """If m1 ≅ m2 and m2 ≅ m3 then m1 ≅ m3."""
        m1 = _simple("dp:s@v1")
        m2 = _simple("dp:s@v2")
        m3 = _simple("dp:s@v3")
        assert is_bisimilar(m1, m2)
        assert is_bisimilar(m2, m3)
        assert is_bisimilar(m1, m3)

    def test_non_reflexivity_of_non_bisimilar(self):
        """Different topologies are never bisimilar to each other."""
        assert is_bisimilar(accumulator_phase_machine(), react_phase_machine()) is False


# ---------------------------------------------------------------------------
# 2. Structural equivalence — same topology, different dp_id
# ---------------------------------------------------------------------------

class TestStructuralEquivalence:
    def test_same_topology_different_id(self):
        m1 = accumulator_phase_machine("dp:acc@v1")
        m2 = accumulator_phase_machine("dp:acc@v2")
        assert is_bisimilar(m1, m2) is True

    def test_react_same_topology(self):
        r1 = react_phase_machine("dp:react@v1")
        r2 = react_phase_machine("dp:react@v2")
        assert is_bisimilar(r1, r2) is True

    def test_event_loop_same_topology(self):
        e1 = event_loop_phase_machine("dp:el@v1")
        e2 = event_loop_phase_machine("dp:el@v2")
        assert is_bisimilar(e1, e2) is True

    def test_linear_chain_same_length(self):
        assert is_bisimilar(_linear(3, "dp:l@v1"), _linear(3, "dp:l@v2")) is True

    def test_linear_chain_different_length(self):
        """Chains of different length have different languages → not bisimilar."""
        assert is_bisimilar(_linear(2), _linear(3)) is False


# ---------------------------------------------------------------------------
# 3. Non-equivalence — different topologies
# ---------------------------------------------------------------------------

class TestNonEquivalence:
    def test_accumulator_vs_react(self):
        assert is_bisimilar(accumulator_phase_machine(), react_phase_machine()) is False

    def test_react_vs_event_loop(self):
        # event_loop has wait_event phase; react starts from decide
        assert is_bisimilar(react_phase_machine(), event_loop_phase_machine()) is False

    def test_simple_vs_two_branch(self):
        # simple: a --go--> b --done--> c
        # two_branch: a --go--> b|c --done--> z, but also a --skip--> …
        assert is_bisimilar(_simple(), _two_branch()) is False

    def test_extra_self_loop_breaks_bisimulation(self):
        m1 = _simple("dp:a@v1")
        m2 = DPPhaseMachine("dp:b@v1", "a", "c")
        m2.add_transition("a", "go",   "b")
        m2.add_transition("b", "done", "c")
        m2.add_transition("b", "loop", "b")  # extra self-loop on b — changes behaviour
        assert is_bisimilar(m1, m2) is False


# ---------------------------------------------------------------------------
# 4. Distinguishing trace
# ---------------------------------------------------------------------------

class TestDistinguishingTrace:
    def test_none_when_bisimilar(self):
        m1 = accumulator_phase_machine("dp:a@v1")
        m2 = accumulator_phase_machine("dp:a@v2")
        assert find_distinguishing_trace(m1, m2) is None

    def test_non_empty_when_not_bisimilar(self):
        trace = find_distinguishing_trace(accumulator_phase_machine(), react_phase_machine())
        assert trace is not None
        assert len(trace) > 0

    def test_trace_elements_are_strings(self):
        trace = find_distinguishing_trace(_linear(2), _linear(3))
        assert trace is not None
        assert all(isinstance(a, str) for a in trace)

    def test_self_trace_none(self):
        m = react_phase_machine()
        assert find_distinguishing_trace(m, m) is None

    def test_accumulator_react_distinguishing_action(self):
        """The trace ['finalize'] discriminates acc (no direct finalize from initial)
        vs react (decide --finalize--> finalize)."""
        trace = find_distinguishing_trace(accumulator_phase_machine(), react_phase_machine())
        assert trace is not None
        # finalize from initial is valid for react (decide --finalize--> finalize)
        # but not for accumulator (collect has no finalize transition)
        assert "finalize" in trace

    def test_trace_in_result(self):
        result = check_bisimulation(_linear(2), _linear(3))
        assert not result.bisimilar
        assert len(result.distinguishing_trace) > 0


# ---------------------------------------------------------------------------
# 5. Minimization
# ---------------------------------------------------------------------------

class TestMinimization:
    def test_minimize_returns_dpphase_machine(self):
        m = minimize(accumulator_phase_machine())
        assert isinstance(m, DPPhaseMachine)

    def test_minimize_dp_id_suffix(self):
        m_min = minimize(accumulator_phase_machine())
        assert "#min" in m_min.dp_id

    def test_minimize_liveness_preserved(self):
        m_min = minimize(accumulator_phase_machine())
        assert m_min.check_liveness() is True

    def test_minimize_react_liveness(self):
        assert minimize(react_phase_machine()).check_liveness() is True

    def test_minimize_does_not_add_states(self):
        m = accumulator_phase_machine()
        m_min = minimize(m)
        assert len(m_min._phases) <= len(m._phases)

    def test_minimize_merges_equivalent_states(self):
        """b and c in _two_branch have identical futures → quotient has 3 states."""
        m = _two_branch()
        m_min = minimize(m)
        # Original: a, b, c, z → 4 states.  Quotient: a, {b≡c}, z → 3 states.
        assert len(m_min._phases) == 3

    def test_minimize_linear_no_merge(self):
        """Linear chain has no bisimilar states (each has unique future length)."""
        m = _linear(4)
        m_min = minimize(m)
        # No states can be merged; quotient size = original
        assert len(m_min._phases) == len(m._phases)

    def test_minimize_bisimilar_to_original(self):
        """The quotient must be bisimilar to the original."""
        m = accumulator_phase_machine()
        m_min = minimize(m)
        assert is_bisimilar(m, m_min) is True

    def test_minimize_idempotent(self):
        """Minimizing twice gives a machine bisimilar to minimizing once."""
        m = accumulator_phase_machine()
        m1 = minimize(m)
        m2 = minimize(m1)
        assert is_bisimilar(m1, m2) is True

    def test_minimize_two_branch_bisimilar_to_original(self):
        m = _two_branch()
        m_min = minimize(m)
        assert is_bisimilar(m, m_min) is True

    def test_minimize_already_minimal_unchanged(self):
        """_simple has no redundant states; quotient size equals original."""
        m = _simple()
        m_min = minimize(m)
        # a, b, c all have distinct futures → no merging
        assert len(m_min._phases) == len(m._phases)


# ---------------------------------------------------------------------------
# 6. BisimulationResult
# ---------------------------------------------------------------------------

class TestBisimulationResult:
    def test_bisimilar_result_flag(self):
        result = check_bisimulation(
            accumulator_phase_machine("dp:a@v1"),
            accumulator_phase_machine("dp:a@v2"),
        )
        assert result.bisimilar is True

    def test_non_bisimilar_result_flag(self):
        result = check_bisimulation(
            accumulator_phase_machine(), react_phase_machine()
        )
        assert result.bisimilar is False

    def test_bisimilar_result_has_classes(self):
        result = check_bisimulation(
            accumulator_phase_machine("dp:a@v1"),
            accumulator_phase_machine("dp:a@v2"),
        )
        assert len(result.classes) > 0

    def test_non_bisimilar_has_witness(self):
        result = check_bisimulation(accumulator_phase_machine(), react_phase_machine())
        assert result.witness_pair is not None

    def test_repr_bisimilar(self):
        result = check_bisimulation(_simple("m1"), _simple("m2"))
        assert "bisimilar=True" in repr(result)

    def test_repr_non_bisimilar(self):
        result = check_bisimulation(_simple(), _two_branch())
        assert "bisimilar=False" in repr(result)


# ---------------------------------------------------------------------------
# 7. bisimulation_classes — partition structure
# ---------------------------------------------------------------------------

class TestBisimulationClasses:
    def test_returns_list_of_frozensets(self):
        classes = bisimulation_classes(
            accumulator_phase_machine("dp:a@v1"),
            accumulator_phase_machine("dp:a@v2"),
        )
        assert isinstance(classes, list)
        assert all(isinstance(c, frozenset) for c in classes)

    def test_all_states_covered(self):
        m1 = accumulator_phase_machine("dp:a@v1")
        m2 = accumulator_phase_machine("dp:a@v2")
        classes = bisimulation_classes(m1, m2)
        all_states = {f"L.{s}" for s in m1._phases} | {f"R.{s}" for s in m2._phases}
        covered = set()
        for cls in classes:
            covered |= cls
        assert covered == all_states

    def test_partition_is_disjoint(self):
        m1 = accumulator_phase_machine("dp:a@v1")
        m2 = accumulator_phase_machine("dp:a@v2")
        classes = bisimulation_classes(m1, m2)
        all_seen = []
        for cls in classes:
            all_seen.extend(cls)
        assert len(all_seen) == len(set(all_seen)), "Classes must be disjoint"

    def test_bisimilar_pair_each_class_balanced(self):
        """When m1 ≅ m2, every class has exactly one L and one R state."""
        m1 = accumulator_phase_machine("dp:a@v1")
        m2 = accumulator_phase_machine("dp:a@v2")
        classes = bisimulation_classes(m1, m2)
        for cls in classes:
            l_count = sum(1 for s in cls if s.startswith("L."))
            r_count = sum(1 for s in cls if s.startswith("R."))
            assert l_count == r_count == 1, f"Unbalanced class: {cls}"

    def test_state_prefixes_correct(self):
        m1 = _simple("dp:a@v1")
        m2 = _simple("dp:b@v1")
        classes = bisimulation_classes(m1, m2)
        all_states = set()
        for cls in classes:
            all_states |= cls
        assert all(s.startswith("L.") or s.startswith("R.") for s in all_states)


# ---------------------------------------------------------------------------
# 8. Canonical machines
# ---------------------------------------------------------------------------

class TestCanonicalMachines:
    def test_accumulator_bisimilar_to_self(self):
        assert is_bisimilar(
            accumulator_phase_machine("v1"), accumulator_phase_machine("v2")
        ) is True

    def test_react_bisimilar_to_self(self):
        assert is_bisimilar(
            react_phase_machine("v1"), react_phase_machine("v2")
        ) is True

    def test_event_loop_bisimilar_to_self(self):
        assert is_bisimilar(
            event_loop_phase_machine("v1"), event_loop_phase_machine("v2")
        ) is True

    def test_all_three_pairwise_non_bisimilar(self):
        a = accumulator_phase_machine()
        r = react_phase_machine()
        e = event_loop_phase_machine()
        assert is_bisimilar(a, r) is False
        assert is_bisimilar(a, e) is False
        assert is_bisimilar(r, e) is False

    def test_minimize_accumulator_bisimilar_to_original(self):
        m = accumulator_phase_machine()
        assert is_bisimilar(m, minimize(m)) is True


# ---------------------------------------------------------------------------
# 9. Edge cases
# ---------------------------------------------------------------------------

class TestEdgeCases:
    def test_single_state_machine(self):
        """Machine with initial == terminal; only one state."""
        m1 = DPPhaseMachine("dp:one@v1", "only", "only")
        m2 = DPPhaseMachine("dp:one@v2", "only", "only")
        assert is_bisimilar(m1, m2) is True

    def test_single_vs_multi_state(self):
        m1 = DPPhaseMachine("dp:one@v1", "only", "only")
        m2 = _simple()
        # m1 accepts the empty word (already terminal), m2 does not → not bisimilar
        assert is_bisimilar(m1, m2) is False

    def test_no_transitions_minimal_machine(self):
        """Machine with no transitions at all — terminal from initial."""
        m1 = DPPhaseMachine("dp:stub@v1", "t", "t")
        m2 = DPPhaseMachine("dp:stub@v2", "t", "t")
        assert is_bisimilar(m1, m2) is True

    def test_minimize_single_state(self):
        m = DPPhaseMachine("dp:one@v1", "only", "only")
        m_min = minimize(m)
        assert isinstance(m_min, DPPhaseMachine)
        # Still one state (possibly renamed to canonical rep)
        assert len(m_min._phases) == 1

    def test_long_linear_chain_distinguishing_trace(self):
        """For chains of length n vs n+1, the distinguishing word has exactly n steps."""
        n = 5
        trace = find_distinguishing_trace(_linear(n), _linear(n + 1))
        assert trace is not None
        # The trace should be exactly n repetitions of "step" (accepting in L but not R)
        assert all(a == "step" for a in trace)
        assert len(trace) == n
