# State and Context Contracts

This document covers durable session state, in-flight execution state,
multi-agent shared coordination state, and prompt-context assembly.

## SessionContract

`SessionContract` stores durable conversation state for a contact or channel.

### SessionContract purpose

- load and save durable conversation history
- maintain per-session metadata
- keep conversational state external to the worker process

### SessionContract primary methods and parameters

| Method | Parameters | Notes |
| --- | --- | --- |
| `load_session(session_id, contact_id=None, source="unknown")` | session ID, optional contact and source | Creates session if absent |
| `save_session(state)` | `SessionState` | Persists updated state |
| `delete_session(session_id)` | session ID | Removes session |
| `list_sessions(contact_id=None, source=None, active_only=False)` | optional filters | Returns session summaries |

### SessionContract core data shape

`SessionState` contains:

- `session_id`
- `contact_id`
- `source`
- `history`
- `metadata`
- `created_at`
- `updated_at`
- `active`

### SessionContract example

```python
from mas.runtime.contracts import InMemorySessionStore

sessions = InMemorySessionStore()
state = sessions.load_session("cli:demo", contact_id="user:alice", source="cli")
state.append_turn("user", "Summarize the deployment plan.")
sessions.save_session(state)
```

## ExecutionSessionContract

`ExecutionSessionContract` stores durable checkpoints for in-flight run state.

### ExecutionSessionContract purpose

- persist run-level execution state
- recover after crash or restart
- separate execution checkpoints from conversational history

### ExecutionSessionContract primary methods and parameters

| Method | Parameters | Notes |
| --- | --- | --- |
| `checkpoint(session)` | `ExecutionSession` | Save durable checkpoint |
| `load_execution(session_id, run_id)` | session ID, run ID | Restore exact run |
| `latest_execution(session_id)` | session ID | Restore latest run for that session |
| `delete_execution(session_id, run_id)` | session ID, run ID | Remove checkpoint |
| `list_executions(session_id)` | session ID | Lightweight checkpoint metadata |

### ExecutionSessionContract runtime hooks

- `on_pre_checkpoint`
- `on_post_checkpoint`
- `on_pre_restore`
- `on_post_restore`

### ExecutionSessionContract example

```python
from mas.runtime.contracts import InMemoryExecutionStore

execution_store = InMemoryExecutionStore()
# execution_store.checkpoint(execution_session)
# restored = execution_store.load_execution(session_id="cli:demo", run_id="run-001")
```

## SharedContextContract

`SharedContextContract` is the multi-agent coordination surface.

### SharedContextContract purpose

- expose shared key-value state
- support distributed locks
- support watch and notification patterns

### SharedContextContract primary methods and parameters

| Method | Parameters | Notes |
| --- | --- | --- |
| `get(key, default=None)` | key, default | Async read |
| `set(key, value, ttl=None)` | key, JSON-like value, optional TTL | Async write |
| `delete(key)` | key | Remove state |
| `watch(key, callback)` | key, callback | Subscribe to changes |
| `unwatch(watch_id)` | watch ID | Remove watch |
| `acquire_lock(key, timeout=None)` | key, timeout | Distributed lock acquisition |
| `release_lock(key)` | key | Release lock |
| `list_keys(prefix=None)` | optional prefix | Enumerate keys |

### SharedContextContract example

```python
import asyncio
from mas.runtime.contracts import LocalSharedContext


async def demo():
    shared = LocalSharedContext()
    await shared.set("incident:123:owner", "agent-sre")
    owner = await shared.get("incident:123:owner")
    return owner


asyncio.run(demo())
```

## ContextContract

`ContextContract` contributes typed context sections into prompt assembly.

### ContextContract purpose

- decouple prompt contribution from prompt assembly
- keep context typed and ordered
- avoid ad hoc `messages[]` mutations across many plugins

### ContextContract primary methods and parameters

| Method | Parameters | Notes |
| --- | --- | --- |
| `collect_context()` | none | Returns a list of `ContextPart` objects |
| `on_collect_context()` | none | Hook-facing wrapper |

### ContextContract core data shape

`ContextPart` includes:

- `content`
- `placement`
- `priority`
- `source`
- `section_id`
- `role`
- `token_estimate`
- `pinned`
- `expires_after_turns`
- `metadata`

### ContextContract example

```python
from mas.runtime.contracts import ContextContract, ContextPart, ContextPlacement


class OntologyContext(ContextContract):
    def collect_context(self):
        return [
            ContextPart.system(
                content="Use the workspace ontology names exactly as declared.",
                source="ontology",
                placement=ContextPlacement.SYSTEM_ONTOLOGY,
                section_id="ontology/core",
                pinned=True,
            )
        ]
```

## ContextManagerContract

`ContextManagerContract` manages historical conversation trimming or summarization.

### ContextManagerContract purpose

- trim past user and assistant turns
- summarize older conversation blocks
- preserve a bounded history window before the next LLM call

### ContextManagerContract in the runtime

`ContextManagerContract` is intentionally narrow.

It owns only **conversation-history management** for prior user and assistant
turns. It does **not**:

- assemble the final prompt
- inject tools, skills, ontology, or memory sections
- manage the current live user message
- decide when compaction is globally triggered across the runtime

That split is important:

- `ContextContract` contributes typed prompt sections
- `ContextManagerContract` trims or compresses prior conversation turns

### ContextManagerContract interface semantics

The contract has a single method:

```python
manage_history(past, budget_tokens) -> List[Dict[str, Any]]
```

with these semantics:

- `past` contains only historical user and assistant turns
- `past` is chronological
- the current user turn is not included
- the return value must stay in message-list form rather than inventing a new
    opaque type

This makes the contract easy to reason about and keeps it composable with the
context assembler.

### ContextManagerContract primary method and parameters

| Method | Parameters | Notes |
| --- | --- | --- |
| `manage_history(past, budget_tokens)` | chronological past turns, token hint | Returns shortened or compressed history |
| `describe_transform()` | none | Optional — returns a `ContextTransform` describing what was removed, for observability and governance audit |

### ContextManagerContract example

```python
from mas.runtime.contracts.context_manager_contract import ContextManagerContract


class LastTenMessages(ContextManagerContract):
    def manage_history(self, past, budget_tokens):
        return past[-10:]
```

### What should not be added to ContextManagerContract

The contract should stay small. In particular, avoid pushing all of the
following into it:

- session branching semantics
- artifact management
- replay logs
- global compaction triggers and policies
- tool and memory injection logic

If rich product-grade compaction is needed, that is a better fit for a future
dedicated `CompactionContract` than for a bloated context manager.

## Choosing the right state boundary

| Need | Use |
| --- | --- |
| Keep a conversation durable across requests | `SessionContract` |
| Resume an interrupted run | `ExecutionSessionContract` |
| Share locks or coordination state across agents | `SharedContextContract` |
| Inject structured prompt sections | `ContextContract` |
| Trim past dialogue before a model call | `ContextManagerContract` |
