"""FlavourManifest — deployment flavour spec for MAS manifest flavour/v1.

A flavour manifest captures *how* a MAS is deployed, independently of *what* it does.
It is the single source of truth for:

  - which LLM provider/endpoint/model to use
  - agent communication protocol and transport mode
  - which tool categories are enabled
  - mocking policy (offline test vs real LLM)
  - telemetry backend
  - (future) governance / policy attachment

Format (``flavour/v1``)::

    api_version: flavour/v1
    kind: Flavour
    metadata:
      name: local
      description: Local dev with real LLM via OpenAI-compatible proxy

    # Preferred pattern — all infra coordinates come from the bundle:
    spec:
      infra_refs: [team:base]    # resolves api_base, api_key_env, model defaults
      llm:
        provider: openai           # openai | mock  (type hint only)
        temperature: 0.7
        max_tokens: 2000
      skills:
        backend: llamaindex
        embed_model: bedrock/amazon.titan-embed-text-v2:0
      agent_comm:
        protocol: a2a-slim
        mode: local
        emulation: true
      tools:
        mcp_enabled: false
        allowed: ["*"]
      mocking:
        enabled: false
      telemetry:
        backend: file
        path: logs/

Architecture — concern ownership::

    kind: Agent        spec.models     → WHAT model this agent should use
    infra/v1 LLMProxy  spec.proxy      → WHERE the endpoint is (api_base, api_key_env)
    infra/v1 LLMProxy  spec.models     → WHICH models are available / defaults
    kind: Flavour      spec.infra_refs → POINTER to the infra bundle
    kind: Flavour      spec.llm        → HOW to call the provider (temperature, …)

The flavour never declares api_base or model directly — these are resolved
from infra_refs at load time and merged into ``manifest.llm``.
"""

from __future__ import annotations

import logging
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

import yaml

from mas.runtime.manifest.infra_manifest import InfraManifest
from mas.runtime.manifest.validator import FlavourManifestValidator

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Sub-sections
# ---------------------------------------------------------------------------


@dataclass
class ProviderSpec:
    """Declarative model provider — a single endpoint+model bundle the runtime
    can pick for LLM calls or skill embeddings.

    Flavour YAML example::

        spec:
          providers:
            - id: team-proxy
              api_base: https://llm-proxy.prod.outshift.ai/v1
              api_key_env: OPENAI_API_KEY
              locality: remote
              cost_tier: paid
              priority: 10
              llm_model: vertex_ai/gemini-3-pro-preview
              embed_model: bedrock/amazon.titan-embed-text-v2:0
            - id: ollama-local
              api_base: http://localhost:11434/v1
              api_key_env: ""          # Ollama needs no key
              locality: local
              cost_tier: free
              priority: 20            # used only when prefer_local is false
              llm_model: qwen2.5:latest
              embed_model: nomic-embed-text:latest

    Selection rules (``FlavourManifest.select_provider``):

    * ``prefer_local: true`` in ``spec`` → local providers are tried first
      (re-ordered by priority within each locality tier).
    * Availability is checked lazily and cached; an unavailable provider is
      skipped and the next one is tried.
    * Falls back to ``spec.llm`` / ``spec.skills`` when ``providers`` is empty
      (backward compat).
    """

    id: str = ""
    api_base: Optional[str] = None
    api_key_env: str = "OPENAI_API_KEY"
    locality: str = "remote"   # local | remote
    cost_tier: str = "paid"    # free | paid
    priority: int = 0          # lower = preferred within same locality tier
    llm_model: Optional[str] = None
    embed_model: Optional[str] = None
    # Cached availability — None = not yet checked
    _available: Optional[bool] = field(default=None, compare=False, repr=False)

    def is_available(self, timeout: float = 1.0) -> bool:
        """Check whether this provider's endpoint is reachable.

        For Ollama (``localhost:11434``) a ``GET /api/tags`` is attempted.
        For all other endpoints the method returns ``True`` optimistically
        (remote proxy failures surface on the first real call instead).

        Result is cached on the instance after the first check.
        """
        if self._available is not None:
            return self._available
        if not self.api_base:
            self._available = False
            return False
        # Only probe Ollama's localhost endpoint — remote proxies are assumed up.
        if "localhost:11434" in self.api_base or "127.0.0.1:11434" in self.api_base:
            try:
                base = self.api_base.rstrip("/")
                # Strip /v1 suffix to reach Ollama's native /api/tags
                ollama_root = base[:-3] if base.endswith("/v1") else base
                req = urllib.request.Request(
                    f"{ollama_root}/api/tags",
                    headers={"Accept": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    self._available = resp.status == 200
            except Exception:
                self._available = False
        else:
            self._available = True
        return self._available

    def has_capability(self, capability: str) -> bool:
        """Return True if this provider can serve *capability* ('llm' or 'embed')."""
        if capability == "llm":
            return bool(self.llm_model)
        if capability == "embed":
            return bool(self.embed_model)
        return False


@dataclass
class LLMSpec:
    """LLM access configuration."""
    provider: str = "openai"
    model: Optional[str] = None
    api_base: Optional[str] = None
    api_key_env: str = "OPENAI_API_KEY"
    temperature: float = 0.7
    max_tokens: int = 2000


@dataclass
class AgentSkillsSpec:
    """Skills and RAG configuration for agents.

    ``backend`` selects the SkillPlugin implementation used at runtime:

    - ``llamaindex`` — vector-store RAG via llama-index (requires ``embed_model``
      and the ``[all]`` extras).  Use in real deployments.
    - ``keyword``    — pure keyword/stem retrieval, no extra dependencies.
      Use in mocked / offline flavours.
    - ``auto``       — (default) use ``llamaindex`` when ``embed_model`` is set
      *and* llama-index is installed, fall back to ``keyword`` otherwise.

    ``embed_model`` is only relevant when ``backend`` is ``llamaindex`` or ``auto``.
    The embedding endpoint reuses ``spec.llm.api_base`` and ``spec.llm.api_key_env``
    unless explicit overrides are provided here.
    """
    backend: str = "auto"   # llamaindex | keyword | auto
    embed_model: Optional[str] = None
    # Optional overrides — default to None (falls back to spec.llm values)
    embed_api_base: Optional[str] = None
    embed_api_key_env: Optional[str] = None


@dataclass
class AgentCommSpec:
    """Agent-to-agent communication protocol.

    ``protocol`` selects the transport implementation:

    - ``a2a-slim`` — lightweight in-process message bus (default)
    - ``grpc``     — full gRPC transport over Unix sockets or TCP
    - ``hybrid``   — local in-process for embedded agents, gRPC for remotes

    ``agents`` maps agent ids to their socket/TCP addresses when ``protocol``
    is ``grpc`` or ``hybrid``.  Agents not listed here are treated as local.

    Flavour YAML example::

        spec:
          agent_comm:
            protocol: hybrid
            mode: remote
            agents:
              risk:  unix:///tmp/mas/risk.sock
              comms: unix:///tmp/mas/comms.sock
    """
    protocol: str = "a2a-slim"   # a2a-slim | grpc | hybrid
    mode: str = "local"          # local | remote
    emulation: bool = True
    # agent_id → address (unix:// or host:port) — used by grpc / hybrid modes
    agents: Dict[str, str] = field(default_factory=dict)


@dataclass
class ToolsSpec:
    """Tool access policy."""
    mcp_enabled: bool = False
    allowed: List[str] = field(default_factory=lambda: ["*"])


@dataclass
class MockingSpec:
    """Mocking policy — overrides LLM spec when enabled."""
    enabled: bool = False


@dataclass
class TelemetrySpec:
    """Telemetry backend config."""
    backend: str = "file"
    path: str = "logs/"


@dataclass
class ObservabilitySpec:
    """Agent observability / tracing backend.

    ``backend`` choices:
    - ``otel_sdk``    — in-process OTel via standard SDK.  Writes spans as
                        JSON lines to ``<run_folder>/<output_path>/traces.jsonl``.
    - ``ioa_observe`` — emit spans via ioa_observe SDK (requires the
                        ``ioa_observe`` package).  Also supports in-process
                        file export via ``output_path``.
    - ``none``        — disable (default)

    ``output_path``        Relative path inside the run folder where span files
                           are written (e.g. ``traces/otel``).  The plugin
                           creates the directory.  ``None`` = file export off.

    ``otlp_endpoint_env``  Name of the env var that holds the live OTLP HTTP
                           endpoint (e.g. ``OTEL_ENDPOINT``).  The value is
                           resolved at runtime and passed to the plugin
                           constructor — the YAML never contains credentials.

    ``trace_content``      When ``False``, suppress input/output attribute
                           capture in ioa_observe spans (default ``True``).
    """
    backend: str = "none"
    service_name: str = "agent"
    output_path: Optional[str] = None
    otlp_endpoint_env: Optional[str] = None
    trace_content: bool = True


# ---------------------------------------------------------------------------
# Infra-ref resolution
# ---------------------------------------------------------------------------


def _resolve_infra_ref(ref: str, flavour_path: Path) -> Path:
    """Resolve a single ``infra_refs`` entry to an absolute file path.

    Three resolution strategies, tried in order:

    1. **``manifest_libraries`` in ``mas-workspace.yaml``** (workspace override)::

          manifest_libraries:
            team: path/to/my-infra

          infra_refs:
            - team:base          → path/to/my-infra/base.yaml

    2. **Package-bundled libs** (auto-registered, no config needed).
       Any installed package whose Python name is ``mas.ctl`` (i.e. ``mas-ctl``
       is installed) exposes a ``libs/`` directory.  ``team:base`` resolves to
       ``mas.ctl.libs.team/base.yaml`` without any ``manifest_libraries`` entry.

    3. **Relative path** (legacy fallback)::

          infra_refs:
            - ../../../../config/infra/base.yaml
    """
    if ":" in ref and "://" not in ref and not Path(ref).is_absolute():
        lib_name, _, sub_path = ref.partition(":")
        if not sub_path.endswith(".yaml"):
            sub_path = sub_path + ".yaml"

        # 1. Check manifest_libraries in the nearest mas-workspace.yaml.
        from mas.runtime.workspace_config import WorkspaceConfig  # noqa: PLC0415
        ws = WorkspaceConfig.load(start=flavour_path.parent)
        lib_roots: dict = ws._data.get("manifest_libraries", {})
        if lib_name in lib_roots and ws._path is not None:
            lib_base = (ws._path / lib_roots[lib_name]).resolve()
            return (lib_base / sub_path).resolve()

        # 2. Fallback to package-bundled libs (e.g. mas-ctl ships infra libs/).
        import contextlib, importlib.resources  # noqa: PLC0415, E401
        for pkg in ("mas.ctl",):
            with contextlib.suppress(Exception):
                resource = importlib.resources.files(pkg) / "libs" / lib_name / sub_path
                with importlib.resources.as_file(resource) as p:
                    if p.exists():
                        return Path(p)

        raise FileNotFoundError(
            f"infra_ref '{ref}': library '{lib_name}' was not found in "
            f"manifest_libraries (mas-workspace.yaml) and is not bundled in "
            f"any installed package libs/. "
            f"Add manifest_libraries: {{{lib_name}: path/to/dir}} or install "
            f"a package that provides it."
        )
    # Legacy: resolve relative to the flavour file's directory.
    return (flavour_path.parent / ref).resolve()


# ---------------------------------------------------------------------------
# FlavourManifest
# ---------------------------------------------------------------------------


@dataclass
class FlavourManifest:
    """Parsed representation of a ``flavour/v1`` YAML file."""

    name: str
    description: str = ""
    llm: LLMSpec = field(default_factory=LLMSpec)
    skills: AgentSkillsSpec = field(default_factory=AgentSkillsSpec)
    agent_comm: AgentCommSpec = field(default_factory=AgentCommSpec)
    tools: ToolsSpec = field(default_factory=ToolsSpec)
    mocking: MockingSpec = field(default_factory=MockingSpec)
    telemetry: TelemetrySpec = field(default_factory=TelemetrySpec)
    observability: ObservabilitySpec = field(default_factory=ObservabilitySpec)
    # Declarative provider list — optional multi-provider setup.
    # When non-empty, ``select_provider()`` is used instead of ``spec.llm``.
    providers: List[ProviderSpec] = field(default_factory=list)
    # When True, local providers are preferred over remote ones regardless of
    # their declared priority.  Useful for local / offline flavours.
    prefer_local: bool = False
    # Free-form deployment config (infrastructure URLs, non-secret keys, etc.).
    # These are declarative values injected at deployment time, NOT env vars.
    # Examples: aether_api_url, arangodb_url, ndt_mcp_url, a2a_slim_endpoint
    config: Dict[str, Any] = field(default_factory=dict)

    # Tool providers — maps semantic tool names to implementation bindings.
    # The agent manifest references tools by name (``tools: [calculator]``);
    # the flavour says *how* each tool is served.
    #
    # Example::
    #
    #     tool_providers:
    #       calculator:
    #         kind: python
    #         module: mas.runtime.tools.calculator_tool
    #       filesystem:
    #         kind: mcp
    #         url: http://localhost:8081
    #
    tool_providers: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    # Declarative plugin list — arbitrary plugins loaded by module_path + class_name.
    # Each entry: {module_path, class_name, config?, name?}
    # Use this for plugins that don't map to a high-level FlavourManifest field
    # (e.g. memory, compaction, checkpoint, governance, trace).
    plugins: List[Dict[str, Any]] = field(default_factory=list)

    # Optional reference to an infra/v1 manifest (formerly oasf.infra/v1alpha1).
    # When set, api_base and api_key_env are inherited from infra.proxy when
    # not explicitly declared in spec.llm.  Model names are validated against
    # infra.models.allowed at load time (warn-only, not a hard failure).
    infra: Optional[InfraManifest] = field(default=None, repr=False)

    # Raw dict for forward-compat (unrecognised fields preserved)
    _raw: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "FlavourManifest":
        """Build from a parsed YAML/JSON dict."""
        meta = data.get("metadata", {})
        spec = data.get("spec", {})

        llm_raw = spec.get("llm", {})
        skills_raw = spec.get("skills", {})
        comm_raw = spec.get("agent_comm", {})
        tools_raw = spec.get("tools", {})
        mock_raw = spec.get("mocking", {})
        telem_raw = spec.get("telemetry", {})
        obs_raw = spec.get("observability", {})
        config_raw = spec.get("config", {})
        tool_providers_raw = spec.get("tool_providers", {})

        providers_raw = spec.get("providers", [])
        providers = [
            ProviderSpec(
                id=p.get("id", ""),
                api_base=p.get("api_base"),
                api_key_env=p.get("api_key_env", "OPENAI_API_KEY"),
                locality=p.get("locality", "remote"),
                cost_tier=p.get("cost_tier", "paid"),
                priority=int(p.get("priority", 0)),
                llm_model=p.get("llm_model"),
                embed_model=p.get("embed_model"),
            )
            for p in (providers_raw or [])
        ]

        return cls(
            name=meta.get("name", "unnamed"),
            description=meta.get("description", ""),
            llm=LLMSpec(
                provider=llm_raw.get("provider", "openai"),
                model=llm_raw.get("model"),
                api_base=llm_raw.get("api_base"),
                api_key_env=llm_raw.get("api_key_env", "OPENAI_API_KEY"),
                temperature=float(llm_raw.get("temperature", 0.7)),
                max_tokens=int(llm_raw.get("max_tokens", 2000)),
            ),
            skills=AgentSkillsSpec(
                backend=skills_raw.get("backend", "auto"),
                embed_model=skills_raw.get("embed_model"),
                embed_api_base=skills_raw.get("embed_api_base"),
                embed_api_key_env=skills_raw.get("embed_api_key_env"),
            ),
            agent_comm=AgentCommSpec(
                protocol=comm_raw.get("protocol", "a2a-slim"),
                mode=comm_raw.get("mode", "local"),
                emulation=comm_raw.get("emulation", True),
                agents=comm_raw.get("agents") or {},
            ),
            tools=ToolsSpec(
                mcp_enabled=tools_raw.get("mcp_enabled", False),
                allowed=tools_raw.get("allowed", ["*"]),
            ),
            mocking=MockingSpec(
                enabled=mock_raw.get("enabled", False),
            ),
            telemetry=TelemetrySpec(
                backend=telem_raw.get("backend", "file"),
                path=telem_raw.get("path", "logs/"),
            ),
            observability=ObservabilitySpec(
                backend=obs_raw.get("backend", "none"),
                service_name=obs_raw.get("service_name", "agent"),
                output_path=obs_raw.get("output_path"),
                otlp_endpoint_env=obs_raw.get("otlp_endpoint_env"),
                trace_content=bool(obs_raw.get("trace_content", True)),
            ),
            config=config_raw if isinstance(config_raw, dict) else {},
            tool_providers=tool_providers_raw if isinstance(tool_providers_raw, dict) else {},
            plugins=list(spec.get("plugins") or []),
            providers=providers,
            prefer_local=bool(spec.get("prefer_local", False)),
            _raw=data,
        )

    @classmethod
    def load(
        cls,
        source: Union[str, Path],
        *,
        validate: bool = True,
    ) -> "FlavourManifest":
        """Load a flavour manifest from a YAML file path.

        If ``spec.infra_ref`` is present the referenced ``infra/v1``
        manifest is loaded and its proxy settings are used as defaults for any
        ``spec.llm`` field not explicitly declared in the flavour.  Model names
        are validated against ``infra.models.allowed`` with a warning.

        Args:
            source: Path to the flavour YAML file.
            validate: When ``True`` (default), enforce model/access separation
                rules (``model:`` must not appear in ``spec.llm``).
        """
        path = Path(source).resolve()
        data = yaml.safe_load(path.read_text())
        api_version = data.get("apiVersion", "")
        kind = data.get("kind", "")
        _valid_api = {"flavour/v1"}
        if api_version not in _valid_api or kind != "Flavour":
            raise ValueError(
                f"{path}: expected api_version=flavour/v1 kind=Flavour, "
                f"got api_version={api_version!r} kind={kind!r}"
            )

        FlavourManifestValidator.validate(data, source=str(path), strict=validate)

        manifest = cls.from_dict(data)

        # --- Infra resolution --------------------------------------------------
        # Support infra_refs (list, preferred) and infra_ref (single, legacy).
        spec_raw = data.get("spec", {})
        infra_refs: list = spec_raw.get("infra_refs", [])
        infra_ref_single = spec_raw.get("infra_ref")
        if infra_ref_single and not infra_refs:
            infra_refs = [infra_ref_single]

        # --- Local infra auto-discovery ------------------------------------
        # Scan standard paths relative to the flavour file for additional
        # infra manifests.  This allows a project to drop an ``infra/``
        # folder next to its ``flavours/`` folder (or as a sibling of the
        # agent manifest) and have tool providers, datastores, etc. picked
        # up automatically — no explicit ``infra_refs`` entry needed.
        #
        # Search order (appended after explicit infra_refs):
        #   1. <flavour_dir>/../infra/*.yaml   (e.g. tutorials/03/infra/)
        #   2. <flavour_dir>/infra/*.yaml       (rarely used, for completeness)
        _local_infra_dirs = [
            path.parent.parent / "infra",   # <project>/infra/  (typical)
            path.parent / "infra",           # <project>/flavours/infra/
        ]
        for _lid in _local_infra_dirs:
            if _lid.is_dir():
                for _f in sorted(_lid.glob("*.yaml")):
                    infra_refs.append(str(_f))
                    logger.debug("[FlavourManifest] auto-discovered local infra: %s", _f)

        if infra_refs:
            loaded = []
            for ref in infra_refs:
                infra_path = _resolve_infra_ref(ref, path)
                try:
                    loaded.append(InfraManifest.load(infra_path))
                except Exception as exc:
                    logger.warning("[FlavourManifest] could not load infra_ref '%s': %s", ref, exc)

            if loaded:
                infra = InfraManifest.merge(*loaded) if len(loaded) > 1 else loaded[0]
                manifest.infra = infra

                # Wire secret provider if configured in infra
                if infra.secret_provider_config:
                    from mas.runtime.secrets import SecretProvider, set_provider  # noqa: PLC0415
                    set_provider(SecretProvider.from_config(infra.secret_provider_config))

                # Inherit proxy settings where the flavour left them unset
                if not manifest.llm.api_base and infra.proxy.api_base:
                    manifest.llm.api_base = infra.proxy.api_base
                if manifest.llm.api_key_env == "OPENAI_API_KEY" and infra.proxy.api_key_env:
                    manifest.llm.api_key_env = infra.proxy.api_key_env

                # Apply infra defaults for unset model fields
                if not manifest.llm.model and infra.models.defaults.llm:
                    manifest.llm.model = infra.models.defaults.llm
                if not manifest.skills.embed_model and infra.models.defaults.embed:
                    manifest.skills.embed_model = infra.models.defaults.embed

                # Map Application endpoints into config dict for backward compat.
                # e.g. endpoints["aether_api"] → config["aether_api_url"] + config["aether_api_key_env"]
                for ep_id, ep in infra.endpoints.items():
                    if f"{ep_id}_url" not in manifest.config:
                        manifest.config[f"{ep_id}_url"] = ep.url
                    if ep.api_key_env and f"{ep_id}_key_env" not in manifest.config:
                        manifest.config[f"{ep_id}_key_env"] = ep.api_key_env

                # Validate model names against allowed list (warn-only)
                if manifest.llm.model:
                    infra.validate_model(manifest.llm.model, context="spec.llm.model")
                if manifest.skills.embed_model:
                    infra.validate_model(manifest.skills.embed_model, context="spec.skills.embed_model")

                # Merge tool_providers from infra (infra provides defaults,
                # flavour-level entries override).
                if infra.tool_providers:
                    merged_tp = dict(infra.tool_providers)
                    merged_tp.update(manifest.tool_providers)
                    manifest.tool_providers = merged_tp

                logger.debug(
                    f"[FlavourManifest] infra merged: {infra.name} "
                    f"(proxy={bool(infra.proxy.api_base)}, "
                    f"mcp_servers={len(infra.mcp_servers)}, "
                    f"endpoints={list(infra.endpoints.keys())}, "
                    f"tool_providers={list(infra.tool_providers.keys())})"
                )

        return manifest

    @property
    def use_mock(self) -> bool:
        """True when this flavour disables real LLM calls."""
        return self.mocking.enabled

    @property
    def has_llm(self) -> bool:
        """True when the flavour provides LLM configuration (model or api_base)."""
        return bool(self.llm.model or self.llm.api_base)

    def select_provider(self, capability: str) -> Optional["ProviderSpec"]:
        """Return the highest-priority available provider for *capability*.

        Args:
            capability: ``'llm'`` or ``'embed'``.

        Selection order:
        1. Filter to providers that declare the capability.
        2. Check availability (lazy, cached per-provider).
        3. If ``prefer_local`` is True, sort local providers before remote.
        4. Within each tier, sort by ``priority`` (lower first).
        5. Return the first one, or ``None`` when none are available.

        Returns ``None`` when the providers list is empty (callers use
        ``spec.llm`` / ``spec.skills`` directly for backward compat).
        """
        if not self.providers:
            return None

        candidates = [
            p for p in self.providers
            if p.has_capability(capability) and p.is_available()
        ]
        if not candidates:
            logger.warning(
                "[FlavourManifest] no available provider for capability=%s "
                "(flavour=%s) — falling back to spec.llm",
                capability, self.name,
            )
            return None

        def _sort_key(p: ProviderSpec) -> tuple:
            # When prefer_local: local=0, remote=1; otherwise all treated equally.
            locality_tier = (0 if p.locality == "local" else 1) if self.prefer_local else 0
            return (locality_tier, p.priority)

        candidates.sort(key=_sort_key)
        chosen = candidates[0]
        logger.debug(
            "[FlavourManifest] selected provider %s (locality=%s cost=%s) for %s",
            chosen.id, chosen.locality, chosen.cost_tier, capability,
        )
        return chosen
