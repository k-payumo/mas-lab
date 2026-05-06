"""Persistence backends — orthogonal storage axis.

Abstracts HOW data is stored (file system, in-memory, SQLite) from
WHAT logic operates on it.  All other memory building blocks compose
with a ``PersistenceBackend`` rather than hardcoding I/O.

Tagged implementations:
- ``FileBackend``     — filesystem (OpenClaw equivalent)
- ``InMemoryBackend`` — dict-based (testing, mas-lab)
"""

from __future__ import annotations

import json
import logging
import os
import threading
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class PersistenceBackend(ABC):
    """Abstract storage backend.

    Key/value interface where keys are slash-separated logical paths
    (e.g. ``agents/myagent/sessions/s1/messages.json``) and values are
    UTF-8 strings (typically JSON).
    """

    @abstractmethod
    def read(self, key: str) -> Optional[str]:
        """Read a value by key.  Returns None if absent."""
        ...

    @abstractmethod
    def write(self, key: str, data: str) -> None:
        """Write a value.  Creates parent structure as needed."""
        ...

    @abstractmethod
    def delete(self, key: str) -> bool:
        """Delete a key.  Returns True if it existed."""
        ...

    @abstractmethod
    def exists(self, key: str) -> bool:
        """Check whether a key exists."""
        ...

    @abstractmethod
    def list_keys(self, prefix: str = "") -> List[str]:
        """List keys with the given prefix."""
        ...


class FileBackend(PersistenceBackend):
    """Filesystem-based persistence (OpenClaw equivalent).

    Maps logical keys to files under ``root_dir``:
    key ``agents/a1/sessions/s1/messages.json`` → ``{root_dir}/agents/a1/sessions/s1/messages.json``.
    """

    def __init__(self, root_dir: str) -> None:
        self._root = Path(os.path.expanduser(root_dir))
        self._locks: Dict[str, threading.Lock] = {}

    def _path(self, key: str) -> Path:
        return self._root / key

    def _lock_for(self, key: str) -> threading.Lock:
        if key not in self._locks:
            self._locks[key] = threading.Lock()
        return self._locks[key]

    def read(self, key: str) -> Optional[str]:
        p = self._path(key)
        if not p.exists():
            return None
        with self._lock_for(key):
            return p.read_text(encoding="utf-8")

    def write(self, key: str, data: str) -> None:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        with self._lock_for(key):
            p.write_text(data, encoding="utf-8")

    def delete(self, key: str) -> bool:
        import shutil
        p = self._path(key)
        if p.is_dir():
            shutil.rmtree(p)
            return True
        if p.exists():
            p.unlink()
            return True
        return False

    def exists(self, key: str) -> bool:
        return self._path(key).exists()

    def list_keys(self, prefix: str = "") -> List[str]:
        base = self._path(prefix)
        if not base.exists():
            return []
        results = []
        for p in base.rglob("*"):
            if p.is_file():
                results.append(str(p.relative_to(self._root)))
        return results

    @property
    def root_dir(self) -> Path:
        return self._root


class InMemoryBackend(PersistenceBackend):
    """In-memory dict-based persistence (testing, mas-lab).

    Functionally equivalent to ``FileBackend`` but stores everything
    in a plain dict.  Ideal for unit tests and short-lived lab runs.
    """

    def __init__(self) -> None:
        self._store: Dict[str, str] = {}

    def read(self, key: str) -> Optional[str]:
        return self._store.get(key)

    def write(self, key: str, data: str) -> None:
        self._store[key] = data

    def delete(self, key: str) -> bool:
        # Delete exact key or all keys with this prefix (directory equivalent)
        found = False
        to_del = [k for k in self._store if k == key or k.startswith(key + "/")]
        for k in to_del:
            del self._store[k]
            found = True
        return found

    def exists(self, key: str) -> bool:
        if key in self._store:
            return True
        # Check if any sub-key exists (directory equivalent)
        return any(k.startswith(key + "/") for k in self._store)

    def list_keys(self, prefix: str = "") -> List[str]:
        if not prefix:
            return list(self._store.keys())
        return [k for k in self._store if k.startswith(prefix)]

    @property
    def store(self) -> Dict[str, str]:
        """Direct access to the underlying dict (useful in tests)."""
        return self._store
