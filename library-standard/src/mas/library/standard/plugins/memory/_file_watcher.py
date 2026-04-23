"""File watcher + sync policy — orthogonal monitoring axis.

Controls WHEN and HOW memory files are re-indexed:
- ``SyncPolicy``: declarative conditions for triggering re-indexing
- ``FileWatcher``: monitors workspace files and triggers sync based on policy

OpenClaw equivalence:
- ``sync.files.watch`` — debounced inotify on MEMORY.md + memory/*.md
- ``sync.files.interval`` — periodic re-index ("5m")
- ``sync.sessions.deltaMessages = 50`` / ``sync.sessions.deltaBytes = 100000``
- ``sync.postCompaction.force = true``
"""

from __future__ import annotations

import hashlib
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set

logger = logging.getLogger(__name__)

# OpenClaw defaults (from context-engine/types.ts)
DEFAULT_DEBOUNCE_MS = 1500
DEFAULT_SYNC_INTERVAL_S = 300  # "5m"
DEFAULT_DELTA_MESSAGES = 50
DEFAULT_DELTA_BYTES = 100_000  # 100 KB
DEFAULT_POST_COMPACTION_FORCE = True

# File patterns to watch (from OpenClaw)
DEFAULT_WATCH_PATTERNS = ("MEMORY.md", "memory/*.md")


@dataclass
class SyncPolicy:
    """Declarative policy for when to trigger re-indexing.

    Any condition being met triggers a sync:
    - ``on_session_start``: re-index when a session begins
    - ``on_search``: re-index before search (ensures fresh results)
    - ``interval_s``: periodic re-index (seconds, 0 = disabled)
    - ``delta_messages``: re-index after N new messages
    - ``delta_bytes``: re-index after N bytes of new content
    - ``post_compaction_force``: force re-index after compaction
    - ``on_file_change``: re-index when watched files change
    """

    on_session_start: bool = True
    on_search: bool = False
    interval_s: int = DEFAULT_SYNC_INTERVAL_S
    delta_messages: int = DEFAULT_DELTA_MESSAGES
    delta_bytes: int = DEFAULT_DELTA_BYTES
    post_compaction_force: bool = DEFAULT_POST_COMPACTION_FORCE
    on_file_change: bool = True
    debounce_ms: int = DEFAULT_DEBOUNCE_MS


@dataclass
class SyncState:
    """Mutable state tracking for sync decisions."""

    last_sync_time: float = 0.0
    messages_since_sync: int = 0
    bytes_since_sync: int = 0
    compaction_pending: bool = False
    file_change_pending: bool = False
    _file_hashes: Dict[str, str] = field(default_factory=dict)


class SyncTrigger:
    """Evaluates a SyncPolicy against a SyncState to decide if sync is needed.

    Pure function object — no side effects, no I/O.
    """

    def __init__(self, policy: Optional[SyncPolicy] = None) -> None:
        self._policy = policy or SyncPolicy()

    @property
    def policy(self) -> SyncPolicy:
        return self._policy

    def should_sync(
        self,
        state: SyncState,
        *,
        reason: str = "",
    ) -> bool:
        """Check if any sync condition is met.

        Parameters
        ----------
        state:
            Current sync state.
        reason:
            Hint about why we're checking (e.g., "session_start",
            "search", "post_compaction", "file_change", "periodic").
        """
        p = self._policy

        if reason == "session_start" and p.on_session_start:
            return True
        if reason == "search" and p.on_search:
            return True
        if reason == "post_compaction" and p.post_compaction_force:
            return True
        if reason == "file_change" and p.on_file_change and state.file_change_pending:
            return True

        # Interval-based
        if p.interval_s > 0:
            elapsed = time.time() - state.last_sync_time
            if elapsed >= p.interval_s:
                return True

        # Delta-based
        if state.messages_since_sync >= p.delta_messages:
            return True
        if state.bytes_since_sync >= p.delta_bytes:
            return True

        return False

    def mark_synced(self, state: SyncState) -> None:
        """Reset sync counters after a successful sync."""
        state.last_sync_time = time.time()
        state.messages_since_sync = 0
        state.bytes_since_sync = 0
        state.compaction_pending = False
        state.file_change_pending = False


class FileWatcher:
    """Lightweight file change detector for memory workspace files.

    Uses content hashing (not inotify) to detect changes — works
    everywhere without platform-specific dependencies.

    This is a *polling* watcher: call ``check()`` periodically or
    before operations. The ``SyncTrigger`` decides what to do.
    """

    def __init__(
        self,
        watch_paths: Optional[List[str]] = None,
        base_dir: str = ".",
    ) -> None:
        self._patterns = list(watch_paths or DEFAULT_WATCH_PATTERNS)
        self._base_dir = Path(base_dir)
        self._hashes: Dict[str, str] = {}

    def _resolve_paths(self) -> List[Path]:
        """Expand glob patterns to actual file paths."""
        resolved: List[Path] = []
        for pattern in self._patterns:
            matches = list(self._base_dir.glob(pattern))
            resolved.extend(matches)
        return resolved

    def watched_paths(self) -> List[Path]:
        """Public accessor — resolve configured glob patterns to file paths."""
        return self._resolve_paths()

    @staticmethod
    def _hash_file(path: Path) -> str:
        """Compute a fast content hash of a file."""
        try:
            content = path.read_bytes()
            return hashlib.md5(content).hexdigest()
        except (OSError, IOError):
            return ""

    def check(self) -> List[str]:
        """Check for file changes since last check.

        Returns a list of changed file paths (relative to base_dir).
        """
        changed: List[str] = []
        for path in self._resolve_paths():
            rel = str(path.relative_to(self._base_dir))
            current_hash = self._hash_file(path)
            if not current_hash:
                # File disappeared — still a change
                if rel in self._hashes:
                    changed.append(rel)
                    del self._hashes[rel]
                continue
            prev_hash = self._hashes.get(rel)
            if prev_hash != current_hash:
                changed.append(rel)
                self._hashes[rel] = current_hash

        return changed

    def reset(self) -> None:
        """Clear stored hashes — next check will detect all files as changed."""
        self._hashes.clear()
