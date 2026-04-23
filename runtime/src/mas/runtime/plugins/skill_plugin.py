"""Skill Plugin — modular capabilities and knowledge for agents.

Two implementations are provided:

``SkillPlugin``
    Pure keyword-based retrieval.  No extra dependencies beyond the core set.
    Always available.  Use when no embedding endpoint is configured or when
    llama-index is not installed.

``LlamaIndexSkillPlugin``
    Extends ``SkillPlugin`` with vector-store RAG via llama-index.
    Requires the ``[all]`` optional extras:
    ``llama-index-core``, ``llama-index-readers-file``.

    Uses :class:`_ProxyEmbedding` (built on the ``openai`` SDK) so any
    provider-prefixed model name (``bedrock/…``, ``vertex_ai/…``) routed
    through an OpenAI-compatible proxy is accepted without cloud SDKs.

    Queries via ``as_retriever()`` — no secondary LLM call is needed in the
    RAG pipeline; the calling agent's own LLM synthesises from the returned
    chunks.

Runtime selection (``MASRuntime``)::

    embed config present + llama-index installed  →  LlamaIndexSkillPlugin
    otherwise                                     →  SkillPlugin
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union

from mas.runtime.contracts.tool_contract import ToolContract

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Procedural skill primitives
# ---------------------------------------------------------------------------

class Skill:
    """Represents a single executable skill capability."""

    def __init__(
        self,
        name: str,
        capability: str,
        implementation: Callable[..., Any],
        description: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ):
        self.name = name
        self.capability = capability
        self.implementation = implementation
        self.description = description
        self.metadata = metadata or {}

    def execute(self, *args: Any, **kwargs: Any) -> Any:
        return self.implementation(*args, **kwargs)

    def __repr__(self) -> str:
        return f"Skill(name={self.name!r}, capability={self.capability!r})"


class SkillRegistry:
    """Registry for Python-based executable skills."""

    def __init__(self) -> None:
        self.skills: Dict[str, Skill] = {}

    def register(self, skill: Skill) -> None:
        logger.debug("Registering skill: %s (%s)", skill.name, skill.capability)
        self.skills[skill.name] = skill

    def get(self, skill_name: str) -> Optional[Skill]:
        return self.skills.get(skill_name)

    def list_skills(self) -> List[Skill]:
        return list(self.skills.values())

    def get_capabilities(self) -> Dict[str, List[Skill]]:
        caps: Dict[str, List[Skill]] = {}
        for skill in self.skills.values():
            caps.setdefault(skill.capability, []).append(skill)
        return caps

    def discover(
        self,
        capability: Optional[str] = None,
        tags: Optional[List[str]] = None,
    ) -> List[Skill]:
        results = list(self.skills.values())
        if capability:
            results = [s for s in results if s.capability == capability]
        if tags:
            results = [
                s for s in results
                if any(tag in s.metadata.get("tags", []) for tag in tags)
            ]
        return results

    def list_capabilities(self) -> List[str]:
        return list({skill.capability for skill in self.skills.values()})


# ---------------------------------------------------------------------------
# SkillPlugin — keyword-based implementation (no extra dependencies)
# ---------------------------------------------------------------------------

class SkillPlugin(ToolContract):
    """Keyword-based skill plugin — exposes ``consult_skills`` tool.

    Serves two purposes:

    1. **Procedural memory** — manages executable code skills via
       :class:`SkillRegistry`.
    2. **RAG tool** — exposes ``consult_skills`` via the ToolContract hook
       pipeline.  Retrieval is keyword-based (stem lookup then word-level
       scoring).  For vector-store RAG install ``[all]`` extras and use
       :class:`LlamaIndexSkillPlugin` instead.

    For auto-injection of skills into the system prompt (context path),
    use ``ContextFacetProvider`` with ``skill_facets()`` instead.  This
    follows the plugin composition pattern — tool access and context
    injection are separate plugins.

    Args:
        skills_dir: Path to directory containing ``.md`` skill files.
        registry: Optional pre-built :class:`SkillRegistry`.
    """


    plugin_id  = "skill@v1"
    implements = ['tool', 'skill']
    def __init__(
        self,
        skills_dir: Optional[Union[str, Path]] = None,
        registry: Optional[SkillRegistry] = None,
        include_patterns: Optional[List[str]] = None,
        exclude_patterns: Optional[List[str]] = None,
        check_eligibility: bool = True,
        skill_files: Optional[Dict[str, Union[str, Path]]] = None,
    ) -> None:
        self.registry = registry if registry is not None else SkillRegistry()
        self.skills_dir = Path(skills_dir) if skills_dir else None
        # Skill filtering — fnmatch patterns applied to file stems (no path component).
        # include_patterns: whitelist — load only stems matching at least one pattern.
        # exclude_patterns: blacklist — skip stems matching any pattern (applied after include).
        # When both are empty every .md file in skills_dir is loaded (legacy behaviour).
        self.include_patterns: List[str] = include_patterns or []
        self.exclude_patterns: List[str] = exclude_patterns or []
        self._check_eligibility = check_eligibility
        # Markdown content cache for keyword search  {stem: content}
        self._docs: Dict[str, str] = {}

        # Pre-resolved skill files (from semantic name resolution in builder).
        # Loaded before skills_dir so explicit names take precedence.
        if skill_files:
            self._load_explicit_files(skill_files)

        if self.skills_dir:
            if not self.skills_dir.exists():
                logger.warning("[%s] skills directory does not exist: %s", self.__class__.__name__, self.skills_dir)
            else:
                self._load_docs()

    # ------------------------------------------------------------------
    # Procedural skill API
    # ------------------------------------------------------------------

    def register_skill(self, skill: Skill) -> None:
        self.registry.register(skill)

    @property
    def local_skills(self) -> Dict[str, Skill]:
        return self.registry.skills

    def list_skills(self) -> List[str]:
        return list(self.registry.skills.keys())

    def define_skill(
        self,
        name: str,
        capability: str,
        implementation: Callable[..., Any],
        description: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Skill:
        skill = Skill(name, capability, implementation, description, metadata)
        self.register_skill(skill)
        return skill

    def execute_skill(self, skill_name: str, *args: Any, **kwargs: Any) -> Any:
        skill = self.registry.get(skill_name)
        if skill is None:
            raise KeyError(f"Skill {skill_name!r} not found")
        return skill.execute(*args, **kwargs)

    def discover_skills(
        self,
        capability: Optional[str] = None,
        tags: Optional[List[str]] = None,
    ) -> List[Skill]:
        return self.registry.discover(capability=capability, tags=tags)

    # ------------------------------------------------------------------
    # ToolContract — expose consult_skills
    # ------------------------------------------------------------------

    def list_tools(self) -> List[Dict[str, Any]]:
        if not self._docs:
            return []
        # Build per-skill summaries from "## When to use" sections (or first
        # paragraph) so the LLM knows *when* each skill applies.
        skill_summaries: List[str] = []
        for name in sorted(self._docs):
            hint = self._extract_usage_hint(self._docs[name])
            if hint:
                skill_summaries.append(f"- {name}: {hint}")
            else:
                skill_summaries.append(f"- {name}")
        skills_block = "\n".join(skill_summaries)
        return [
            {
                "name": "consult_skills",
                "description": (
                    "Query this agent's internal knowledge base for guidelines, "
                    "formatting rules, procedures, and checklists that apply to "
                    "the current task. Call this tool BEFORE producing your final "
                    "answer whenever a matching skill exists.\n"
                    f"Available skills:\n{skills_block}"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": (
                                "A specific question to look up in the knowledge base, e.g. "
                                "'What are the formatting rules for my answer?' or "
                                "'What are the SEV-1 escalation criteria?'"
                            ),
                        }
                    },
                    "required": ["query"],
                },
            }
        ]

    @staticmethod
    def _extract_usage_hint(content: str) -> str:
        """Extract the body of the '## When to use' section from skill markdown.

        Returns the first non-empty line after that heading, or empty string.
        """
        lines = content.splitlines()
        in_section = False
        for line in lines:
            stripped = line.strip()
            if stripped.lower().startswith("## when to use"):
                in_section = True
                continue
            if in_section:
                if stripped.startswith("##"):
                    break  # next section
                if stripped:
                    return stripped
        return ""

    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if tool_name != "consult_skills":
            raise ValueError(f"SkillPlugin does not own tool '{tool_name}'")
        query = (
            arguments.get("query")
            or arguments.get("question")
            or arguments.get("topic")
            or arguments.get("task")
            or arguments.get("input")
            or arguments.get("content")
            or ""
        ).strip()
        if not query:
            return {"status": "error", "error": "'query' argument is required"}
        logger.debug("[consult_skills] query='%s'", query)
        result = self._query_skills(query)
        logger.debug("[consult_skills] source=%s answer_len=%s", result.get('source'), len(result.get('answer', '')))
        return result

    def _query_skills(self, query: str) -> Dict[str, Any]:
        """Keyword-based retrieval.  Subclasses may override to add vector search."""
        return self._keyword_search(query)

    def _keyword_search(self, query: str) -> Dict[str, Any]:
        """Stem lookup then word-level keyword scoring over pre-loaded docs."""
        if not self._docs:
            self.last_query_metadata: Dict[str, Any] = {
                "query": query,
                "candidates": 0,
                "match_type": "none",
                "reason": "no_docs_loaded",
            }
            return {"status": "error", "error": "No skill documents loaded"}

        # 1. Direct stem lookup
        stem_key = query.strip().replace(" ", "_").replace("-", "_").lower()
        if stem_key in self._docs:
            title = stem_key.replace("_", " ").title()
            self.last_query_metadata = {
                "query": query,
                "candidates": len(self._docs),
                "match_type": "direct",
                "selected_skill": stem_key,
                "reason": "stem_match",
                "scores": {},
            }
            return {
                "status": "ok",
                "answer": f"### {title}\n{self._docs[stem_key]}",
                "source": "direct",
            }

        # 2. Word-level scoring
        keywords = [w.lower() for w in query.split() if len(w) > 3]
        hits: List[tuple] = []
        all_scores: Dict[str, int] = {}
        for stem, content in self._docs.items():
            score = sum(1 for kw in keywords if kw in content.lower())
            all_scores[stem] = score
            if score > 0:
                hits.append((score, stem.replace("_", " ").title(), content[:1200]))
        if not hits:
            self.last_query_metadata = {
                "query": query,
                "candidates": len(self._docs),
                "match_type": "keyword",
                "selected_skill": None,
                "reason": "no_keyword_match",
                "scores": all_scores,
            }
            return {
                "status": "ok",
                "answer": "No relevant skill document found for this query.",
                "source": "keyword",
            }
        hits.sort(key=lambda x: x[0], reverse=True)
        selected = [stem for score, stem, _ in hits[:2]]
        self.last_query_metadata = {
            "query": query,
            "candidates": len(self._docs),
            "match_type": "keyword",
            "selected_skill": selected[0].replace(" ", "_").lower() if selected else None,
            "reason": f"keyword_score_{hits[0][0]}",
            "scores": all_scores,
            "returned_count": len(hits[:2]),
        }
        sections = [f"### {title}\n{snippet}" for _, title, snippet in hits[:2]]
        return {
            "status": "ok",
            "answer": "\n\n---\n\n".join(sections),
            "source": "keyword",
        }

    def _load_explicit_files(self, skill_files: Dict[str, Union[str, Path]]) -> None:
        """Load pre-resolved skill files into ``self._docs``.

        Called by the builder when ``spec.skills`` lists semantic names that
        were resolved to concrete file paths (proximity search).
        """
        for stem, fpath in skill_files.items():
            fpath = Path(fpath)
            if not fpath.is_file():
                logger.warning("Resolved skill '%s' not found: %s", stem, fpath)
                continue
            try:
                content = fpath.read_text(encoding="utf-8").strip()
                # Strip YAML frontmatter
                if content.startswith("---"):
                    parts = content.split("---", 2)
                    if len(parts) >= 3:
                        content = parts[2].strip()
                self._docs[stem] = content
                logger.debug("Loaded skill '%s' from %s", stem, fpath)
            except Exception as exc:
                logger.warning("Failed to load skill '%s' from %s: %s", stem, fpath, exc)

    def _load_docs(self) -> None:
        """Load .md files from skills_dir into self._docs {stem: content}.

        Supports two layouts:

        1. **Flat** — ``{skills_dir}/{name}.md``: stem = file stem (legacy).
        2. **AgentSkills.io** — ``{skills_dir}/{skill-name}/SKILL.md``: stem =
           parent directory name with hyphens replaced by underscores, e.g.
           ``memory-protocol`` → ``memory_protocol``.  YAML frontmatter
           (``---…---``) is stripped; only the Markdown body is stored.

        Filtering is applied via fnmatch patterns on the normalised *stem*.
        Path components are ignored so patterns like ``latency_*`` or
        ``deployment_*`` work uniformly across sub-directories.

        Priority (both lists may coexist):

        1. **include_patterns** — if non-empty, a stem must match **at least one**
           include pattern to be loaded (whitelist).  An empty list means "all".
        2. **exclude_patterns** — if non-empty, a stem matching **any** exclude
           pattern is dropped even if it passed the include filter (blacklist).

        Use-cases::

            # Only load deployment-related skills
            include_patterns=["deployment_*"]

            # Load everything except DB-specific skills
            exclude_patterns=["lock_*", "query_*"]

            # AgentSkills.io layout with per-agent filtering
            skills_dir="../../skills/"
            include_patterns=["latency_analysis", "otel_correlation", "memory_protocol"]
        """
        import fnmatch
        # SK3: track eligibility decisions for provenance
        self._eligibility_audit: Dict[str, Dict[str, Any]] = {}
        for f in sorted(self.skills_dir.rglob("*.md")):  # type: ignore[union-attr]
            # AgentSkills.io format: skill-name/SKILL.md → use parent dir name
            if f.name == "SKILL.md":
                stem = f.parent.name.replace("-", "_")
            else:
                stem = f.stem
            # 1. Whitelist: if include list given, stem must match at least one pattern
            if self.include_patterns:
                if not any(fnmatch.fnmatch(stem, pat) for pat in self.include_patterns):
                    self._eligibility_audit[stem] = {"status": "excluded", "reason": "include_filter"}
                    continue
            # 2. Blacklist: if exclude list given, stem must not match any pattern
            if self.exclude_patterns:
                if any(fnmatch.fnmatch(stem, pat) for pat in self.exclude_patterns):
                    self._eligibility_audit[stem] = {"status": "excluded", "reason": "exclude_filter"}
                    continue
            try:
                content = f.read_text(encoding="utf-8").strip()
                # Strip YAML frontmatter for AgentSkills.io SKILL.md files
                frontmatter = None
                if f.name == "SKILL.md" and content.startswith("---"):
                    parts = content.split("---", 2)
                    if len(parts) >= 3:
                        frontmatter = parts[1].strip()
                        content = parts[2].strip()
                # Eligibility check — if frontmatter has 'requires:' and
                # check_eligibility is enabled, validate prerequisites.
                if self._check_eligibility and frontmatter:
                    try:
                        import yaml
                        meta = yaml.safe_load(frontmatter) or {}
                        requires = meta.get("requires")
                        if requires:
                            from mas.runtime.plugins.skill_eligibility import SkillEligibilityChecker
                            checker = SkillEligibilityChecker()
                            result = checker.check(stem, requires)
                            if not result.passed:
                                logger.debug(
                                    "[%s] skipping ineligible skill '%s': %s",
                                    self.__class__.__name__, stem, result.reasons,
                                )
                                self._eligibility_audit[stem] = {
                                    "status": "ineligible",
                                    "reasons": result.reasons,
                                    "missing_binaries": result.missing_binaries,
                                    "missing_env": result.missing_env,
                                }
                                continue
                    except ImportError:
                        pass  # yaml or eligibility checker not available
                    except Exception:
                        pass  # malformed frontmatter — load anyway
                if content:
                    self._docs[stem] = content
                    self._eligibility_audit[stem] = {"status": "loaded"}
            except Exception:  # noqa: BLE001
                self._eligibility_audit[stem] = {"status": "error", "reason": "read_failed"}
        logger.debug("[%s] loaded %s skill docs from %s", self.__class__.__name__, len(self._docs), self.skills_dir)

    def attach_agent(self, agent: Any) -> None:
        super().attach_agent(agent)
        if self._docs:
            source = self._rag_source_label()
            logger.info(
                f"[{agent.agent_id}] 'consult_skills' tool active "
                f"({len(self._docs)} skills, source={source})"
            )

    def _rag_source_label(self) -> str:
        """Label shown in logs — subclasses override to reflect actual source."""
        return "keyword"


# ---------------------------------------------------------------------------
# LlamaIndexSkillPlugin — vector-store RAG (requires [all] extras)
# ---------------------------------------------------------------------------

try:
    from llama_index.core import VectorStoreIndex, SimpleDirectoryReader
    from llama_index.core.embeddings import BaseEmbedding as _BaseEmbedding
    _LLAMAINDEX_AVAILABLE = True
except ImportError:
    _LLAMAINDEX_AVAILABLE = False
    _BaseEmbedding = object  # type: ignore[assignment,misc]


if _LLAMAINDEX_AVAILABLE:

    class _ProxyEmbedding(_BaseEmbedding):  # type: ignore[valid-type]
        """OpenAI-compatible embedding client that accepts any model name.

        Bypasses llama-index's ``OpenAIEmbeddingModelType`` enum validation so
        provider-prefixed names (``bedrock/…``, ``vertex_ai/…``) work with a
        proxy that routes to arbitrary backends.  No cloud SDK is required —
        only the ``openai`` package (already a core dependency).
        """

        def __init__(self, model: str, api_base: str, api_key: str) -> None:
            super().__init__(model_name=model)
            from openai import OpenAI
            # Eagerly load openai.resources to prevent Python 3.14 deadlock.
            # See _get_openai() in llm_openai.py for the full explanation.
            import openai.resources  # noqa: F401
            self._client = OpenAI(api_key=api_key, base_url=api_base)
            self._model = model

        def _get_query_embedding(self, query: str) -> List[float]:
            return self._client.embeddings.create(input=[query], model=self._model).data[0].embedding

        def _get_text_embedding(self, text: str) -> List[float]:
            return self._client.embeddings.create(input=[text], model=self._model).data[0].embedding

        async def _aget_query_embedding(self, query: str) -> List[float]:
            return self._get_query_embedding(query)

        async def _aget_text_embedding(self, text: str) -> List[float]:
            return self._get_text_embedding(text)

    class LlamaIndexSkillPlugin(SkillPlugin):
        """RAG-enhanced skill plugin backed by a llama-index ``VectorStoreIndex``.

        Requires ``[all]`` optional extras (``llama-index-core``,
        ``llama-index-readers-file``).

        Embedding is handled by :class:`_ProxyEmbedding` which calls any
        OpenAI-compatible ``/v1/embeddings`` endpoint — no cloud SDK required.

        Querying uses ``as_retriever()`` (not ``as_query_engine()``) so
        **no secondary LLM call** is made inside the RAG pipeline.  Retrieved
        chunks are returned verbatim; the calling agent's own LLM synthesises
        the final answer.

        Args:
            skills_dir: Path to directory containing ``.md`` skill files.
            registry: Optional pre-built :class:`SkillRegistry`.
            embed_model: Embedding model name (may include provider prefix).
            embed_api_base: Base URL of the OpenAI-compatible embeddings endpoint.
            embed_api_key: API key for the embeddings endpoint.
        """


        plugin_id  = "llamaindex_skill@v1"
        implements = ['tool', 'skill']
        def __init__(
            self,
            skills_dir: Optional[Union[str, Path]] = None,
            registry: Optional[SkillRegistry] = None,
            embed_model: Optional[str] = None,
            embed_api_base: Optional[str] = None,
            embed_api_key: Optional[str] = None,
            include_patterns: Optional[List[str]] = None,
            exclude_patterns: Optional[List[str]] = None,
        ) -> None:
            # Base class loads docs (with filtering) and registers procedural skills.
            super().__init__(
                skills_dir=skills_dir,
                registry=registry,
                include_patterns=include_patterns,
                exclude_patterns=exclude_patterns,
            )
            self._embed_model = embed_model
            self._embed_api_base = embed_api_base
            self._embed_api_key = embed_api_key
            self._index: Optional[VectorStoreIndex] = None  # type: ignore[name-defined]
            # Event set when _build_rag_index completes (success or failure).
            # _query_skills waits on it so agents can start indexing before the
            # first user prompt arrives — all agents index concurrently.
            self._index_ready = threading.Event()

            if self.skills_dir and self.skills_dir.exists():
                threading.Thread(
                    target=self._build_rag_index,
                    daemon=True,
                    name=f"skill-index-{self.skills_dir.name}",
                ).start()
            else:
                self._index_ready.set()  # nothing to index

        def _build_rag_index(self) -> None:
            """Build a ``VectorStoreIndex`` from the markdown files in skills_dir.

            Uses :class:`_ProxyEmbedding` so provider-prefixed model names are
            accepted.  Falls back silently to keyword search (``SkillPlugin``)
            when embed config is incomplete.

            Thread-safe: embeddings are computed through the local ``embed``
            instance only — the global ``LlamaSettings.embed_model`` is never
            mutated, so multiple agents can index their skills concurrently.
            """
            embed = self._make_embed_model()
            if embed is None:
                logger.warning(
                    f"[{self.__class__.__name__}] no embedding provider configured; "
                    "'consult_skills' will use keyword search"
                )
                return

            try:
                logger.info(
                    f"[{self.__class__.__name__}] indexing {len(self._docs)} skills "
                    f"from {self.skills_dir}..."
                )
                reader = SimpleDirectoryReader(
                    input_dir=str(self.skills_dir),
                    recursive=True,
                    required_exts=[".md"],
                )
                documents = reader.load_data()
                if not documents:
                    logger.warning("[%s] no markdown docs found in %s", self.__class__.__name__, self.skills_dir)
                    return

                for doc in documents:
                    file_path = Path(doc.metadata.get("file_path", ""))
                    try:
                        rel = file_path.relative_to(self.skills_dir)  # type: ignore[arg-type]
                        doc.metadata["category"] = rel.parts[0] if len(rel.parts) > 1 else "general"
                    except ValueError:
                        doc.metadata["category"] = "general"

                # Parse documents into nodes locally, bypassing LlamaSettings.
                # This is thread-safe: each agent's index is built independently.
                from llama_index.core.node_parser import SentenceSplitter
                parser = SentenceSplitter()
                nodes = parser.get_nodes_from_documents(documents)
                # Embed in-process using our proxy model — no global state touched.
                for node in nodes:
                    node.embedding = embed.get_text_embedding(node.get_content())
                # Pass embed explicitly so VectorStoreIndex never calls
                # Settings.embed_model (which would try to import
                # llama-index-embeddings-openai and fail on local installs).
                self._index = VectorStoreIndex(nodes, embed_model=embed)
                logger.info(
                    f"[{self.__class__.__name__}] RAG index ready ({len(nodes)} nodes)"
                )
            except Exception as exc:
                logger.error(
                    f"[{self.__class__.__name__}] failed to build RAG index: {exc}",
                    exc_info=True,
                )
                self._index = None
            finally:
                self._index_ready.set()

        def _make_embed_model(self) -> Optional[_ProxyEmbedding]:  # type: ignore[name-defined]
            """Return a :class:`_ProxyEmbedding` from declarative config, or ``None``.

            ``embed_api_key`` is intentionally not required — local endpoints
            such as Ollama accept any key value (including empty string).
            """
            if not self._embed_model or not self._embed_api_base:
                return None
            api_base = self._embed_api_base.rstrip("/")
            if not api_base.endswith("/v1"):
                api_base += "/v1"
            logger.debug(
                f"[{self.__class__.__name__}] proxy embedding "
                f"(model={self._embed_model}, api_base={api_base})"
            )
            return _ProxyEmbedding(model=self._embed_model, api_base=api_base, api_key=self._embed_api_key or "")

        def _query_skills(self, query: str) -> Dict[str, Any]:
            """Vector retrieval via ``as_retriever()``, fallback to keyword.

            Waits (up to 60 s) for the background indexing thread to finish
            before querying, then falls back to keyword search on timeout.
            """
            if not self._index_ready.is_set():
                logger.debug("[consult_skills] waiting for RAG index to complete...")
                self._index_ready.wait(timeout=60.0)
            if self._index is not None:
                try:
                    retriever = self._index.as_retriever(similarity_top_k=3)
                    nodes = retriever.retrieve(query)
                    if nodes:
                        answer = "\n\n---\n\n".join(n.get_content() for n in nodes)
                        return {"status": "ok", "answer": answer, "source": "rag"}
                    logger.debug("[consult_skills] RAG returned no nodes, falling back to keyword search")
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[consult_skills] RAG query failed (%s), falling back to keyword search", exc)
            return self._keyword_search(query)

        def _rag_source_label(self) -> str:
            return "rag" if self._index is not None else "keyword"

else:
    # llama-index not installed — expose a stub so imports don't break.
    class LlamaIndexSkillPlugin(SkillPlugin):  # type: ignore[no-redef]
        """Stub: llama-index not installed.  Falls back to keyword search."""

        plugin_id  = "llamaindex_skill@v1"
        implements = ['tool', 'skill']

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            # Strip embed kwargs that SkillPlugin doesn't accept.
            kwargs.pop("embed_model", None)
            kwargs.pop("embed_api_base", None)
            kwargs.pop("embed_api_key", None)
            super().__init__(*args, **kwargs)
            logger.warning(
                f"[{self.__class__.__name__}] llama-index not installed; "
                "install agent-runtime[all] for RAG support. Using keyword search."
            )


# ---------------------------------------------------------------------------
# Factory — single entry point for runtime wiring
# ---------------------------------------------------------------------------


def build_skill_plugin(
    skills_dir: Union[str, Path],
    *,
    backend: str = "auto",
    embed_model: Optional[str] = None,
    embed_api_base: Optional[str] = None,
    embed_api_key: Optional[str] = None,
    include_patterns: Optional[List[str]] = None,
    exclude_patterns: Optional[List[str]] = None,
) -> SkillPlugin:
    """Construct the appropriate SkillPlugin variant for the given flavour config.

    The ``backend`` value comes directly from ``spec.skills.backend`` in the
    flavour manifest, making the implementation choice declarative and explicit:

    - ``llamaindex`` — always use :class:`LlamaIndexSkillPlugin` (RAG).
    - ``keyword``    — always use :class:`SkillPlugin` (stem/keyword search).
    - ``auto``       — use ``llamaindex`` when ``embed_model`` is set and
                       llama-index is installed; fall back to ``keyword``.

    Args:
        skills_dir:       Path to the ``.md`` skills directory.
        backend:          Implementation selector from ``spec.skills.backend``.
        embed_model:      Embedding model name (required for ``llamaindex``/``auto``).
        embed_api_base:   OpenAI-compatible proxy URL for the embed model.
        embed_api_key:    API key for the embed endpoint (resolved secret).
        include_patterns: fnmatch whitelist on file stems — only load matching skills.
                          ``None`` or ``[]`` means load all.
        exclude_patterns: fnmatch blacklist on file stems — drop matching skills
                          even if they passed the include filter.
    """
    if backend == "keyword":
        return SkillPlugin(
            skills_dir=skills_dir,
            include_patterns=include_patterns,
            exclude_patterns=exclude_patterns,
        )
    if backend == "llamaindex" or (backend == "auto" and embed_model):
        return LlamaIndexSkillPlugin(
            skills_dir=skills_dir,
            embed_model=embed_model,
            embed_api_base=embed_api_base,
            embed_api_key=embed_api_key,
            include_patterns=include_patterns,
            exclude_patterns=exclude_patterns,
        )
    # auto + no embed_model → keyword
    return SkillPlugin(
        skills_dir=skills_dir,
        include_patterns=include_patterns,
        exclude_patterns=exclude_patterns,
    )


# ---------------------------------------------------------------------------
# Global registry singleton (convenience)
# ---------------------------------------------------------------------------

_global_skill_registry: Optional[SkillRegistry] = None


def get_global_skill_registry() -> SkillRegistry:
    """Get or create the global skill registry singleton."""
    global _global_skill_registry
    if _global_skill_registry is None:
        _global_skill_registry = SkillRegistry()
    return _global_skill_registry
