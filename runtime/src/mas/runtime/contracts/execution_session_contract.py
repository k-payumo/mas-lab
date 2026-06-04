"""ExecutionSessionContract — durable checkpoint store for Mealy execution state.

Motivation
----------
``ExecutionSession`` holds the Mealy machine state for one in-flight agent run:
current state (IDLE / REASONING / ACTING / …), pending and barrier calls,
messages, design-pattern state, step budget.

For **short-lived** agents (single-shot Q&A) this is ephemeral — the session
is created in memory, consumed in <1 s, and discarded.  No persistence needed.

For **long-running** agents that dispatch sub-agents (delegation), the session
can be open for minutes or hours.  If the process crashes and restarts:

  * The orchestrator does not know which calls were dispatched.
  * Results from sub-agents that arrived while the orchestrator was down are
    lost (or the sub-agent retries into a void).
  * The Mealy machine restarts from IDLE, producing duplicate dispatches or
    silent task drops.

``ExecutionSessionContract`` solves this by providing a *checkpoint* interface
that the runtime calls after every durable state change:

    open_barrier()       → checkpoint()   (we know what we're waiting for)
    add_barrier_result() → checkpoint()   (partial progress is durable)
    close_barrier()      → checkpoint()   (step complete, Mealy advanced)

On restart, the runtime calls ``load_execution()`` to restore the session and
continues the Mealy loop from where it left off.

Relationship to other contracts
---------------------------------
``SessionContract``          — conversation log (what was said, from/to whom).
``ExecutionSessionContract`` — Mealy execution state (where is the machine,
                               what calls are in-flight, what results arrived).
``MemoryContract``           — long-term semantic / episodic knowledge store.

These three are orthogonal:

    ┌─────────────────────────┬───────────────────────────────────────────┐
    │  Contract               │  What it stores                           │
    ├─────────────────────────┼───────────────────────────────────────────┤
    │  SessionContract        │  history[], metadata, contact info        │
    │  ExecutionSessionContract│  mealy_state, pending_calls, barrier,    │
    │                         │  messages[], step_index, dp_state stub    │
    │  MemoryContract         │  embedded facts, episodic memories, RAG   │
    └─────────────────────────┴───────────────────────────────────────────┘

Checkpoint granularity
----------------------
The runtime decides *when* to checkpoint.  The contract does not enforce a
cadence.  Recommended checkpoints:

    1. After ``open_barrier()``       — durable record of what was dispatched.
    2. After ``add_barrier_result()`` — partial barrier progress is preserved.
    3. After ``close_barrier()``      — step boundary; Mealy state advanced.
    4. After every Mealy transition   — maximum resilience.

Implementations
---------------
``InMemoryExecutionStore``   — dict-based, single-process, no persistence.
                               Suitable for tests and short-lived agents.
``RedisExecutionStore``      — Redis HSET per (session_id, run_id).
                               Suitable for multi-instance, fault-tolerant agents.
``FileExecutionStore``       — JSON files under a configurable directory.
                               Suitable for single-machine, restart-resilient agents.

Hook plane
----------
``on_pre_checkpoint(session)``   — called BEFORE writing.
``on_post_checkpoint(session)``  — called AFTER writing.
``on_pre_restore(session_id, run_id)`` — called BEFORE reading.
``on_post_restore(session)``     — called AFTER reading (``None`` if not found).
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.base import BasePlugin, Cardinality  # L3→L3
from mas.runtime.contracts.execution_session import ExecutionSession


class ExecutionSessionContract(BasePlugin):
    """Plugin interface for durable Mealy execution state checkpointing.

    Cardinality: EXACTLY_ONE — each agent has one execution store.

    Implementations provide save/load semantics for ``ExecutionSession``
    objects keyed by ``(session_id, run_id)``.

    A single session_id may have multiple run_ids (one per ``handle_task()``
    invocation).  ``load_execution`` disambiguates by run_id.
    ``latest_execution`` returns the most recent checkpoint for a session_id
    regardless of run_id — useful for session-level recovery.
    """

    contract_id = "execution_session"
    cardinality = Cardinality.EXACTLY_ONE

    # ------------------------------------------------------------------
    # Core interface
    # ------------------------------------------------------------------

    def checkpoint(self, session: ExecutionSession) -> None:
        """Persist the current execution state.

        Called by the runtime at durable state boundaries (barrier open,
        result received, step complete).  Implementations MUST be idempotent:
        checkpointing the same state twice must not corrupt the store.

        Args:
            session: Current ``ExecutionSession`` to persist.
        """
        raise NotImplementedError

    def load_execution(
        self, session_id: str, run_id: str
    ) -> Optional[ExecutionSession]:
        """Restore a specific execution session checkpoint.

        Args:
            session_id: The session identifier.
            run_id:     The run identifier (one per ``handle_task()`` call).

        Returns:
            Restored ``ExecutionSession``, or ``None`` if not found.
            ``dp_state`` is always ``None`` on restore (re-initialised by
            the runtime on the first step after recovery).
        """
        raise NotImplementedError

    def latest_execution(self, session_id: str) -> Optional[ExecutionSession]:
        """Return the most recently checkpointed execution for a session.

        Used for session-level recovery when the run_id is unknown (e.g.
        after a process restart that lost its in-memory run_id mapping).

        Args:
            session_id: The session identifier.

        Returns:
            Most recently checkpointed ``ExecutionSession``, or ``None``.
        """
        raise NotImplementedError

    def delete_execution(self, session_id: str, run_id: str) -> bool:
        """Delete a specific checkpoint from the store.

        Args:
            session_id: The session identifier.
            run_id:     The run identifier.

        Returns:
            ``True`` if the checkpoint existed and was deleted; ``False``
            if it was not found.
        """
        raise NotImplementedError

    def list_executions(self, session_id: str) -> List[Dict[str, Any]]:
        """List all checkpoints for a session (lightweight metadata only).

        Returns a list of dicts with at minimum:
            ``{"session_id": str, "run_id": str, "mealy_state": str,
              "step_index": int, "updated_at": float}``

        Args:
            session_id: The session identifier to list checkpoints for.

        Returns:
            List of lightweight checkpoint descriptors, ordered by
            ``updated_at`` ascending (oldest first).
        """
        raise NotImplementedError

    # ------------------------------------------------------------------
    # Hook plane stubs (override in implementations or middleware)
    # ------------------------------------------------------------------

    def on_pre_checkpoint(self, session: ExecutionSession) -> None:
        """Hook: called BEFORE a checkpoint write.

        Override to add encryption, audit logging, or rate-limiting.
        """

    def on_post_checkpoint(self, session: ExecutionSession) -> None:
        """Hook: called AFTER a checkpoint write completes."""

    def on_pre_restore(self, session_id: str, run_id: Optional[str]) -> None:
        """Hook: called BEFORE a checkpoint read.

        ``run_id`` is ``None`` when ``latest_execution()`` is called.
        """

    def on_post_restore(
        self, session_id: str, session: Optional[ExecutionSession]
    ) -> None:
        """Hook: called AFTER a checkpoint read (``session`` is ``None`` if not found)."""


# ---------------------------------------------------------------------------
# Built-in implementation: in-process dict (no external dependencies)
# ---------------------------------------------------------------------------


class InMemoryExecutionStore(ExecutionSessionContract):
    """In-memory execution checkpoint store — single process, no persistence.

    Suitable for:
    - Unit tests
    - Short-lived single-step agents
    - Development / local experimentation

    Not suitable for:
    - Long-running agents with delegation (state is lost on process restart)
    - Multi-instance deployments (state is not shared across processes)

    Storage layout::

        _store[session_id][run_id] = {serialised ExecutionSession dict}

    ``updated_at`` is used to determine the "latest" checkpoint.
    """

    def __init__(self) -> None:
        super().__init__()
        # session_id → {run_id → serialised dict}
        self._store: Dict[str, Dict[str, Dict[str, Any]]] = {}

    def checkpoint(self, session: ExecutionSession) -> None:
        self.on_pre_checkpoint(session)
        if session.session_id not in self._store:
            self._store[session.session_id] = {}
        self._store[session.session_id][session.run_id] = session.to_dict()
        self.on_post_checkpoint(session)

    def load_execution(
        self, session_id: str, run_id: str
    ) -> Optional[ExecutionSession]:
        self.on_pre_restore(session_id, run_id)
        data = self._store.get(session_id, {}).get(run_id)
        session = ExecutionSession.from_dict(data) if data else None
        self.on_post_restore(session_id, session)
        return session

    def latest_execution(self, session_id: str) -> Optional[ExecutionSession]:
        self.on_pre_restore(session_id, None)
        runs = self._store.get(session_id, {})
        if not runs:
            self.on_post_restore(session_id, None)
            return None
        # Pick run with highest updated_at
        latest_data = max(runs.values(), key=lambda d: d.get("updated_at", 0.0))
        session = ExecutionSession.from_dict(latest_data)
        self.on_post_restore(session_id, session)
        return session

    def delete_execution(self, session_id: str, run_id: str) -> bool:
        runs = self._store.get(session_id, {})
        if run_id in runs:
            del runs[run_id]
            if not runs:
                del self._store[session_id]
            return True
        return False

    def list_executions(self, session_id: str) -> List[Dict[str, Any]]:
        runs = self._store.get(session_id, {})
        descriptors = [
            {
                "session_id": d.get("session_id", session_id),
                "run_id": d.get("run_id", ""),
                "mealy_state": d.get("mealy_state", "unknown"),
                "step_index": d.get("step_index", 0),
                "updated_at": d.get("updated_at", 0.0),
            }
            for d in runs.values()
        ]
        return sorted(descriptors, key=lambda x: x["updated_at"])
