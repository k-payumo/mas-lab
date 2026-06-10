"""InfraManifest — infrastructure spec for MAS manifest infra/v1.

An infrastructure manifest captures deployment-level concerns shared across
all flavours in a workspace.  Multiple ``kind`` values are supported — all use
``api_version: infra/v1``::

``kind: InfraBundle``
    Meta-manifest that composes other infra files by reference.  Resolved
    recursively by ``load()`` — callers always receive a merged
    ``InfraManifest`` regardless of whether they passed a bundle or a leaf.
    Bundles may include other bundles (recursive); circular references are
    detected and raise ``ValueError``.

    Example::

        api_version: infra/v1
        kind: InfraBundle
        metadata:
          name: my-base
        spec:
          includes:
            - llm-proxy.yaml
            - mcp-registry.yaml

``kind: LLMProxy`` (replaces ``kind: Infrastructure``)
    Proxy endpoint URL + model catalogue & defaults.

``kind: LLMLocal``
    Local OpenAI-compatible inference endpoint (for example Ollama). Uses the
    same effective fields as ``LLMProxy`` but stores them under ``spec.server``
    and may publish ``models.available`` instead of ``models.allowed``.

``kind: MCPRegistry``
    Registry of MCP servers (id, url, transport).

``kind: PersonalSecrets``
    Mapping of logical token ids to env var names.  **Must be gitignored.**

``kind: Application``
    Per-application service endpoints (urls, optional api_key_env).

``kind: ToolRegistry``
    Maps logical tool-set names (as declared in ``spec.tools_ref`` of agent
    manifests) to the actual JSON tool-index file paths.  This keeps agent
    manifests free of file paths and lets infra bundles control path mapping.

    Example::

        api_version: infra/v1
        kind: ToolRegistry
        metadata:
          name: sre-tool-registry
        spec:
          tools:
            - id: sre-tools
              path: artifacts/tools/sre-tools.json
            - id: backend-tools
              path: artifacts/tools/backend-tools.json

``kind: Infrastructure``
    Legacy kind — still accepted for backward compatibility.

Composition example — ``my-infrastructure/`` layout::

    my-infrastructure/
        base.yaml              ← InfraBundle: llm-proxy + mcp-registry
        llm-proxy.yaml
        mcp-registry.yaml
        personal-tokens.yaml
        apps/
            aether.yaml        ← Application endpoints
            aether-bundle.yaml ← InfraBundle: ../base + aether.yaml

    # flavour references a single bundle:
    spec:
      infra_refs:
        - ../../../../my-infrastructure/base.yaml

Merge semantics (applies when resolving a bundle):
  - ``proxy``: last non-empty api_base wins (personal override support)
  - ``models.allowed``: union of all lists  (later files extend the set)
  - ``models.defaults``: last non-None value wins
  - ``mcp_servers``: extend list; later file replaces same ``id``
  - ``endpoints``: dict merge; later file overrides earlier keys
  - ``token_refs``: extend; later file replaces same ``id``

Relationship with FlavourManifest::

    infra.yaml       spec.proxy          (where to connect)
    flavour.yaml     spec.llm.model      (which model to use)
    ↓
    effective api_base  = flavour.llm.api_base  OR  infra.proxy.api_base
    effective api_key   = os.getenv(flavour.llm.api_key_env OR infra.proxy.api_key_env)
    model validation    = model in infra.models.allowed  (warn if unknown)
    endpoint → config   = infra.endpoints["aether_api"].url → config["aether_api_url"]
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Union

import yaml

logger = logging.getLogger(__name__)

# All kind values accepted by this module.
_LEAF_KINDS = {"Infrastructure", "LLMProxy", "LLMLocal", "MCPRegistry", "PersonalSecrets", "Application", "SecretsProvider", "Datastore", "ToolRegistry", "ToolProvider"}
_VALID_KINDS = _LEAF_KINDS | {"InfraBundle"}


@dataclass
class ProxySpec:
    """Proxy endpoint configuration."""
    api_base: str = ""
    api_key_env: str = "OPENAI_API_KEY"


@dataclass
class ModelDefaults:
    """Default model names — flavours may override either."""
    llm: Optional[str] = None
    embed: Optional[str] = None


@dataclass
class ModelsSpec:
    """Model catalogue for this infrastructure."""
    allowed: List[str] = field(default_factory=list)
    defaults: ModelDefaults = field(default_factory=ModelDefaults)
    mappings: Dict[str, str] = field(default_factory=dict)
    """Canonical name → provider-prefixed name (e.g. ``gpt-4o`` → ``azure/gpt-4o``)."""

    def resolve(self, model: str) -> str:
        """Map a canonical model name to its provider-prefixed form.

        Returns *model* unchanged when no mapping exists.
        """
        return self.mappings.get(model, model)

    def is_allowed(self, model: str) -> bool:
        """Return True when ``model`` is in the allowed list (or list is empty = unrestricted).

        Checks both the raw name and the mapped (provider-prefixed) name.
        """
        if not self.allowed:
            return True
        return model in self.allowed or self.resolve(model) in self.allowed


# ---------------------------------------------------------------------------
# New spec types (MCPRegistry, PersonalSecrets, Application)
# ---------------------------------------------------------------------------


@dataclass
class ToolRef:
    """A single tool-set entry from ``kind: ToolRegistry``.

    ``id`` is the logical name used in ``spec.tools_ref`` of agent manifests.
    ``path`` is a file path to a JSON tool-index, resolved relative to the
    MAS manifest directory at runtime.
    """
    id: str
    path: str = ""
    description: str = ""


@dataclass
class MCPServerSpec:
    """A single MCP server entry from ``kind: MCPRegistry``."""
    id: str
    url: str
    name: str = ""
    transport: str = "http"
    description: str = ""


@dataclass
class EndpointSpec:
    """A named service endpoint from ``kind: Application``."""
    url: str
    api_key_env: Optional[str] = None
    mcp_server_id: Optional[str] = None
    description: str = ""


@dataclass
class TokenRef:
    """A logical token id → env var mapping from ``kind: PersonalSecrets``."""
    id: str
    api_key_env: str
    description: str = ""


@dataclass
class ArtifactBinding:
    """Declares what artifact kinds a store can handle and which operations.

    Example in YAML::

        artifacts:
          - kind: otel_traces
            ops: [read, write]
          - kind: events
            ops: [write]
    """
    kind: str = ""
    ops: List[str] = field(default_factory=list)  # e.g. ["read", "write", "query"]


@dataclass
class DatastoreSpec:
    """A named data store connection from ``kind: Datastore``.

    ``password_env`` is a *name* only (secretKeyRef pattern) — never the value.
    ``type`` is used by the Codec factory to dispatch to the right coder/decoder.

    Example (ClickHouse)::

        stores:
          trace-store:
            type:         clickhouse
            host:         localhost
            port:         8123
            user:         admin
            password_env: CLICKHOUSE_PASSWORD
            database:     default
            artifacts:
              - kind: otel_traces
                ops: [read, write]

    Example (Neo4j)::

        stores:
          kg-store:
            type:         neo4j
            uri:          bolt://localhost:7687
            user:         neo4j
            password_env: NEO4J_PASSWORD
            database:     neo4j
            artifacts:
              - kind: kg
                ops: [read, write]

    Example (filesystem)::

        stores:
          files:
            type:  filesystem
            path:  "{output_dir}"
            artifacts:
              - kind: events
                ops: [read, write]
              - kind: otel_traces
                ops: [write]
    """
    name: str = ""          # infra store ID used for registry lookup (e.g. "neo4j", "neo4j-prod")
    type: str = ""           # store type: "neo4j", "clickhouse", "filesystem"
    uri: str = ""
    host: str = ""           # convenience alternative to uri for host:port stores
    port: int = 0
    path: str = ""           # for filesystem stores
    user: str = ""
    password_env: str = ""   # env var name — secretKeyRef equivalent
    database: str = ""
    description: str = ""
    artifacts: List[ArtifactBinding] = field(default_factory=list)


# ---------------------------------------------------------------------------
# InfraManifest
# ---------------------------------------------------------------------------


@dataclass
class InfraManifest:
    """Unified parsed representation of any ``infra/v1`` YAML file.

    Different ``kind`` values populate different fields.  Fields not relevant
    to a given ``kind`` remain at their default (empty) values.
    Use ``InfraManifest.merge(*manifests)`` to combine multiple files.
    """

    name: str
    description: str = ""
    kind: str = ""
    proxy: ProxySpec = field(default_factory=ProxySpec)
    models: ModelsSpec = field(default_factory=ModelsSpec)
    mcp_servers: List[MCPServerSpec] = field(default_factory=list)
    tool_refs: Dict[str, ToolRef] = field(default_factory=dict)
    """Map of logical tool-set name → :class:`ToolRef`.  Populated from ``kind: ToolRegistry``."""
    tool_providers: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    """Semantic tool name → provider binding.  Populated from ``kind: ToolProvider``.

    Maps semantic tool names (used in agent ``spec.tools``) to their
    implementation.  This allows infra manifests local to a project to
    declare how tools are served without touching the flavour.

    Example ``kind: ToolProvider`` infra file::

        apiVersion: infra/v1
        kind: ToolProvider
        spec:
          tools:
            calculator:
              kind: python
              module: mas.runtime.tools.calculator_tool
    """
    endpoints: Dict[str, EndpointSpec] = field(default_factory=dict)
    token_refs: List[TokenRef] = field(default_factory=list)
    stores: Dict[str, DatastoreSpec] = field(default_factory=dict)
    secret_provider_config: Optional[Dict[str, Any]] = None
    _raw: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "InfraManifest":
        meta = data.get("metadata", {})
        spec = data.get("spec", {})
        kind = data.get("kind", "")

        # --- proxy / models (LLMProxy, LLMLocal, Infrastructure) ---
        proxy_raw = spec.get("proxy", {})
        if kind == "LLMLocal":
            proxy_raw = spec.get("server", {}) or proxy_raw
        models_raw = spec.get("models", {})
        defaults_raw = models_raw.get("defaults", {})
        allowed_models = models_raw.get("allowed", [])
        if kind == "LLMLocal" and not allowed_models:
            allowed_models = models_raw.get("available", [])

        proxy = ProxySpec(
            api_base=proxy_raw.get("api_base", ""),
            api_key_env=proxy_raw.get("api_key_env", "OPENAI_API_KEY"),
        )
        models = ModelsSpec(
            allowed=allowed_models,
            defaults=ModelDefaults(
                llm=defaults_raw.get("llm"),
                embed=defaults_raw.get("embed"),
            ),
            mappings=dict(models_raw.get("mappings", {}) or {}),
        )

        # --- mcp_servers (MCPRegistry) ---
        mcp_servers: List[MCPServerSpec] = [
            MCPServerSpec(
                id=s["id"],
                url=s.get("url", ""),
                name=s.get("name", ""),
                transport=s.get("transport", "http"),
                description=s.get("description", ""),
            )
            for s in spec.get("mcp_servers", [])
        ]

        # --- tool_refs (ToolRegistry) ---
        tool_refs: Dict[str, ToolRef] = {
            t["id"]: ToolRef(
                id=t["id"],
                path=t.get("path", ""),
                description=t.get("description", ""),
            )
            for t in spec.get("tools", [])
            if "id" in t
        }

        # --- endpoints (Application or LLMProxy) ---
        # Application kind: endpoints is a dict {id: {...}}
        # LLMProxy kind: endpoints is a list [{name: ..., api_base: ..., ...}]
        _raw_endpoints = spec.get("endpoints", {})
        if isinstance(_raw_endpoints, list):
            _raw_endpoints = {ep["name"]: ep for ep in _raw_endpoints if "name" in ep}
        endpoints: Dict[str, EndpointSpec] = {
            ep_id: EndpointSpec(
                url=ep.get("url", ep.get("api_base", "")),
                api_key_env=ep.get("api_key_env"),
                mcp_server_id=ep.get("mcp_server_id"),
                description=ep.get("description", ""),
            )
            for ep_id, ep in _raw_endpoints.items()
        }

        # --- token_refs (PersonalSecrets) ---
        token_refs: List[TokenRef] = [
            TokenRef(
                id=t["id"],
                api_key_env=t["api_key_env"],
                description=t.get("description", ""),
            )
            for t in spec.get("token_refs", [])
        ]

        # PersonalSecrets may also carry a proxy override block under spec.proxy
        # (already parsed above via proxy_raw — nothing extra needed)

        # --- stores (Datastore) ---
        stores: Dict[str, DatastoreSpec] = {
            store_id: DatastoreSpec(
                name=store_id,
                type=s.get("type", ""),
                uri=s.get("uri", ""),
                host=s.get("host", ""),
                port=int(s.get("port", 0)),
                path=s.get("path", ""),
                user=s.get("user", ""),
                password_env=s.get("password_env", ""),
                database=s.get("database", ""),
                description=s.get("description", ""),
                artifacts=[
                    ArtifactBinding(
                        kind=a.get("kind", ""),
                        ops=list(a.get("ops", [])),
                    )
                    for a in s.get("artifacts", [])
                ],
            )
            for store_id, s in spec.get("stores", {}).items()
        }

        # --- secret_provider_config (SecretsProvider) ----------------------
        secret_provider_config = None
        if kind == "SecretsProvider":
            secret_provider_config = {
                "provider": spec.get("provider", "env"),
                "params": spec.get("params") or {},
            }

        # --- tool_providers (ToolProvider) ----------------------------------
        tool_providers_raw: Dict[str, Dict[str, Any]] = {}
        if kind == "ToolProvider":
            tool_providers_raw = spec.get("tools", {})

        return cls(
            name=meta.get("name", "unnamed"),
            description=meta.get("description", ""),
            kind=kind,
            proxy=proxy,
            models=models,
            mcp_servers=mcp_servers,
            tool_refs=tool_refs,
            endpoints=endpoints,
            token_refs=token_refs,
            stores=stores,
            secret_provider_config=secret_provider_config,
            tool_providers=tool_providers_raw,
            _raw=data,
        )

    @classmethod
    def load(
        cls,
        source: Union[str, Path],
        _seen: Optional[FrozenSet[Path]] = None,
    ) -> "InfraManifest":
        """Load an infrastructure manifest from a YAML file path.

        All ``kind`` values under ``api_version: infra/v1`` are
        accepted.  ``kind: InfraBundle`` is resolved recursively — the
        returned object is always a fully-merged ``InfraManifest``.

        Args:
            source: path to any ``infra/v1`` YAML file.
            _seen:  internal — frozenset of already-resolved absolute paths,
                    used to detect circular ``InfraBundle`` references.
        """
        path = Path(source).resolve()
        seen: FrozenSet[Path] = (_seen or frozenset()) | {path}

        data = yaml.safe_load(path.read_text())
        api_version = data.get("apiVersion", "")
        kind = data.get("kind", "")
        _valid_api = {"infra/v1"}
        if api_version not in _valid_api:
            raise ValueError(
                f"{path}: expected api_version=infra/v1, "
                f"got {api_version!r}"
            )
        if kind not in _VALID_KINDS:
            raise ValueError(
                f"{path}: unsupported kind={kind!r}. "
                f"Valid values: {sorted(_VALID_KINDS)}"
            )

        # --- InfraBundle: resolve includes recursively, then merge -----------
        if kind == "InfraBundle":
            includes = data.get("spec", {}).get("includes", [])
            if not includes:
                logger.warning("[InfraBundle] %s: spec.includes is empty", path)
                return cls(name=data.get("metadata", {}).get("name", path.stem))

            parts: List[InfraManifest] = []
            for ref in includes:
                # Support both library:bundle references and relative paths
                if ":" in ref and "://" not in ref:
                    # Library bundle reference (e.g., "standard:openai")
                    # Use the same resolution logic as flavour manifests
                    from mas.runtime.manifest.flavour_manifest import _resolve_infra_ref
                    child = _resolve_infra_ref(ref, path)
                else:
                    # Relative path
                    child = (path.parent / ref).resolve()
                
                if child in seen:
                    raise ValueError(
                        f"[InfraBundle] circular reference detected: "
                        f"{path} → {child} (already in resolution chain)"
                    )
                logger.debug(
                    "[InfraBundle] %s includes %s",
                    path.name,
                    ref,
                )
                parts.append(cls.load(child, _seen=seen))

            merged = cls.merge(*parts)
            # Keep the bundle's own name / description
            meta = data.get("metadata", {})
            merged.name = meta.get("name", path.stem)
            merged.description = meta.get("description", merged.description)
            merged.kind = "InfraBundle"
            return merged

        # --- Leaf kinds: parse directly -------------------------------------
        return cls.from_dict(data)

    @classmethod
    def merge(cls, *manifests: "InfraManifest") -> "InfraManifest":
        """Merge multiple InfraManifest instances into one.

        Merge semantics:
        - ``proxy``: last non-empty api_base wins (allows personal override).
        - ``models.allowed``: union of all lists (order preserved, deduped).
        - ``models.defaults``: last non-None value wins per field.
        - ``mcp_servers``: lists are extended; later file replaces same ``id``.
        - ``endpoints``: dict merge; later file overrides earlier keys.
        - ``token_refs``: lists extended; later file replaces same ``id``.
        """
        if not manifests:
            return cls(name="empty")

        proxy = ProxySpec()
        allowed_seen: Dict[str, None] = {}  # ordered set via dict keys
        defaults = ModelDefaults()
        mcp_by_id: Dict[str, MCPServerSpec] = {}
        tool_ref_by_id: Dict[str, ToolRef] = {}
        endpoints: Dict[str, EndpointSpec] = {}
        stores: Dict[str, DatastoreSpec] = {}
        token_by_id: Dict[str, TokenRef] = {}
        secret_provider_config: Optional[Dict[str, Any]] = None
        tool_providers_merged: Dict[str, Dict[str, Any]] = {}

        mappings: Dict[str, str] = {}

        for m in manifests:
            if m.proxy.api_base:
                proxy = ProxySpec(
                    api_base=m.proxy.api_base,
                    api_key_env=m.proxy.api_key_env,
                )
            for model in m.models.allowed:
                allowed_seen[model] = None
            if m.models.defaults.llm is not None:
                defaults.llm = m.models.defaults.llm
            if m.models.defaults.embed is not None:
                defaults.embed = m.models.defaults.embed
            mappings.update(m.models.mappings)
            for s in m.mcp_servers:
                mcp_by_id[s.id] = s
            for t in m.tool_refs.values():
                tool_ref_by_id[t.id] = t
            endpoints.update(m.endpoints)
            stores.update(m.stores)
            for t in m.token_refs:
                token_by_id[t.id] = t
            if m.secret_provider_config is not None:
                secret_provider_config = m.secret_provider_config
            tool_providers_merged.update(m.tool_providers)

        return cls(
            name="+".join(m.name for m in manifests),
            kind="merged",
            proxy=proxy,
            models=ModelsSpec(
                allowed=list(allowed_seen.keys()),
                defaults=defaults,
                mappings=mappings,
            ),
            mcp_servers=list(mcp_by_id.values()),
            tool_refs=tool_ref_by_id,
            endpoints=endpoints,
            stores=stores,
            token_refs=list(token_by_id.values()),
            secret_provider_config=secret_provider_config,
            tool_providers=tool_providers_merged,
        )

    def validate_model(self, model: str, context: str = "") -> None:
        """Log a warning when ``model`` is not in the allowed list."""
        if not self.models.is_allowed(model):
            label = f" ({context})" if context else ""
            logger.warning(
                f"[InfraManifest] model '{model}'{label} is not in "
                f"{self.name}.models.allowed — request may be rejected by the proxy. "
                f"Allowed: {self.models.allowed}"
            )

    def resolve_tool(self, name: str, base_dir: "Path | None" = None) -> "Optional[Path]":
        """Resolve a logical tool-set name to an absolute file path.

        Looks up *name* in the ``ToolRegistry`` entries of this manifest.
        When found, returns the path resolved relative to *base_dir* (or as-is
        if already absolute).

        Returns ``None`` when the name is not registered.

        Args:
            name:     Logical tool-set name (e.g. ``sre-tools``).
            base_dir: Directory relative to which ``ToolRef.path`` is resolved.
                      Typically the MAS manifest directory.
        """
        ref = self.tool_refs.get(name)
        if ref is None or not ref.path:
            return None
        p = Path(ref.path)
        if base_dir is not None and not p.is_absolute():
            p = Path(base_dir) / p
        return p.resolve()
