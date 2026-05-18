# 03 — Memory

Give your agent short-term session memory and optional long-term persistence
by implementing `MemoryContract` as a plugin.

> **Prerequisites:** Complete [01 — Hello agent](01-hello-agent.md).

---

## What you will learn

- `MemoryContract` — the interface that stores and retrieves conversation history
- How to implement a memory plugin and register it in the manifest
- How to control memory scope (session vs. persistent)

---

## 1. The MemoryContract interface

```python
from mas.runtime.contracts import MemoryContract

class MyMemoryPlugin(MemoryContract):
    def read_memory(self, session_id: str, max_turns: int) -> list[dict]:
        """Return the last `max_turns` conversation turns for this session."""
        ...

    def write_memory(self, session_id: str, turn: dict) -> None:
        """Persist a new conversation turn."""
        ...
```

Register it in `agent.yaml`:

```yaml
spec:
  plugins:
    - name: memory
      module_path: my_plugins.my_memory_plugin
      class_name: MyMemoryPlugin
      config:
        max_turns: 20
```

---

## 2. In-memory implementation (session-scoped)

A simple list-based implementation keeps history for the lifetime of the process:

```python
from collections import deque
from mas.runtime.contracts import MemoryContract

class InMemoryPlugin(MemoryContract):
    def __init__(self, config: dict) -> None:
        self._max = config.get("max_turns", 20)
        self._store: dict[str, deque] = {}

    def read_memory(self, session_id: str, max_turns: int) -> list[dict]:
        return list(self._store.get(session_id, []))[-max_turns:]

    def write_memory(self, session_id: str, turn: dict) -> None:
        if session_id not in self._store:
            self._store[session_id] = deque(maxlen=self._max)
        self._store[session_id].append(turn)
```

---

## 3. Persistent implementation

For memory that survives process restarts, back `read_memory` / `write_memory`
with any durable store (Redis, SQLite, a vector database, etc.) and keep the
same `MemoryContract` interface.  Swap one implementation for the other by
changing two lines in the manifest — the agent code is unchanged.

---

## 4. Memory scope

| Scope | Behaviour | How |
|-------|-----------|-----|
| `session` | Memory lives for one `run-agent` invocation | In-process store |
| `persistent` | Memory persists across restarts | Durable backend (Redis, DB, …) |
| `global` | Shared across agents in a MAS | Durable backend with shared `session_id` |

---

## Summary

- Implement `MemoryContract` to give the runtime a place to store and recall turns.
- Both in-memory and persistent backends use the same interface — swap by
  changing the manifest.

---

## See also

- [contracts-reference.md](../contracts-reference.md) — full contract catalogue
- [06 — Write a custom plugin](06-custom-plugin.md) — full plugin authoring guide

## Next steps

→ **[04 — Design patterns](04-design-patterns.md)** — activate CoT / ReAct via overlays
