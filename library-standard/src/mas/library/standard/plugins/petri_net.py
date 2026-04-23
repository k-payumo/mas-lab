"""Petri net workflow engine — concurrent token-based execution.

Extends the DAG-based ``WorkflowSpec`` with Petri net semantics:
- **Places**: hold tokens (agent states, data, conditions)
- **Transitions**: fire when all input places have tokens
- **Arcs**: connect places ↔ transitions with optional weights
- **Inhibitor arcs**: block transitions when a place has tokens

This enables modelling concurrent agent workflows that DAGs cannot
express: synchronization barriers, mutual exclusion, fork/join,
resource pools, and bounded buffers.

Example — fork/join with two parallel agents::

    net = PetriNet("fork-join")

    # Places
    start = net.add_place("start", tokens=1)
    a_ready = net.add_place("agent_a_ready")
    b_ready = net.add_place("agent_b_ready")
    done = net.add_place("done")

    # Transitions
    fork = net.add_transition("fork")
    join = net.add_transition("join")

    # Arcs: start → fork → (a_ready, b_ready) → join → done
    net.add_arc(start, fork)
    net.add_arc(fork, a_ready)
    net.add_arc(fork, b_ready)
    net.add_arc(a_ready, join)
    net.add_arc(b_ready, join)
    net.add_arc(join, done)

    # Firing
    net.fire("fork")     # consumes start token, produces a_ready + b_ready
    net.fire("join")     # consumes both, produces done

MAS Integration
───────────────
Petri net places map to agent states (idle, working, waiting).
Transitions map to agent actions (delegate, respond, escalate).
The hook bus fires ``on_state_mutation`` when tokens move.

This module is a pure computation engine with no I/O dependencies.
"""
from __future__ import annotations

import copy
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Core types
# ---------------------------------------------------------------------------


class ArcType(str, Enum):
    """Arc types in the Petri net."""
    NORMAL = "normal"       # standard arc (consume/produce)
    INHIBITOR = "inhibitor" # blocks transition when place has tokens
    READ = "read"           # tests for tokens without consuming


@dataclass
class Place:
    """A place holds tokens. Maps to an agent state or resource."""
    id: str
    tokens: int = 0
    capacity: int = 0       # 0 = unbounded
    metadata: Dict[str, Any] = field(default_factory=dict)

    def has_tokens(self, n: int = 1) -> bool:
        return self.tokens >= n

    def add_tokens(self, n: int = 1) -> None:
        if self.capacity and self.tokens + n > self.capacity:
            raise PetriNetError(
                f"Place {self.id}: capacity {self.capacity} exceeded "
                f"(current={self.tokens}, adding={n})"
            )
        self.tokens += n

    def remove_tokens(self, n: int = 1) -> None:
        if self.tokens < n:
            raise PetriNetError(
                f"Place {self.id}: insufficient tokens "
                f"(have={self.tokens}, need={n})"
            )
        self.tokens -= n


@dataclass
class Transition:
    """A transition fires when all input conditions are met."""
    id: str
    guard: Optional[Callable[["PetriNet"], bool]] = None
    priority: int = 0       # lower = fires first when multiple enabled
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Arc:
    """Connects a place to a transition (or vice versa)."""
    source: str             # place or transition ID
    target: str             # transition or place ID
    weight: int = 1
    arc_type: ArcType = ArcType.NORMAL


@dataclass
class FiringRecord:
    """Record of a transition firing for audit/replay."""
    transition_id: str
    consumed: Dict[str, int]   # place_id → tokens consumed
    produced: Dict[str, int]   # place_id → tokens produced
    timestamp: float = field(default_factory=time.time)


class PetriNetError(Exception):
    """Error in Petri net execution."""


# ---------------------------------------------------------------------------
# Petri Net
# ---------------------------------------------------------------------------


class PetriNet:
    """A Petri net for concurrent agent workflow modelling.

    The net is a bipartite graph of places and transitions connected
    by arcs.  Execution proceeds by firing enabled transitions, which
    consume and produce tokens according to arc weights.

    Parameters
    ----------
    name:
        Human-readable name for the net.
    """

    def __init__(self, name: str = "unnamed") -> None:
        self.name = name
        self._places: Dict[str, Place] = {}
        self._transitions: Dict[str, Transition] = {}
        self._arcs: List[Arc] = []
        self._history: List[FiringRecord] = []

    # -- Construction --

    def add_place(
        self,
        place_id: str,
        tokens: int = 0,
        capacity: int = 0,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Place:
        """Add a place to the net."""
        if place_id in self._places:
            raise PetriNetError(f"Place {place_id} already exists")
        p = Place(
            id=place_id,
            tokens=tokens,
            capacity=capacity,
            metadata=metadata or {},
        )
        self._places[place_id] = p
        return p

    def add_transition(
        self,
        transition_id: str,
        guard: Optional[Callable[["PetriNet"], bool]] = None,
        priority: int = 0,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Transition:
        """Add a transition to the net."""
        if transition_id in self._transitions:
            raise PetriNetError(f"Transition {transition_id} already exists")
        t = Transition(
            id=transition_id,
            guard=guard,
            priority=priority,
            metadata=metadata or {},
        )
        self._transitions[transition_id] = t
        return t

    def add_arc(
        self,
        source: str | Place | Transition,
        target: str | Place | Transition,
        weight: int = 1,
        arc_type: ArcType = ArcType.NORMAL,
    ) -> Arc:
        """Add an arc between a place and a transition.

        The source/target can be Place/Transition objects or string IDs.
        The net enforces bipartite structure: arcs must go
        place→transition or transition→place.
        """
        src_id = source.id if hasattr(source, "id") else source
        tgt_id = target.id if hasattr(target, "id") else target

        # Validate bipartite constraint
        src_is_place = src_id in self._places
        src_is_trans = src_id in self._transitions
        tgt_is_place = tgt_id in self._places
        tgt_is_trans = tgt_id in self._transitions

        if not (src_is_place or src_is_trans):
            raise PetriNetError(f"Source {src_id} not found in net")
        if not (tgt_is_place or tgt_is_trans):
            raise PetriNetError(f"Target {tgt_id} not found in net")
        if src_is_place == tgt_is_place:
            raise PetriNetError(
                "Arcs must connect place→transition or transition→place"
            )

        arc = Arc(source=src_id, target=tgt_id, weight=weight, arc_type=arc_type)
        self._arcs.append(arc)
        return arc

    # -- Query --

    def place(self, place_id: str) -> Place:
        return self._places[place_id]

    def transition(self, transition_id: str) -> Transition:
        return self._transitions[transition_id]

    @property
    def places(self) -> Dict[str, Place]:
        return dict(self._places)

    @property
    def transitions(self) -> Dict[str, Transition]:
        return dict(self._transitions)

    @property
    def marking(self) -> Dict[str, int]:
        """Current marking: {place_id: token_count}."""
        return {p.id: p.tokens for p in self._places.values()}

    @property
    def history(self) -> List[FiringRecord]:
        return list(self._history)

    def input_arcs(self, transition_id: str) -> List[Arc]:
        """Arcs from places into a transition."""
        return [
            a for a in self._arcs
            if a.target == transition_id and a.source in self._places
        ]

    def output_arcs(self, transition_id: str) -> List[Arc]:
        """Arcs from a transition to places."""
        return [
            a for a in self._arcs
            if a.source == transition_id and a.target in self._places
        ]

    # -- Enablement --

    def is_enabled(self, transition_id: str) -> bool:
        """Check if a transition can fire under the current marking."""
        trans = self._transitions.get(transition_id)
        if trans is None:
            return False

        # Check guard condition
        if trans.guard is not None and not trans.guard(self):
            return False

        for arc in self.input_arcs(transition_id):
            place = self._places[arc.source]
            if arc.arc_type == ArcType.NORMAL:
                if not place.has_tokens(arc.weight):
                    return False
            elif arc.arc_type == ArcType.INHIBITOR:
                if place.has_tokens(1):
                    return False
            elif arc.arc_type == ArcType.READ:
                if not place.has_tokens(arc.weight):
                    return False

        # Check output capacity
        for arc in self.output_arcs(transition_id):
            place = self._places[arc.target]
            if place.capacity and place.tokens + arc.weight > place.capacity:
                return False

        return True

    def enabled_transitions(self) -> List[str]:
        """Return all currently enabled transition IDs, sorted by priority."""
        enabled = [
            tid for tid in self._transitions
            if self.is_enabled(tid)
        ]
        enabled.sort(key=lambda tid: self._transitions[tid].priority)
        return enabled

    # -- Firing --

    def fire(self, transition_id: str) -> FiringRecord:
        """Fire a transition, consuming and producing tokens.

        Raises PetriNetError if the transition is not enabled.
        """
        if not self.is_enabled(transition_id):
            raise PetriNetError(
                f"Transition {transition_id} is not enabled "
                f"(marking: {self.marking})"
            )

        consumed: Dict[str, int] = {}
        produced: Dict[str, int] = {}

        # Consume from input places
        for arc in self.input_arcs(transition_id):
            if arc.arc_type == ArcType.NORMAL:
                self._places[arc.source].remove_tokens(arc.weight)
                consumed[arc.source] = arc.weight
            # READ and INHIBITOR don't consume

        # Produce to output places
        for arc in self.output_arcs(transition_id):
            self._places[arc.target].add_tokens(arc.weight)
            produced[arc.target] = arc.weight

        record = FiringRecord(
            transition_id=transition_id,
            consumed=consumed,
            produced=produced,
        )
        self._history.append(record)
        logger.debug(
            "Petri net %s: fired %s (consumed=%s, produced=%s)",
            self.name, transition_id, consumed, produced,
        )
        return record

    def fire_enabled(self, max_steps: int = 1000) -> List[FiringRecord]:
        """Fire transitions until no more are enabled (or max_steps reached).

        Uses priority-ordered firing (deterministic for same priority).
        Returns the list of all firing records.
        """
        records: List[FiringRecord] = []
        for _ in range(max_steps):
            enabled = self.enabled_transitions()
            if not enabled:
                break
            record = self.fire(enabled[0])
            records.append(record)
        return records

    # -- State management --

    def snapshot(self) -> Dict[str, Any]:
        """Capture the full net state for checkpoint/restore."""
        return {
            "name": self.name,
            "marking": self.marking,
            "history_len": len(self._history),
        }

    def set_marking(self, marking: Dict[str, int]) -> None:
        """Restore marking from a snapshot."""
        for pid, tokens in marking.items():
            if pid in self._places:
                self._places[pid].tokens = tokens

    def reset(self) -> None:
        """Reset all tokens to zero and clear history."""
        for place in self._places.values():
            place.tokens = 0
        self._history.clear()

    # -- Analysis --

    def is_deadlocked(self) -> bool:
        """Check if no transition can fire (deadlock detection)."""
        return len(self.enabled_transitions()) == 0

    def reachable_markings(self, max_markings: int = 10000) -> List[Dict[str, int]]:
        """Compute all reachable markings from the current state.

        Uses breadth-first exploration.  Stops at max_markings to
        prevent explosion for unbounded nets.
        """
        initial = self.marking
        visited: List[Dict[str, int]] = [initial]
        queue = [initial]
        marking_strs: Set[str] = {str(sorted(initial.items()))}

        while queue and len(visited) < max_markings:
            current = queue.pop(0)

            # Temporarily set marking
            saved = self.marking
            self.set_marking(current)

            for tid in self.enabled_transitions():
                # Fire in a copy
                saved_before = self.marking
                self.fire(tid)
                new_marking = self.marking
                key = str(sorted(new_marking.items()))

                if key not in marking_strs:
                    marking_strs.add(key)
                    visited.append(new_marking)
                    queue.append(new_marking)

                # Restore
                self.set_marking(saved_before)

            self.set_marking(saved)

        return visited
