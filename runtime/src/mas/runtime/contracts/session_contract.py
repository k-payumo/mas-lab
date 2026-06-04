"""SessionContract — durable per-contact session state.

Paper Reference: Section 2.1 — "Statelessness as a Design Principle"

How can we be stateless AND have session state?
------------------------------------------------
The agent *process* is stateless — it is a pure function::

    (SessionState, SensorEvent) → (NewSessionState, Action)

``SessionState`` is loaded from an external store BEFORE each step and
written back AFTER. No state lives in the process.  Any worker in the
cluster can resume any session by loading its state from the store.

``SessionContract`` is the plugin interface over that external store.
Implementations range from in-process dicts (tests, single-user) to
Redis (multi-instance production) or PostgreSQL (auditable enterprise).

Session model
-------------
A *session* corresponds to one persistent conversation context between
the agent and a contact over a specific channel::

    session_id  = "<source>:<channel_id>"   e.g. "telegram:123456"
    contact_id  = "<source>:<user_id>"       e.g. "telegram:u789"

Multiple contacts can share a session (group chats). One contact can
have multiple sessions (different channels/agents).

``SessionState`` is intentionally minimal — it holds the conversation
history and a free-form metadata dict.  Design patterns, memory backends,
and skill plugins store their own state in ``metadata`` or in dedicated
stores (episodic memory, Redis, etc.).

Relationship to AgentState
---------------------------
``AgentState``   — ephemeral, per-run (exists only during one LLM step).
``SessionState`` — durable, per-contact (persists across runs).

The runtime merges them before calling the LLM::

    agent_state.session_id = session_state.session_id
    agent_state.history    = session_state.history[-N:]   # windowed

Relationship to MemoryContract
-------------------------------
``MemoryContract`` — semantic/episodic/procedural memory store
                     (arbitrary key-value with provenance, versioning,
                     embeddings for RAG).
``SessionContract`` — lightweight conversation state + contact metadata
                      (who said what, in which session, for how long).

They complement each other. For a simple chatbot only SessionContract
is needed. For agents that accumulate knowledge over time, both are used.

Implementation hierarchy
------------------------
``InMemorySessionStore``  — single-process, in-memory dict. Ideal for tests and
                            single-user local deployment.
``RedisSessionStore``     — Redis HSET per session_id. Ideal for multi-instance
                            production (import-optional).

Example::

    session_store = InMemorySessionStore()
    state = session_store.load_session(session_id="telegram:123456",
                                        contact_id="telegram:u789")
    state.history.append({"role": "user", "content": "Hello"})
    session_store.save_session(state)
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.base import BasePlugin, Cardinality  # L3->L3


@dataclass
class SessionState:
    """Durable conversation state for one (contact, channel) pair.

    Fields
    ------
    session_id:
        Unique session identifier. Format: ``"<source>:<channel_id>"``.
    contact_id:
        Identifier of the primary contact. None for autonomous sessions.
    source:
        Signal source / channel name (e.g. ``"telegram"``, ``"cli"``).
    history:
        Ordered list of conversation turns. Each item is a dict with
        at least ``{"role": "user"|"assistant"|"system", "content": str}``.
    metadata:
        Free-form dict for session-scoped data: user profile, preferences,
        pairing status, custom state from design patterns, etc.
    created_at:
        Unix epoch when the session was first created.
    updated_at:
        Unix epoch of the last modification.
    active:
        Whether the session is currently considered active.
    """

    session_id: str
    contact_id: Optional[str] = None
    source: str = "unknown"
    history: List[Dict[str, Any]] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    active: bool = True

    def append_turn(self, role: str, content: Any) -> None:
        """Append a conversation turn and bump ``updated_at``."""
        self.history.append({"role": role, "content": content, "ts": time.time()})
        self.updated_at = time.time()

    def windowed_history(self, n: int = 20) -> List[Dict[str, Any]]:
        """Return the last *n* turns (system messages always included)."""
        system = [t for t in self.history if t.get("role") == "system"]
        non_system = [t for t in self.history if t.get("role") != "system"]
        return system + non_system[-n:]


class SessionContract(BasePlugin):
    """Interface for loading/saving durable per-contact session state.

    Cardinality: EXACTLY_ONE — each agent must have exactly one session store.

    Implementations:
    - ``InMemorySessionStore``  — in-process dict (tests, single-user)
    - ``RedisSessionStore``     — Redis HSET (multi-instance prod)

    All methods pass through ``pre_session_access`` / ``post_session_access``
    hooks, making session access auditable.
    """

    contract_id = "session"
    cardinality = Cardinality.EXACTLY_ONE

    def load_session(
        self,
        session_id: str,
        contact_id: Optional[str] = None,
        source: str = "unknown",
    ) -> SessionState:
        """Load a session, creating it if it does not exist.

        Args:
            session_id: Unique session key (``"<source>:<channel_id>"``).
            contact_id: Contact identifier (used on first creation).
            source:     Channel source name (used on first creation).

        Returns:
            Populated ``SessionState``. Always returns a valid state.
        """
        raise NotImplementedError

    def save_session(self, state: SessionState) -> None:
        """Persist the session state back to the store.

        Args:
            state: Modified ``SessionState`` returned by ``load_session``.
        """
        raise NotImplementedError

    def delete_session(self, session_id: str) -> bool:
        """Delete a session from the store.

        Returns:
            True if the session existed and was deleted; False otherwise.
        """
        raise NotImplementedError

    def list_sessions(
        self,
        contact_id: Optional[str] = None,
        source: Optional[str] = None,
        active_only: bool = False,
    ) -> List[SessionState]:
        """List sessions, optionally filtered.

        Args:
            contact_id: Filter by contact.
            source:     Filter by channel source.
            active_only: Only return active sessions.

        Returns:
            List of ``SessionState`` objects (metadata only — history may
            be truncated for list views).
        """
        raise NotImplementedError

    # ------------------------------------------------------------------
    # Hook plane stubs
    # ------------------------------------------------------------------

    def on_pre_session_access(self, session_id: str, operation: str) -> None:
        """Hook: called BEFORE any session read/write.

        Override to enforce access control, rate-limit, or audit.
        ``operation`` is ``"load"``, ``"save"``, ``"delete"``, or ``"list"``.
        """

    def on_post_session_access(self, session_id: str, operation: str, state: Optional[SessionState]) -> None:
        """Hook: called AFTER a session read/write completes."""


# ---------------------------------------------------------------------------
# Built-in implementation: in-process dict (no external dependencies)
# ---------------------------------------------------------------------------


class InMemorySessionStore(SessionContract):
    """In-memory session store — single process, no persistence.

    Suitable for:
    - Unit tests
    - Single-user local deployments (CLI agent, ``mas-lab demo``)
    - Prototype / experimentation

    Not suitable for multi-instance deployments (state is not shared).
    """

    def __init__(self) -> None:
        super().__init__()
        self._store: Dict[str, SessionState] = {}

    def load_session(
        self,
        session_id: str,
        contact_id: Optional[str] = None,
        source: str = "unknown",
    ) -> SessionState:
        if session_id not in self._store:
            self._store[session_id] = SessionState(
                session_id=session_id,
                contact_id=contact_id,
                source=source,
            )
        return self._store[session_id]

    def save_session(self, state: SessionState) -> None:
        state.updated_at = time.time()
        self._store[state.session_id] = state

    def delete_session(self, session_id: str) -> bool:
        if session_id in self._store:
            del self._store[session_id]
            return True
        return False

    def list_sessions(
        self,
        contact_id: Optional[str] = None,
        source: Optional[str] = None,
        active_only: bool = False,
    ) -> List[SessionState]:
        states = list(self._store.values())
        if contact_id is not None:
            states = [s for s in states if s.contact_id == contact_id]
        if source is not None:
            states = [s for s in states if s.source == source]
        if active_only:
            states = [s for s in states if s.active]
        return states
