# 03 — Memory

Give your agent short-term session memory and optional long-term persistence.

> **Prerequisites:** Complete [01 — Hello agent](01-hello-agent.md).

---

## What you will learn

- `MemoryPlugin` — in-memory conversation history
- `RedisMemoryPlugin` — persistent memory across sessions
- How to control memory scope (session vs. global)

---

## 1. Short-term memory with MemoryPlugin

Add to `agent.yaml`:

```yaml
spec:
  plugins:
    - name: memory
      module_path: mas.runtime.plugins.memory.memory_plugin
      class_name: MemoryPlugin
      config:
        max_turns: 20          # keep last 20 exchanges in context
        scope: session         # scoped to one conversation turn
```

Run a multi-turn conversation:

```bash
# The agent remembers previous turns within the same session
mas-runtime run-agent agent.yaml --flavour flavours/local.yaml
> Hello, my name is Alice.
> What is my name?       # ← the agent answers "Alice"
```

---

## 2. Persistent memory with RedisMemoryPlugin

Requires a running Redis instance:

```bash
docker run -d -p 6379:6379 redis:7-alpine
```

Manifest:

```yaml
spec:
  plugins:
    - name: memory
      module_path: mas.runtime.plugins.redis_memory_plugin
      class_name: RedisMemoryPlugin
      config:
        redis_url_env: REDIS_URL   # e.g. redis://localhost:6379
        session_id: "alice-001"    # stable identifier → memory persists
        max_turns: 100
```

Now memory survives process restarts.  The `session_id` binds the memory to a
user or conversation thread.

---

## 3. Memory scope

| Scope | Behaviour | Plugin |
|-------|-----------|--------|
| `session` | Memory lives for one `run-agent` invocation | `MemoryPlugin` |
| `persistent` | Memory persists across restarts | `RedisMemoryPlugin` |
| `global` | Shared across agents in a MAS | `RedisMemoryPlugin` with shared `session_id` |

---

## Summary

- `MemoryPlugin` inserts previous turns as context before each LLM call.
- `RedisMemoryPlugin` offloads storage to Redis so memory survives crashes.
- Both plugins implement the same interface — swap one for the other by
  changing two lines in the manifest.

---

## Next steps

→ **[04 — Design patterns](04-design-patterns.md)** — activate CoT / ReAct via overlays
