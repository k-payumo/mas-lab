"""memory — Orthogonal building blocks for agent memory.

Architecture
------------
Five orthogonal axes, each independently swappable:

1. **Persistence** (``_persistence``):  HOW data is stored
   - ``PersistenceBackend`` ABC → ``FileBackend``, ``InMemoryBackend``

2. **Workspace** (``_workspace``):  WHERE data lives (path layout, MEMORY.md)
   - ``Workspace`` ABC → ``FileWorkspace``, ``InMemoryWorkspace``

3. **Summarizers** (``_summarizers``):  HOW text is condensed
   - ``Summarizer`` ABC → ``PlaceholderSummarizer``

4. **Compactors** (``_compactors``):  HOW conversation history is compacted
   - ``Compactor`` ABC

5. **Retrievers** (``_retrievers``):  HOW chunks are searched and ranked
   - ``Retriever`` ABC → ``FTSRetriever``

6. **Citations** (``_citations``):  HOW results are presented
   - ``CitationFormatter`` ABC → ``NoCitationsFormatter``, ``FullCitationsFormatter``, ``AutoCitationsFormatter``

7. **File Watcher + Sync** (``_file_watcher``):  WHEN to re-index
   - ``SyncPolicy`` (declarative), ``SyncTrigger`` (evaluator), ``FileWatcher`` (detector)

8. **Overflow + Retry** (``_overflow``):  HOW to handle context overflow
   - ``CompactionRetryPolicy`` (retry-with-compaction), ``is_overflow_error`` (detector)

OpenClaw-specific implementations (``openclaw-v1`` tagged) live in
``mas.library.openclaw``.  For advanced integrations (Mem0, Letta/MemGPT),
install ``mas-library-memory``.
"""

# --- Types ---
# --- Citations ---
from ._citations import (
    DEFAULT_CITATIONS_MODE,
    DEFAULT_MAX_SNIPPET_CHARS,
    AutoCitationsFormatter,
    CitationFormatter,
    FullCitationsFormatter,
    NoCitationsFormatter,
    create_citation_formatter,
)

# --- Compactors ---
from ._compactors import (
    BASE_CHUNK_RATIO,
    DEFAULT_RESERVE_TOKENS_FLOOR,
    DEFAULT_SUMMARY_INSTRUCTIONS,
    IDENTIFIER_PRESERVATION_INSTRUCTIONS,
    MIN_CHUNK_RATIO,
    SAFETY_MARGIN,
    CompactionMetadata,
    Compactor,
)

# --- File Watcher + Sync ---
from ._file_watcher import (
    DEFAULT_DEBOUNCE_MS,
    DEFAULT_DELTA_BYTES,
    DEFAULT_DELTA_MESSAGES,
    DEFAULT_POST_COMPACTION_FORCE,
    DEFAULT_SYNC_INTERVAL_S,
    DEFAULT_WATCH_PATTERNS,
    FileWatcher,
    SyncPolicy,
    SyncState,
    SyncTrigger,
)

# --- Overflow + Retry ---
from ._overflow import (
    DEFAULT_AGGREGATE_TIMEOUT_S,
    DEFAULT_MAX_RETRIES,
    OVERFLOW_ERROR_PATTERNS,
    SUMMARIZATION_OVERHEAD_TOKENS,
    CompactionRetryPolicy,
    OverflowEvent,
    is_overflow_error,
)

# --- Persistence backends ---
from ._persistence import FileBackend, InMemoryBackend, PersistenceBackend

# --- Retrievers ---
from ._retrievers import (
    DEFAULT_CHUNK_OVERLAP,
    DEFAULT_CHUNK_TOKENS,
    DEFAULT_HYBRID_TEXT_WEIGHT,
    DEFAULT_HYBRID_VECTOR_WEIGHT,
    DEFAULT_MAX_RESULTS,
    DEFAULT_MIN_SCORE,
    DEFAULT_MMR_LAMBDA,
    DEFAULT_TEMPORAL_DECAY_HALF_LIFE_DAYS,
    FTSRetriever,
    Retriever,
)

# --- Summarizers ---
from ._summarizers import PlaceholderSummarizer, Summarizer
from ._types import MemoryEntry, MemoryFile, SessionEventType, SessionRecord

# --- Workspace ---
from ._workspace import WORKSPACE_PROMPT_FILES, FileWorkspace, InMemoryWorkspace, RunWorkspace, Workspace
from .memory_context_plugin import MemoryContextPlugin

# --- Consolidated plugin modules ---
from .memory_plugin import Memory, MemoryBlock, MemoryPlugin
from .memory_provider_plugin import MemoryProviderPlugin

__all__ = [
    # Types
    "SessionRecord", "MemoryEntry", "MemoryFile",
    # Persistence
    "PersistenceBackend", "FileBackend", "InMemoryBackend",
    # Workspace
    "Workspace", "FileWorkspace", "InMemoryWorkspace", "RunWorkspace", "WORKSPACE_PROMPT_FILES",
    # Summarizers
    "Summarizer", "PlaceholderSummarizer",
    # Compactors
    "Compactor", "CompactionMetadata",
    # Retrievers
    "Retriever", "FTSRetriever",
    # Citations
    "CitationFormatter", "NoCitationsFormatter", "FullCitationsFormatter", "AutoCitationsFormatter", "create_citation_formatter",
    # File Watcher + Sync
    "SyncPolicy", "SyncState", "SyncTrigger", "FileWatcher",
    # Overflow + Retry
    "CompactionRetryPolicy", "OverflowEvent", "is_overflow_error",
    # Plugins
    "MemoryPlugin", "Memory", "MemoryBlock",
    "MemoryContextPlugin", "MemoryProviderPlugin",
]
