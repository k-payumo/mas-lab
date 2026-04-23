"""Workspace abstraction — orthogonal path/structure axis.

Decouples the *logical layout* of an agent's workspace from the persistence
backend.  Three implementations provided:

- ``FileWorkspace``     — maps to disk (OpenClaw equivalent layout)
- ``InMemoryWorkspace`` — maps to an ``InMemoryBackend`` (testing, mas-lab)
- ``RunWorkspace``      — auto-creates a per-run directory under a default root

MEMORY.md concept
-----------------
Each agent may own a structured memory file (``MEMORY.md`` by default)
that persists across sessions.  The workspace manages its lifecycle
while the persistence backend handles actual I/O.

Workspace prompt files
----------------------
A workspace may contain prompt files that are loaded into context:
- ``IDENTITY.md``  — agent identity / role prompt (→ SYSTEM_HEADER)
- ``AGENTS.md``    — available sub-agents directory (→ SYSTEM_AGENTS)
- ``MEMORY.md``    — persistent memory notes (→ SYSTEM_MEMORY)

These files are read by the ``WorkspaceContextProvider`` plugin.
"""

from __future__ import annotations

import json
import logging
import os
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, List, Optional

from ._persistence import (
    FileBackend,
    InMemoryBackend,
    PersistenceBackend,
)
from ._types import MemoryFile

logger = logging.getLogger(__name__)

# Default run folder — matches MAS convention
_DEFAULT_RUN_ROOT = os.path.join(os.path.expanduser("~"), ".mas", "runs")

# Workspace prompt file names (OpenClaw convention)
WORKSPACE_PROMPT_FILES = (
    "IDENTITY.md", "SOUL.md", "USER.md",
    "AGENTS.md", "TOOLS.md", "MEMORY.md",
)


class Workspace(ABC):
    """Abstract agent workspace — path resolution + MEMORY.md lifecycle.

    A workspace knows HOW to map logical names (session, memory file,
    index) to backend keys, but delegates actual I/O to a
    ``PersistenceBackend``.
    """

    def __init__(self, backend: PersistenceBackend) -> None:
        self._backend = backend

    @property
    def backend(self) -> PersistenceBackend:
        return self._backend

    # --- Path resolution ---

    @abstractmethod
    def session_key(self, agent_id: str, session_id: str) -> str:
        """Backend key for the session messages file."""
        ...

    @abstractmethod
    def index_key(self, agent_id: str) -> str:
        """Backend key for the sessions index file."""
        ...

    @abstractmethod
    def memory_file_key(self, agent_id: str, filename: str = "MEMORY.md") -> str:
        """Backend key for the agent's memory file."""
        ...

    @abstractmethod
    def session_dir_key(self, agent_id: str, session_id: str) -> str:
        """Backend key prefix for the session directory."""
        ...

    # --- MEMORY.md lifecycle ---

    def read_memory_file(
        self, agent_id: str, filename: str = "MEMORY.md"
    ) -> MemoryFile:
        """Read or create the agent's memory file."""
        key = self.memory_file_key(agent_id, filename)
        raw = self._backend.read(key)
        if raw is None:
            return MemoryFile(path=key, content="", metadata={"agent_id": agent_id})
        return MemoryFile(path=key, content=raw, metadata={"agent_id": agent_id})

    def write_memory_file(
        self, agent_id: str, content: str, filename: str = "MEMORY.md"
    ) -> None:
        """Write the agent's memory file."""
        key = self.memory_file_key(agent_id, filename)
        self._backend.write(key, content)

    # --- Session helpers ---

    def read_session(self, agent_id: str, session_id: str) -> Optional[str]:
        return self._backend.read(self.session_key(agent_id, session_id))

    def write_session(self, agent_id: str, session_id: str, data: str) -> None:
        self._backend.write(self.session_key(agent_id, session_id), data)

    def delete_session(self, agent_id: str, session_id: str) -> bool:
        return self._backend.delete(self.session_dir_key(agent_id, session_id))

    def read_index(self, agent_id: str) -> Dict[str, Any]:
        raw = self._backend.read(self.index_key(agent_id))
        if raw is None:
            return {}
        try:
            return json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            return {}

    def write_index(self, agent_id: str, index: Dict[str, Any]) -> None:
        self._backend.write(
            self.index_key(agent_id),
            json.dumps(index, ensure_ascii=False, indent=2),
        )


class FileWorkspace(Workspace):
    """Filesystem workspace — OpenClaw-equivalent layout.

    Layout::

        {root}/agents/{agent_id}/sessions/{session_id}/messages.json
        {root}/agents/{agent_id}/sessions/sessions.json
        {root}/agents/{agent_id}/MEMORY.md
    """

    def __init__(self, root_dir: str) -> None:
        super().__init__(FileBackend(root_dir))

    def session_key(self, agent_id: str, session_id: str) -> str:
        return f"agents/{agent_id}/sessions/{session_id}/messages.json"

    def index_key(self, agent_id: str) -> str:
        return f"agents/{agent_id}/sessions/sessions.json"

    def memory_file_key(self, agent_id: str, filename: str = "MEMORY.md") -> str:
        return f"agents/{agent_id}/{filename}"

    def session_dir_key(self, agent_id: str, session_id: str) -> str:
        return f"agents/{agent_id}/sessions/{session_id}"


class InMemoryWorkspace(Workspace):
    """In-memory workspace — same layout, no disk I/O.

    Uses the same key structure as ``FileWorkspace`` but backed
    by ``InMemoryBackend``.  Drop-in replacement for tests and
    short-lived mas-lab runs.
    """

    def __init__(self) -> None:
        super().__init__(InMemoryBackend())

    def session_key(self, agent_id: str, session_id: str) -> str:
        return f"agents/{agent_id}/sessions/{session_id}/messages.json"

    def index_key(self, agent_id: str) -> str:
        return f"agents/{agent_id}/sessions/sessions.json"

    def memory_file_key(self, agent_id: str, filename: str = "MEMORY.md") -> str:
        return f"agents/{agent_id}/{filename}"

    def session_dir_key(self, agent_id: str, session_id: str) -> str:
        return f"agents/{agent_id}/sessions/{session_id}"


class RunWorkspace(Workspace):
    """Auto-creating workspace with a deterministic run folder.

    Unlike ``FileWorkspace`` which expects an existing root, ``RunWorkspace``
    automatically creates the directory tree on first access.  It generates a
    deterministic run folder path from the agent and session IDs.

    Layout::

        {run_root}/{agent_id}/sessions/{session_id}/messages.json
        {run_root}/{agent_id}/sessions/sessions.json
        {run_root}/{agent_id}/IDENTITY.md
        {run_root}/{agent_id}/AGENTS.md
        {run_root}/{agent_id}/MEMORY.md
        {run_root}/{agent_id}/memory/*.md

    The directory is created lazily on the first write operation via the
    underlying ``FileBackend`` (which calls ``p.parent.mkdir(parents=True)``).

    Parameters
    ----------
    run_root:
        Root directory for all runs.  Default: ``~/.mas/runs``.
    agent_id:
        Agent identifier (used as the top-level folder name).
        If not provided, ``"default"`` is used until set via ``init_agent()``.
    """

    def __init__(
        self,
        run_root: str = _DEFAULT_RUN_ROOT,
        agent_id: str = "default",
    ) -> None:
        self._run_root = Path(run_root)
        self._agent_id = agent_id
        # Create root and agent dir eagerly — the workspace must exist
        agent_dir = self._run_root / agent_id
        agent_dir.mkdir(parents=True, exist_ok=True)
        super().__init__(FileBackend(str(self._run_root)))
        logger.debug("RunWorkspace: initialized at %s for agent %s", self._run_root, agent_id)

    @property
    def agent_dir(self) -> Path:
        """Absolute path to this agent's workspace directory."""
        return self._run_root / self._agent_id

    def init_agent(self, agent_id: str) -> None:
        """(Re-)initialize workspace for a specific agent, creating dirs."""
        self._agent_id = agent_id
        (self._run_root / agent_id).mkdir(parents=True, exist_ok=True)
        logger.debug("RunWorkspace: re-initialized for agent %s", agent_id)

    # --- Path resolution (flat layout, no extra 'agents/' prefix) ---

    def session_key(self, agent_id: str, session_id: str) -> str:
        return f"{agent_id}/sessions/{session_id}/messages.json"

    def index_key(self, agent_id: str) -> str:
        return f"{agent_id}/sessions/sessions.json"

    def memory_file_key(self, agent_id: str, filename: str = "MEMORY.md") -> str:
        return f"{agent_id}/{filename}"

    def session_dir_key(self, agent_id: str, session_id: str) -> str:
        return f"{agent_id}/sessions/{session_id}"

    # --- Workspace prompt file helpers ---

    def list_prompt_files(self, agent_id: Optional[str] = None) -> List[str]:
        """List all prompt files (*.md) in the agent's workspace directory."""
        aid = agent_id or self._agent_id
        agent_path = self._run_root / aid
        result: List[str] = []
        for name in WORKSPACE_PROMPT_FILES:
            if (agent_path / name).exists():
                result.append(name)
        # Also scan memory/ subdirectory
        mem_dir = agent_path / "memory"
        if mem_dir.is_dir():
            for f in sorted(mem_dir.glob("*.md")):
                result.append(f"memory/{f.name}")
        return result

    def read_prompt_file(self, filename: str, agent_id: Optional[str] = None) -> Optional[str]:
        """Read a prompt file from the agent's workspace.

        Returns None if the file doesn't exist.
        """
        aid = agent_id or self._agent_id
        key = self.memory_file_key(aid, filename)
        return self._backend.read(key)

    def write_prompt_file(
        self, filename: str, content: str, agent_id: Optional[str] = None
    ) -> None:
        """Write a prompt file to the agent's workspace."""
        aid = agent_id or self._agent_id
        key = self.memory_file_key(aid, filename)
        self._backend.write(key, content)
