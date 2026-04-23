"""Resource Emulation Plugin — L1 infrastructure emulation modes.

Implements the seven resource emulation modes declared in the MAS-Lab
emulation model (§7.2):

    live       — real remote call (default, no-op in this plugin)
    mock       — canned in-process response (deterministic, zero latency)
    replay     — playback from a prior recorded trace
    stub       — minimal interface-satisfying implementation
    snapshot   — state restored from a checkpoint before each run
    seeded     — initialised from a fixture then evolves freely
    ephemeral  — in-memory, discarded after each run

Each resource class (llm, tools, memory, embeddings, state) can be set
independently.  The plugin hooks into the appropriate hook points and
intercepts/replaces calls based on the declared mode.

LLM cache (replay + recording)
──────────────────────────────
When ``llm="replay"`` the plugin serves responses from a prior trace
(events.jsonl or cache directory).  When ``cache_root`` is set, the
plugin also records live LLM responses to disk (on_post_llm_call),
making every run reproducible and free on replay.  This subsumes the
old ``LLMCachePlugin`` entirely.

Cache layout::

    <cache_root>/calls/<sha256>.json

Each cache entry is an immutable JSON file::

    {"key": "<sha256>", "model": "…", "created_at": "…",
     "response": {"content": "…", "usage": {…}}}

Integration with the benchmark pipeline
─────────────────────────────────────────
The benchmark runner constructs this plugin from the experiment's
``EmulationSpec.infra`` and registers it on every agent before execution::

    from mas.runtime.plugins.resource_emulation_plugin import ResourceEmulationPlugin

    emul = ResourceEmulationPlugin(
        llm="mock",
        tools="stub",
        memory="snapshot",
        memory_snapshot_path=Path("fixtures/memory_snapshot.json"),
    )
    agent.register_plugin(emul, name="resource_emulation", priority=2)

    # Or for cache recording (replaces old LLMCachePlugin):
    emul = ResourceEmulationPlugin(llm="live", cache_root=Path("~/.mas-cache/app"))

The plugin is a TypeD (Transformation) plugin — it runs in the
TRANSFORMATION phase (after security, before observability) and
transforms payloads by replacing live resource calls with emulated ones.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import random
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from mas.runtime.plugins.core_plugins import TypeDPlugin

logger = logging.getLogger(__name__)

# Valid modes per resource class
VALID_LLM_MODES = {"live", "mock", "replay"}
VALID_TOOL_MODES = {"live", "mock", "stub"}
VALID_MEMORY_MODES = {"live", "mock", "snapshot", "seeded", "ephemeral"}
VALID_EMBEDDING_MODES = {"live", "mock", "replay"}
VALID_STATE_MODES = {"live", "snapshot", "seeded", "ephemeral", "mock"}


class ResourceEmulationPlugin(TypeDPlugin):
    """L1 infrastructure emulation — replaces live resources with controlled alternatives.

    Priority 2: fires early in the TRANSFORMATION phase so downstream plugins
    (design patterns, MITM) operate on deterministic data when infra is mocked.
    """

    plugin_id = "labs:resource_emulation@v1"
    implements = ["model_access", "tool", "memory"]
    phase = 22  # early TRANSFORMATION, after cache (priority=1)

    def __init__(
        self,
        *,
        llm: str = "live",
        tools: str = "live",
        memory: str = "live",
        embeddings: str = "live",
        state: str = "live",
        # Mock configuration
        mock_llm_responses: Optional[Dict[str, str]] = None,
        mock_tool_responses: Optional[Dict[str, Any]] = None,
        mock_memory_results: Optional[List[Dict[str, Any]]] = None,
        mock_embedding_dim: int = 1536,
        # Replay configuration
        replay_trace_path: Optional[Path] = None,
        # Snapshot / seeded configuration
        memory_snapshot_path: Optional[Path] = None,
        state_snapshot_path: Optional[Path] = None,
        # LLM cache recording — when set, on_post_llm_call saves responses
        # to disk so they can be replayed later.
        cache_root: Optional[Path] = None,
        cache_set: bool = True,
        cache_get: bool = False,
    ) -> None:
        super().__init__()
        # Validate modes
        assert llm in VALID_LLM_MODES, f"Invalid llm mode: {llm}"
        assert tools in VALID_TOOL_MODES, f"Invalid tools mode: {tools}"
        assert memory in VALID_MEMORY_MODES, f"Invalid memory mode: {memory}"
        assert embeddings in VALID_EMBEDDING_MODES, f"Invalid embeddings mode: {embeddings}"
        assert state in VALID_STATE_MODES, f"Invalid state mode: {state}"

        self.llm_mode = llm
        self.tools_mode = tools
        self.memory_mode = memory
        self.embeddings_mode = embeddings
        self.state_mode = state

        # Mock data stores
        self._mock_llm_responses = mock_llm_responses or {}
        self._mock_tool_responses = mock_tool_responses or {}
        self._mock_memory_results = mock_memory_results or []
        self._mock_embedding_dim = mock_embedding_dim

        # Replay index: loaded from a prior trace
        self._replay_trace_path = replay_trace_path
        self._replay_index: Dict[str, Any] = {}  # hash → response
        self._replay_loaded = False

        # Snapshot / seeded paths
        self._memory_snapshot_path = memory_snapshot_path
        self._state_snapshot_path = state_snapshot_path

        # Ephemeral in-memory stores (per-run, discarded on reset)
        self._ephemeral_memory: List[Dict[str, Any]] = []
        self._ephemeral_state: Dict[str, Any] = {}

        # Seeded: loaded once, then mutates freely
        self._seeded_memory_loaded = False

        # LLM cache recording — when set, on_post_llm_call saves responses
        # to disk so they can be replayed later.
        self._cache_root: Optional[Path] = cache_root
        self._cache_set: bool = cache_set
        self._cache_get: bool = cache_get
        self._pending_cache_key: Optional[str] = None
        self._hit_count: int = 0
        self._miss_count: int = 0

    def attach_agent(self, agent: Any) -> None:
        super().attach_agent(agent)
        # Resolve cache root from environment if not explicitly set
        if self._cache_root is None:
            self._cache_root = _resolve_cache_root(
                Path(getattr(agent, "base_dir", "."))
            )
        if self._cache_root is not None:
            self._calls_dir.mkdir(parents=True, exist_ok=True)
        if self._replay_trace_path and not self._replay_loaded:
            self._load_replay_index()
        modes = []
        for resource, mode in [
            ("llm", self.llm_mode), ("tools", self.tools_mode),
            ("memory", self.memory_mode), ("embeddings", self.embeddings_mode),
            ("state", self.state_mode),
        ]:
            if mode != "live":
                modes.append(f"{resource}={mode}")
        if self._cache_root is not None:
            modes.append(f"cache={self._cache_root}")
        if modes:
            logger.info("[resource_emulation] Active modes: %s", ", ".join(str(m) for m in modes))

    @property
    def _calls_dir(self) -> Path:
        assert self._cache_root is not None
        return self._cache_root / "calls"

    # ------------------------------------------------------------------
    # LLM emulation
    # ------------------------------------------------------------------

    def on_pre_llm_call(
        self, data: Optional[Dict[str, Any]] = None, **context: Any
    ) -> Optional[Dict[str, Any]]:
        if data is None:
            return data

        messages = data.get("messages", [])
        model = data.get("model", "")

        # LLM cache check — when cache_root is set and mode is "live",
        # serve from disk cache on hit (subsumes old LLMCachePlugin).
        if self._cache_root is not None and self._cache_get and self.llm_mode == "live" and messages:
            key = _content_hash(model, messages)
            self._pending_cache_key = key if self._cache_set else None
            cached = self._cache_load(key)
            if cached is not None:
                self._hit_count += 1
                logger.debug("[resource_emulation] cache HIT %s model=%r", key[:12], model)
                data["_cached_response"] = cached
                return data
            self._miss_count += 1
            logger.debug("[resource_emulation] cache MISS %s model=%r", key[:12], model)
        elif self._cache_root is not None and self._cache_set and self.llm_mode == "live" and messages:
            # Write-only mode: compute the key for on_post_llm_call to save.
            self._pending_cache_key = _content_hash(model, messages)

        if self.llm_mode == "live":
            return data

        if self.llm_mode == "mock":
            return self._mock_llm(data, messages, model)
        if self.llm_mode == "replay":
            return self._replay_llm(data, messages, model)
        return data

    # ------------------------------------------------------------------
    # Hook: post_llm_call — record LLM response to disk cache
    # ------------------------------------------------------------------

    def on_post_llm_call(
        self, data: Optional[Dict[str, Any]] = None, **context: Any
    ) -> Optional[Dict[str, Any]]:
        """Save the real LLM response to cache on miss (idempotent)."""
        if data is None or self._pending_cache_key is None:
            return data
        if self._cache_root is None or not self._cache_set:
            self._pending_cache_key = None
            return data
        # Don't re-save a cache-hit response
        if "_cached_response" in (context or {}):
            self._pending_cache_key = None
            return data

        content = data.get("content", "")
        usage = data.get("usage", {})
        if not content:
            self._pending_cache_key = None
            return data

        self._cache_save(self._pending_cache_key, content, usage)
        self._pending_cache_key = None
        return data

    def _mock_llm(
        self, data: Dict[str, Any], messages: Any, model: str
    ) -> Dict[str, Any]:
        """Return a canned LLM response — deterministic, zero latency."""
        # Check for model-specific mock response
        response_text = self._mock_llm_responses.get(model)
        if response_text is None:
            # Default: generic mock response
            user_msg = ""
            if messages:
                for m in reversed(messages):
                    if isinstance(m, dict) and m.get("role") == "user":
                        user_msg = m.get("content", "")[:100]
                        break
            response_text = (
                f"[MOCK] This is a deterministic mock response. "
                f"Model: {model}. Input: {user_msg!r}"
            )
        data["_cached_response"] = _make_mock_llm_response(response_text, model)
        return data

    def _replay_llm(
        self, data: Dict[str, Any], messages: Any, model: str
    ) -> Dict[str, Any]:
        """Replay a recorded LLM response from a prior trace."""
        key = _content_hash(model, messages)
        cached = self._replay_index.get(key)
        if cached is not None:
            data["_cached_response"] = cached
            logger.debug("[resource_emulation] replay HIT llm %s", key[:12])
        else:
            logger.warning(
                "[resource_emulation] replay MISS llm %s (no recorded response)", key[:12]
            )
        return data

    # ------------------------------------------------------------------
    # Tool emulation
    # ------------------------------------------------------------------

    def on_pre_tool_call(
        self, data: Optional[Dict[str, Any]] = None, **context: Any
    ) -> Optional[Dict[str, Any]]:
        if data is None or self.tools_mode == "live":
            return data

        tool_name = data.get("tool_name", "") or data.get("name", "")

        if self.tools_mode == "mock":
            return self._mock_tool(data, tool_name)
        if self.tools_mode == "stub":
            return self._stub_tool(data, tool_name)
        return data

    def _mock_tool(
        self, data: Dict[str, Any], tool_name: str
    ) -> Dict[str, Any]:
        """Return a canned tool response — skip real execution."""
        response = self._mock_tool_responses.get(tool_name)
        if response is None:
            response = {"result": f"[MOCK] Tool '{tool_name}' returned synthetic data."}
        data["_emulated_response"] = response
        data["_skip_execution"] = True
        return data

    def _stub_tool(
        self, data: Dict[str, Any], tool_name: str
    ) -> Dict[str, Any]:
        """Stub: satisfy the contract interface with minimal output."""
        data["_emulated_response"] = {"result": ""}
        data["_skip_execution"] = True
        return data

    # ------------------------------------------------------------------
    # Memory emulation
    # ------------------------------------------------------------------

    def on_memory_search(
        self, data: Optional[Dict[str, Any]] = None, **context: Any
    ) -> Optional[Dict[str, Any]]:
        """Intercept memory search based on emulation mode."""
        if data is None or self.memory_mode == "live":
            return data

        if self.memory_mode == "mock":
            data["_emulated_results"] = copy.deepcopy(self._mock_memory_results)
            data["_skip_execution"] = True
            return data

        if self.memory_mode == "ephemeral":
            query = data.get("query", "")
            results = [r for r in self._ephemeral_memory if query.lower() in str(r).lower()]
            data["_emulated_results"] = results
            data["_skip_execution"] = True
            return data

        if self.memory_mode in ("snapshot", "seeded"):
            if not self._seeded_memory_loaded and self._memory_snapshot_path:
                self._load_memory_snapshot()
                self._seeded_memory_loaded = True
            # For snapshot: always serve from the loaded data
            # For seeded: serve from the loaded + accumulated data
            query = data.get("query", "")
            results = [r for r in self._ephemeral_memory if query.lower() in str(r).lower()]
            data["_emulated_results"] = results
            data["_skip_execution"] = True
            return data

        return data

    def on_memory_store(
        self, data: Optional[Dict[str, Any]] = None, **context: Any
    ) -> Optional[Dict[str, Any]]:
        """Intercept memory store based on emulation mode."""
        if data is None or self.memory_mode == "live":
            return data

        if self.memory_mode == "mock":
            data["_skip_execution"] = True
            return data

        if self.memory_mode == "ephemeral":
            self._ephemeral_memory.append(copy.deepcopy(data))
            data["_skip_execution"] = True
            return data

        if self.memory_mode == "snapshot":
            # Snapshot is read-only — discard writes
            data["_skip_execution"] = True
            return data

        if self.memory_mode == "seeded":
            # Seeded: initial state from fixture, writes accumulate
            self._ephemeral_memory.append(copy.deepcopy(data))
            data["_skip_execution"] = True
            return data

        return data

    # ------------------------------------------------------------------
    # Embedding emulation
    # ------------------------------------------------------------------

    def on_embed(
        self, data: Optional[Dict[str, Any]] = None, **context: Any
    ) -> Optional[Dict[str, Any]]:
        """Intercept embedding calls based on emulation mode."""
        if data is None or self.embeddings_mode == "live":
            return data

        if self.embeddings_mode == "mock":
            text = data.get("text", "")
            # Deterministic pseudo-random vector seeded from text hash
            seed = int(hashlib.md5(text.encode()).hexdigest()[:8], 16)
            rng = random.Random(seed)
            vector = [rng.gauss(0, 1) for _ in range(self._mock_embedding_dim)]
            data["_emulated_embedding"] = vector
            data["_skip_execution"] = True
            return data

        if self.embeddings_mode == "replay":
            text = data.get("text", "")
            key = hashlib.sha256(text.encode()).hexdigest()
            cached = self._replay_index.get(f"embed_{key}")
            if cached is not None:
                data["_emulated_embedding"] = cached
                data["_skip_execution"] = True
            return data

        return data

    # ------------------------------------------------------------------
    # Run lifecycle: reset ephemeral state between runs
    # ------------------------------------------------------------------

    def reset(self) -> None:
        """Reset per-run ephemeral state. Called by the benchmark runner."""
        if self.memory_mode == "ephemeral":
            self._ephemeral_memory.clear()
        if self.memory_mode == "snapshot":
            # Reload from checkpoint
            self._ephemeral_memory.clear()
            self._seeded_memory_loaded = False
        if self.state_mode == "ephemeral":
            self._ephemeral_state.clear()
        self._pending_cache_key = None

    # ------------------------------------------------------------------
    # LLM cache I/O (subsumes old LLMCachePlugin)
    # ------------------------------------------------------------------

    def _cache_file(self, key: str) -> Path:
        return self._calls_dir / f"{key}.json"

    def _cache_load(self, key: str) -> Optional[Any]:
        """Return a synthetic LLMResponse from cache, or None."""
        from mas.runtime.contracts.model_contract import LLMResponse
        path = self._cache_file(key)
        if not path.exists():
            return None
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            resp = record.get("response", {})
            return LLMResponse(
                content=resp.get("content", ""),
                usage=resp.get("usage", {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}),
            )
        except Exception as exc:
            logger.warning("[resource_emulation] cache read error %s: %s", key[:12], exc)
            return None

    def _cache_save(self, key: str, content: str, usage: Dict[str, Any]) -> None:
        """Atomically write a cache entry to disk."""
        model_hint = ""
        try:
            agent = getattr(self, "agent", None)
            if agent:
                model_hint = str(getattr(agent, "_last_model", ""))
        except Exception:
            pass

        record = {
            "key": key,
            "model": model_hint,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "response": {"content": content, "usage": usage},
        }
        target = self._cache_file(key)
        tmp = target.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
            tmp.replace(target)
        except Exception as exc:
            logger.warning("[resource_emulation] cache write error: %s", exc)

    @property
    def cache_stats(self) -> Dict[str, int]:
        return {"hits": self._hit_count, "misses": self._miss_count}

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _load_replay_index(self) -> None:
        """Build a replay index from a prior events.jsonl trace."""
        if not self._replay_trace_path or not self._replay_trace_path.exists():
            logger.warning("[resource_emulation] replay trace not found: %s", self._replay_trace_path)
            return
        with open(self._replay_trace_path, encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                event = json.loads(line)
                kind = event.get("kind", "")
                if kind == "llm_response":
                    # Index by (model, messages) hash from the preceding llm_request
                    req_hash = event.get("request_hash", "")
                    if req_hash:
                        self._replay_index[req_hash] = _make_mock_llm_response(
                            event.get("content", ""),
                            event.get("model", ""),
                        )
                elif kind == "embedding_response":
                    text_hash = event.get("text_hash", "")
                    if text_hash:
                        self._replay_index[f"embed_{text_hash}"] = event.get("embedding", [])
        self._replay_loaded = True
        logger.info(
            "[resource_emulation] Loaded replay index: %d entries from %s",
            len(self._replay_index), self._replay_trace_path,
        )

    def _load_memory_snapshot(self) -> None:
        """Load a memory snapshot from a JSON file."""
        if not self._memory_snapshot_path or not self._memory_snapshot_path.exists():
            logger.warning("[resource_emulation] memory snapshot not found: %s", self._memory_snapshot_path)
            return
        data = json.loads(self._memory_snapshot_path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            self._ephemeral_memory = data
        elif isinstance(data, dict) and "entries" in data:
            self._ephemeral_memory = data["entries"]
        else:
            self._ephemeral_memory = [data]
        logger.info(
            "[resource_emulation] Loaded memory snapshot: %d entries from %s",
            len(self._ephemeral_memory), self._memory_snapshot_path,
        )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _resolve_cache_root(base_dir: Optional[Path] = None) -> Optional[Path]:
    """Resolve the LLM cache root directory (same logic as old LLMCachePlugin).

    Returns None when caching is not requested.

    Resolution order:
    1. ``$MAS_LLM_CACHE_DIR`` — explicit env override
    2. ``~/.mas-cache/<MAS_ID>/`` — per-app cache in home
    3. None — no caching (the caller must pass ``cache_root`` explicitly)
    """
    override = os.getenv("MAS_LLM_CACHE_DIR", "").strip()
    if override:
        return Path(override)
    app = os.getenv("MAS_ID", "").strip()
    if app:
        return Path.home() / ".mas-cache" / app
    return None

def _content_hash(model: str, messages: Any) -> str:
    """Stable SHA-256 key for cache/replay lookup."""
    payload = json.dumps(
        {"model": model, "messages": messages},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def _make_mock_llm_response(content: str, model: str) -> Any:
    """Create a minimal LLMResponse-compatible object from cached/mock data."""
    try:
        from mas.runtime.contracts.model_contract import LLMResponse
        return LLMResponse(
            content=content,
            usage={"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        )
    except ImportError:
        # Fallback: return a dict that the runtime can consume
        return {
            "content": content,
            "model": model,
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        }
