# Memory & Context — Architecture Reference

> **Audience**: developers extending the MAS Framework memory / context pipeline.
> **Scope**: everything from persistence → retrieval → prompt assembly → LLM call.

---

## 1  Overview

The memory & context system decomposes into **three layers**:

```
┌──────────────────────────────────────────────────────────────┐
│  L1: SDK Primitives  (plugins/memory/)                       │
│  - Persistence, Workspace, Summarizers, Compactors,          │
│    Retrievers, Citations, FileWatcher, Overflow, QMD         │
├──────────────────────────────────────────────────────────────┤
│  L2: Facade Plugins  (plugins/memory_*.py)                   │
│  - FileSessionStore, SemanticMemoryPlugin,                   │
│    ChunkedCompactionStrategy, MemoryEnginePlugin             │
├──────────────────────────────────────────────────────────────┤
│  L3: Context Assembly  (plugins/context_assembler.py)        │
│  - ContextAssemblerPlugin, RoleInstructionsProvider,         │
│    WorkspaceContextProvider, MemoryContextPlugin             │
└──────────────────────────────────────────────────────────────┘
```

Data flows **upward**: primitives are composed by facades, which contribute
`ContextPart` objects collected by the assembler.

---

## 2  SDK Primitives (`plugins/memory/`)

Nine orthogonal axes, each independently swappable:

### 2.1  Persistence ([_persistence.py](../../../src/mas/runtime/plugins/memory/_persistence.py))

**ABC**: `PersistenceBackend` — key/value store (keys = slash-separated logical paths).

| Implementation  | Tag   | Description |
|----------------|-------|-------------|
| `FileBackend`  | —     | Filesystem (thread-safe per-key locks) |
| `InMemoryBackend` | — | Dict-based (tests, mas-lab) |

### 2.2  Workspace ([_workspace.py](../../../src/mas/runtime/plugins/memory/_workspace.py))

**ABC**: `Workspace` — path layout + MEMORY.md lifecycle.

| Implementation    | Description |
|------------------|-------------|
| `FileWorkspace`  | OpenClaw layout (`agents/{id}/sessions/...`) |
| `InMemoryWorkspace` | Same keys, backed by InMemoryBackend |
| `RunWorkspace`   | **Auto-creating** workspace under `~/.mas/runs/{agent_id}/` |

**RunWorkspace layout**:

```
~/.mas/runs/{agent_id}/
├── sessions/
│   ├── {session_id}/messages.json
│   └── sessions.json
├── IDENTITY.md          ← loaded by WorkspaceContextProvider
├── AGENTS.md            ← loaded by WorkspaceContextProvider
├── MEMORY.md            ← loaded by WorkspaceContextProvider
└── memory/
    └── *.md             ← additional memory files
```

**Workspace prompt files** (convention):

| File | Purpose | Context placement |
|------|---------|------------------|
| `IDENTITY.md` | Agent identity / role prompt | `SYSTEM_HEADER` (priority 5, pinned) |
| `AGENTS.md` | Sub-agent directory | `SYSTEM_AGENTS` (priority 25) |
| `MEMORY.md` | Persistent agent notes | `SYSTEM_MEMORY` (priority 95) |
| `memory/*.md` | Additional memory files | `SYSTEM_MEMORY` (priority 96) |

### 2.3  Summarizers ([_summarizers.py](../../../src/mas/runtime/plugins/memory/_summarizers.py))

**ABC**: `Summarizer` — condense text (single chunk or merge multiple).

| Implementation | Tag | Description |
|---------------|-----|-------------|
| `PlaceholderSummarizer` | `placeholder-v1` | Truncation (no LLM) |
| `OpenClawV1Summarizer` | `openclaw-v1` | Delegates to LLM callable |

### 2.4  Compactors ([_compactors.py](../../../src/mas/runtime/plugins/memory/_compactors.py))

**ABC**: `Compactor` — compact conversation history within a token budget.

| Implementation | Tag | Algorithm |
|---------------|-----|-----------|
| `ChunkedCompactorOpenClawV1` | `openclaw-v1` | Split → chunk → summarize → merge |

**Key constants** (from OpenClaw `compaction.ts`):

- `BASE_CHUNK_RATIO = 0.4` — fraction kept verbatim
- `MIN_CHUNK_RATIO = 0.15`
- `SAFETY_MARGIN = 1.2`
- `DEFAULT_RESERVE_TOKENS_FLOOR = 20000`

### 2.5  Retrievers ([_retrievers.py](../../../src/mas/runtime/plugins/memory/_retrievers.py))

**ABC**: `Retriever` — search + rank chunks in a sqlite3 connection.

| Implementation | Tag | Description |
|---------------|-----|-------------|
| `FTSRetriever` | `fts-v1` | SQLite FTS5 only (no embeddings) |
| `HybridRetrieverOpenClawV1` | `openclaw-v1` | Vector + FTS with MMR + temporal decay |
| `QMDRetriever` | `qmd-v1` | External `qmd` binary (subprocess) |

### 2.6  Citations ([_citations.py](../../../src/mas/runtime/plugins/memory/_citations.py))

**ABC**: `CitationFormatter` — format search results with/without source citations.

| Implementation | Mode | Behavior |
|---------------|------|----------|
| `NoCitationsFormatter` | `off` | Strip source info |
| `FullCitationsFormatter` | `on` | Always include `Source: path (score: N.NN)` |
| `AutoCitationsFormatter` | `auto` | Include when useful (multiple sources or high score) |

**Factory**: `create_citation_formatter(mode) → CitationFormatter`

### 2.7  File Watcher + Sync ([_file_watcher.py](../../../src/mas/runtime/plugins/memory/_file_watcher.py))

**`SyncPolicy`** — declarative triggers for re-indexing:

- `on_session_start` (default: True)
- `on_search` (default: False)
- `interval_s` (default: 300 = 5 min)
- `delta_messages` (default: 50)
- `delta_bytes` (default: 100KB)
- `post_compaction_force` (default: True)
- `on_file_change` (default: True)
- `debounce_ms` (default: 1500)

**`SyncTrigger`** — evaluates policy against `SyncState`.
**`FileWatcher`** — polling-based content hash change detector.

### 2.8  Overflow + Retry ([_overflow.py](../../../src/mas/runtime/plugins/memory/_overflow.py))

**`CompactionRetryPolicy`** — retry LLM calls after overflow-triggered compaction.

Algorithm (mirrors OpenClaw `waitForCompactionRetryWithAggregateTimeout`):

1. Detect overflow error (`context window exceeded`, `request_too_large`, etc.)
2. Snapshot messages
3. Compact with reduced budget (`budget * 0.7 - overhead`)
4. Retry LLM call
5. If max retries or timeout: restore snapshot, re-raise

**Constants**: `SUMMARIZATION_OVERHEAD_TOKENS = 4096`, `DEFAULT_MAX_RETRIES = 2`

### 2.9  QMD Backend ([_qmd_backend.py](../../../src/mas/runtime/plugins/memory/_qmd_backend.py))

**`QMDRetriever`** — subprocess-based search via `qmd search --json`.
Falls back to empty results if the `qmd` binary is not found.

---

## 3  Facade Plugins

### 3.1  FileSessionStore ([memory_session_store.py](../../../src/mas/runtime/plugins/memory/memory_session_store.py))

Composes `Workspace + PersistenceBackend` for session persistence.

- `load_session(agent_id, session_id) → SessionRecord`
- `save_session(record)`
- `_repair_messages()` — validates/repairs corrupt session files
- Implements `MemoryContract` (read_memory, write_memory)
- Hooks: `on_pre_execution` (load), `on_post_execution` (save)

### 3.2  SemanticMemoryPlugin ([memory_semantic.py](../../../src/mas/runtime/plugins/memory/memory_semantic.py))

SQLite-backed semantic memory with hybrid search.

- Composes a `Retriever` (FTS or Hybrid)
- Owns schema initialization (documents, chunks, chunks_fts tables)
- `index_document(source, content, metadata)` → chunk + embed + store
- `search(query, max_results, min_score, sources)` → scored results
- **Citations**: accepts `citations_mode` (`auto`/`on`/`off`)
- Implements `ContextContract` (`collect_context()` → SYSTEM_MEMORY)
- Implements `MemoryContract` (read_memory, write_memory)

### 3.3  ChunkedCompactionStrategy ([memory_compaction.py](../../../src/mas/runtime/plugins/memory/memory_compaction.py))

Composes `ChunkedCompactorOpenClawV1 + OpenClawV1Summarizer`.
Implements `ContextManagerContract.manage_history()`.

### 3.4  MemoryEnginePlugin ([memory_engine.py](../../../src/mas/runtime/plugins/memory/memory_engine.py))

Lifecycle coordinator — wires session store, semantic memory, compaction.

Hooks:

- `on_pre_execution` → bootstrap (load session, sync check)
- `on_post_llm_call` → ingest (append messages, track sync counters)
- `on_post_execution` → maintain (persist, periodic sync check)

New subsystems:

- **Sync**: `SyncTrigger` + `FileWatcher` for automatic re-indexing
- **Overflow**: `CompactionRetryPolicy` for retry-on-overflow

---

## 4  Context Assembly Pipeline

### 4.1  Architecture

```
┌─────────────────┐   collect_context()   ┌──────────────────────┐
│ RoleInstructions │ ──────────────────▶  │                      │
│ Provider         │                      │  ContextAssembler    │
├─────────────────┤                      │  Plugin              │
│ WorkspaceContext │ ──────────────────▶  │                      │
│ Provider         │                      │  1. Conversation     │
├─────────────────┤                      │     strategy         │
│ SemanticMemory   │ ──────────────────▶  │  2. Collect all      │
│ Plugin           │                      │     ContextParts     │
├─────────────────┤                      │  3. Sort + budget    │
│ MemoryContext    │ ──────────────────▶  │  4. Inject into      │
│ Plugin           │                      │     messages[]       │
├─────────────────┤                      │                      │
│ SkillPlugin      │ ──────────────────▶  └──────────────────────┘
│ AgentToolProvider│ ──────────────────▶           │
│ ...              │                      messages[] → LLM
└─────────────────┘
```

### 4.2  Placement Ordering

All system-placement parts are sorted by band, then by priority:

| Band | Placement | Priority Range | Typical Source |
|------|-----------|---------------|----------------|
| 1 | `SYSTEM_HEADER` | 0–9 | Role instructions, IDENTITY.md |
| 2 | `SYSTEM_PATTERN` | 10–19 | Design pattern (CoT, ReAct) |
| 3 | `SYSTEM_AGENTS` | 20–29 | Sub-agent directory, AGENTS.md |
| 4 | `SYSTEM_TOOLS` | 30–39 | Tool list |
| 5 | `SYSTEM_SKILLS` | 40–49 | Skills summary |
| 6 | `SYSTEM_ONTOLOGY` | 50–59 | Vocabulary hints |
| 7 | `SYSTEM_BODY` | 60–99 | General system content |
| 8 | `SYSTEM_MEMORY` | 100+ | Memory recall, MEMORY.md |

### 4.3  Prompt Loading

Three sources of system prompt, resolved in order:

1. **Manifest inline** (`spec.role.instructions`) — fastest, no I/O
2. **Legacy inline** (`spec.system_prompt`) — deprecated
3. **External ref** (`spec.role.instructions_ref`) — file / bundle://

Resolution flow:

```
agent.yaml → ManifestPromptProvider.fetch_prompt()
                        ↓
           RoleInstructionsProvider.collect_context()
                        ↓
              ContextPart(SYSTEM_HEADER, priority=0, pinned=True)
                        ↓
           ContextAssemblerPlugin assembles into messages[0]
```

### 4.4  Workspace Prompt Files

Loaded by `WorkspaceContextProvider` from the agent's run workspace:

```
RunWorkspace(~/.mas/runs)
  └── my-agent/
      ├── IDENTITY.md  → ContextPart(SYSTEM_HEADER, priority=5, pinned)
      ├── AGENTS.md    → ContextPart(SYSTEM_AGENTS, priority=25)
      ├── MEMORY.md    → ContextPart(SYSTEM_MEMORY, priority=95)
      └── memory/
          └── notes.md → ContextPart(SYSTEM_MEMORY, priority=96)
```

### 4.5  Conversation History Strategies

Applied to past turns before context injection:

| Strategy | Description |
|----------|-------------|
| `StackConversation(max_messages)` | Keep last N messages (default: unbounded) |
| `SlidingWindowConversation(max_turns)` | Keep last N exchange pairs |
| `SummarizingConversation(threshold, keep_turns, fn)` | Compress old turns via LLM |
| `ChunkedCompactionStrategy` | OpenClaw multi-chunk compaction |

### 4.6  Budget Management

`MaxTokenStrategy` evicts non-pinned context parts when total tokens exceed budget:

- Evicts from lowest priority first (high numbers first)
- Pinned parts are never evicted
- Logs warnings when pinned parts alone exceed budget

---

## 5  Memory Search Tools

Two `ToolContract` implementations for agent self-service memory access:

### 5.1  MemorySearchTool

```yaml
name: memory_search
parameters:
  query: string (required)
  max_results: integer (default: 6)
  sources: array of string (optional filter)
```

Returns scored snippets with optional citations (controlled by `CitationFormatter`).

### 5.2  MemoryGetTool

```yaml
name: memory_get
parameters:
  key: string (required)
```

Reads a specific document/memory file by key.

---

## 6  Manifest Schema (`spec.memory`)

### 6.1  Core

```yaml
spec:
  memory:
    enabled: true              # Master switch
    types: []                  # Memory layers (session, episodic, semantic, ...)
    compaction:                # Conversation compaction
      strategy: keep_recent
      reserve_tokens: 20000
      keep_recent_ratio: 0.4
    persistence:               # Session persistence
      backend: none
      path: ""
      auto_save: true
      auto_load: true
    search:                    # Semantic retrieval
      enabled: false
      max_results: 6
      min_score: 0.35
      chunking: { tokens: 400, overlap: 80 }
      hybrid: { enabled: true, vector_weight: 0.7, text_weight: 0.3 }
      cache: { enabled: true, max_entries: 128 }
```

### 6.2  Citations

```yaml
    citations:
      mode: auto               # auto | on | off
      max_snippet_chars: 700
```

### 6.3  Sync

```yaml
    sync:
      on_session_start: true
      on_search: false
      interval_seconds: 300
      delta_messages: 50
      delta_bytes: 100000
      post_compaction_force: true
      file_watch:
        enabled: true
        patterns: ["MEMORY.md", "memory/*.md"]
        debounce_ms: 1500
```

### 6.4  Overflow Retry

```yaml
    overflow_retry:
      enabled: false
      max_retries: 2
      aggregate_timeout_seconds: 60.0
      budget_reduction_factor: 0.7
```

### 6.5  QMD Backend

```yaml
    qmd:
      enabled: false
      binary_path: ""
      index_path: ""
      search_mode: search
      max_snippet_chars: 700
      timeout_seconds: 4.0
```

---

## 7  Prompt Loading (`spec.role`)

```yaml
spec:
  role:
    description: "Routing one-liner for orchestrator LLMs"
    instructions: |
      You are a helpful assistant...
    # OR (mutually exclusive):
    instructions_ref: "./prompts/broker.md"
    examples:
      - prompt: "What is 2+2?"
        response: "4"
      - ref: "./examples/qa.yaml"
```

**Resolution chain**:

1. `instructions` (inline) → `ManifestPromptProvider`
2. `system_prompt` (legacy) → `ManifestPromptProvider`
3. `instructions_ref` → file / bundle → `ManifestPromptProvider`
4. → `RoleInstructionsProvider` → `ContextPart(SYSTEM_HEADER, priority=0)`

---

## 8  Data Types

### SessionRecord

```python
SessionRecord(session_id, agent_id)
  .messages: List[Dict]    # {"role": str, "content": str, "ts": float}
  .metadata: Dict
  .compaction_count: int
  ._dirty: bool
  .append(msg)
  .to_dict()
```

### MemoryEntry

```python
MemoryEntry(id, source, text, score=0.0, metadata={}, chunk_info=None)
```

### MemoryFile

```python
MemoryFile(path, content="", metadata={}, updated_at=time.time())
```

### ContextPart

```python
ContextPart(
    content,
    placement=SYSTEM_BODY,
    priority=60,
    source="unknown",
    section_id="",
    role="",
    token_estimate=None,   # auto-computed from len(content)//4
    pinned=False,
    expires_after_turns=None,
    metadata={},
    provenance=None,
)
```

---

## 9  Test Coverage

| Test File | Count | Scope |
|-----------|-------|-------|
| [test_memory_openclaw.py](../../../tests/test_memory_openclaw.py) | 32 | Original OpenClaw equivalence (backward compat) |
| [test_memory_building_blocks.py](../../../tests/test_memory_building_blocks.py) | 27 | SDK primitives (persistence, workspace, summarizer, compactor, retriever) |
| [test_memory_new_features.py](../../../tests/test_memory_new_features.py) | 57 | Citations, file watcher, overflow, QMD, tools, integration |
| [test_context_workspace.py](../../../tests/test_context_workspace.py) | — | RunWorkspace, RoleInstructions, WorkspaceContext (this session) |

---

## 10  OpenClaw Equivalence Map

| OpenClaw Concept | MAS Framework Equivalent |
|-----------------|-------------------------|
| `ContextEngine.bootstrap()` | `MemoryEnginePlugin.on_pre_execution` |
| `ContextEngine.ingest()` | `MemoryEnginePlugin.on_post_llm_call` |
| `ContextEngine.assemble()` | `ContextAssemblerPlugin.on_pre_llm_call` |
| `ContextEngine.compact()` | `ChunkedCompactionStrategy.manage_history` |
| `ContextEngine.maintain()` | `MemoryEnginePlugin.on_post_execution` |
| `compaction.ts` | [_compactors.py](../../../src/mas/runtime/plugins/memory/_compactors.py) → `ChunkedCompactorOpenClawV1` |
| `memory-search.ts` | [_retrievers.py](../../../src/mas/runtime/plugins/memory/_retrievers.py) → `HybridRetrieverOpenClawV1` |
| `MemoryCitationsMode` | [_citations.py](../../../src/mas/runtime/plugins/memory/_citations.py) → `CitationFormatter` |
| `sync.files.watch` | [_file_watcher.py](../../../src/mas/runtime/plugins/memory/_file_watcher.py) → `FileWatcher + SyncPolicy` |
| `waitForCompactionRetry...` | [_overflow.py](../../../src/mas/runtime/plugins/memory/_overflow.py) → `CompactionRetryPolicy` |
| `MemoryQmdConfig` | [_qmd_backend.py](../../../src/mas/runtime/plugins/memory/_qmd_backend.py) → `QMDRetriever` |
| `IDENTITY.md` | `WorkspaceContextProvider` → IDENTITY.md |
| `AGENTS.md` | `WorkspaceContextProvider` → AGENTS.md |
| `MEMORY.md` | `WorkspaceContextProvider` → MEMORY.md |
| `memory_search` tool | [tools/memory_search_tool.py](../../../src/mas/runtime/tools/memory_search_tool.py) → `MemorySearchTool` |
