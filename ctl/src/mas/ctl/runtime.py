"""MasRuntime — multi-agent system runtime.

Lives in ``mas-ctl`` because it is orchestration-layer code (wires agents
together, drives the main loop, manages sessions).  It is intentionally
separate from ``agent-runtime`` which is a single-agent execution engine
deployed to production independently.

Programmatic entry point (preferred — use ``_runner.execute_run_mas`` for
CLI-style calls that also handle env, flavour, patches and run sessions)::

    from mas.ctl.runtime import MasRuntime

    runtime = MasRuntime(config, "path/to/mas.yaml", flavour=flavour_obj)
    result  = runtime.run(prompt="Your question")
"""
from __future__ import annotations

import importlib
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from mas.runtime.runtime import AgentRuntime
from mas.runtime.config import resolve_ref
from mas.runtime.control_protocol import AgentState
from mas.runtime.control import FileBasedControlPlane
from mas.runtime.contracts.plugin_factory import PluginFactory
from mas.runtime.contracts.dp_factory import DPFactory

logger = logging.getLogger(__name__)


class MasRuntime:
    """Multi-agent system runtime.

    Brings together config, agents, transport, and orchestration.
    MCP and other protocol integrations are handled ONLY via plugins.

    The optional *flavour* argument accepts a
    ``mas.runtime.manifest.flavour_manifest.FlavourManifest`` instance that
    governs deployment-level concerns (LLM endpoint, transport mode, mocking
    policy, telemetry backend) independently of the per-agent structural
    manifests.  When provided, its ``spec.llm`` block is the authoritative
    source for model/endpoint/key; per-agent ``llm_model`` fields are used as
    fallback only when the flavour declares no model.
    """

    def __init__(
        self,
        config: Dict[str, Any],
        config_path: str,
        flavour: "Any | None" = None,
        run_output_dir: Optional[str] = None,
    ) -> None:
        base_dir = Path(config_path).parent

        # Telemetry path resolution (from config, overridable via env)
        telemetry_cfg = config.get("mas", {}).get("telemetry", {}).get("path", "output/events.jsonl")
        telemetry_override = os.getenv("MAS_TELEMETRY_PATH", "").strip()
        # run_output_dir: prefer explicit constructor param; fall back to env var for
        # subprocess / legacy callers that still set RUN_OUTPUT_DIR.
        run_output_dir = run_output_dir or os.getenv("RUN_OUTPUT_DIR", "").strip() or ""
        if telemetry_override:
            telemetry_path = Path(telemetry_override)
            if not telemetry_path.is_absolute():
                telemetry_path = base_dir / telemetry_path
        elif run_output_dir:
            telemetry_path = Path(run_output_dir) / "traces" / "events.jsonl"
        else:
            telemetry_path = base_dir / telemetry_cfg

        feed_path_value = config.get("mas", {}).get("ui_feed_path") or os.getenv("UI_FEED_PATH")
        if feed_path_value:
            feed_path = Path(feed_path_value).expanduser()
            if not feed_path.is_absolute():
                feed_path = base_dir / feed_path
            # UI_FEED_PATH may be a root directory (e.g. "lab-output/").
            # In that case resolve the per-run file from RUN_OUTPUT_DIR.
            if feed_path.suffix != ".jsonl" or feed_path.is_dir():
                if run_output_dir:
                    feed_path = Path(run_output_dir) / "logs" / "ui_feed.jsonl"
                else:
                    feed_path = feed_path / "logs" / "ui_feed.jsonl"
        elif run_output_dir:
            # Default: when a run directory is provided, agent logs always land
            # in <run_dir>/logs/ — no external env var required.
            feed_path = Path(run_output_dir) / "logs" / "ui_feed.jsonl"
        else:
            feed_path = None

        # Recorder: NullRecorder when MAS_NO_LOG=1, otherwise EventRecorder.
        _no_log = os.getenv("MAS_NO_LOG", "").strip() in ("1", "true", "yes")
        if _no_log:
            self.recorder = PluginFactory.create("mas.plugin.observability.null_recorder")
            logger.debug("Event recording disabled (MAS_NO_LOG=1)")
        else:
            self.recorder = PluginFactory.create(
                "mas.plugin.observability.recorder",
                output_path=telemetry_path,
                feed_path=feed_path,
            )

        self.config = config
        self.base_dir = base_dir
        self.flavour = flavour
        self._run_output_dir: Optional[str] = run_output_dir  # for observability path resolution

        # Pass run_dir explicitly — FileBasedControlPlane no longer needs to
        # fall back to os.getenv("RUN_OUTPUT_DIR") when called from MasRuntime.
        self.control = FileBasedControlPlane(
            Path(run_output_dir) if run_output_dir else self.base_dir / "output",
        )
        self.middleware = PluginFactory.create(
            "mas.plugin.observability.middleware",
            handlers=self._build_middleware(config),
        )
        # Discover third-party design patterns declared via entry_points.
        DPFactory.discover()
        self.agents = self._build_agents(config, base_dir, flavour)
        # Transport as plugin — protocol driven by flavour.agent_comm.protocol
        self.bus = self._build_transport(flavour)
        self.bus.attach_mas(self.agents)
        for agent in self.agents.values():
            agent.a2a_bus = self.bus

        # Main-loop contract — execution topology (simple vs supervisor…)
        self.main_loop = self._build_main_loop(config)

    def is_enabled(self, key: str, default: bool = False) -> bool:
        capabilities = self.config.get("capabilities", {})
        return bool(capabilities.get(key, default))

    def subscribe_eval_normalizer(self, normalizer: "Any") -> None:
        """Attach a live evaluation normalizer to all agents.

        Called by mas-lab (demo server, benchmark pipeline) **after** the
        runtime is constructed but **before** ``run()`` is called.  The
        normalizer receives raw hook events from every agent in real-time.

        The ``normalizer`` must implement the ``BasePlugin`` interface.
        Callers are responsible for wiring their eval plugin into it::

            from mas.lab.evaluation.manifold import JsonlNormalizer
            from my_app.evaluations.ioc_eval_plugin import IoCEvalPlugin

            eval_plugin = IoCEvalPlugin()
            normalizer = JsonlNormalizer()
            normalizer.subscribe(eval_plugin)
            runtime.subscribe_eval_normalizer(normalizer)
        """
        for agent in self.agents.values():
            agent.register_plugin(normalizer, name="live_eval", priority=-1)
        logger.debug("Live eval normalizer attached to %d agents", len(self.agents))

    def build_task(self, prompt: str | None, prompt_ref_id: str | None, session_id: str | None = None) -> Dict[str, Any]:
        task: Dict[str, Any] = {}
        if prompt_ref_id:
            task["prompt_ref"] = {"id": prompt_ref_id}
        if prompt:
            task["prompt"] = prompt
        if session_id:
            task["session_id"] = session_id
        return task

    def _build_transport(self, flavour: Optional["Any"]) -> Any:
        """Construct the correct transport plugin from *flavour.agent_comm*.

        Protocol mapping:
        - ``a2a-slim`` / ``local`` / unset → :class:`LocalTransportPlugin`
        - ``grpc``   → :class:`GRPCTransportPlugin` (requires grpcio)
        - ``hybrid`` → :class:`HybridTransportPlugin` (local + selective gRPC)
        """
        if flavour is None:
            logger.debug("[transport] no flavour → LocalTransportPlugin")
            return PluginFactory.create("mas.plugin.transport.local")

        protocol = (flavour.agent_comm.protocol or "a2a-slim").lower()
        addresses: Dict[str, str] = dict(flavour.agent_comm.agents or {})

        if protocol == "grpc":
            try:
                bus = PluginFactory.create("mas.plugin.transport.grpc")
                for agent_id, addr in addresses.items():
                    bus.register_agent(agent_id, addr)  # type: ignore[attr-defined]
                logger.debug(f"[transport] GRPCTransportPlugin (agents={list(addresses)})")
                return bus
            except ImportError:
                logger.warning(
                    "[transport] grpcio not installed — falling back to LocalTransportPlugin. "
                    "Install with: pip install 'agent-runtime[grpc]'"
                )
                return PluginFactory.create("mas.plugin.transport.local")

        if protocol == "hybrid":
            try:
                hybrid = PluginFactory.create("mas.plugin.transport.hybrid")
                for agent_id, addr in addresses.items():
                    hybrid.register_remote(agent_id, addr)
                logger.debug(f"[transport] HybridTransportPlugin (remotes={list(addresses)})")
                return hybrid
            except ImportError:
                logger.warning(
                    "[transport] grpcio not installed — falling back to LocalTransportPlugin. "
                    "Install with: pip install 'agent-runtime[grpc]'"
                )
                return PluginFactory.create("mas.plugin.transport.local")

        logger.debug("[transport] LocalTransportPlugin")
        return PluginFactory.create("mas.plugin.transport.local")

    def _build_middleware(self, config: Dict[str, Any]) -> List[Callable[[Dict[str, Any]], Dict[str, Any]]]:
        handlers: List[Callable[[Dict[str, Any]], Dict[str, Any]]] = []

        def check_abort(payload: Dict[str, Any]) -> Dict[str, Any]:
            temp_state = AgentState(
                agent_id=payload.get("agent_id", "unknown"),
                run_id="local",
                step_index=0,
            )
            self.control.check_signals(temp_state)
            return payload

        handlers.append(check_abort)

        def audit(payload: Dict[str, Any]) -> Dict[str, Any]:
            self.recorder.emit({"type": "audit", "payload": payload})
            return payload

        for item in config.get("middleware", []):
            if item["type"] == "audit":
                handlers.append(audit)
        return handlers

    def _build_agents(
        self,
        config: Dict[str, Any],
        base_dir: Path,
        flavour: "Any | None" = None,
    ) -> Dict[str, AgentRuntime]:
        agents = {}
        entry_agent_id = config.get("mas", {}).get("entry_agent")

        for agent_cfg in config.get("agents", []):
            agent_id = agent_cfg["id"]
            # Resolve artifact refs (optional — absent in OASF-loaded configs
            # where skills/tools are declared inline in the per-agent YAML).
            if agent_cfg.get("skills_ref"):
                agent_cfg["skills_ref"] = str(resolve_ref(base_dir, agent_cfg["skills_ref"]))
            # tools_ref is now a logical name resolved via InfraManifest.resolve_tool();
            # do NOT resolve it as a file path here.
            if agent_cfg.get("prompt_ref"):
                agent_cfg["prompt_ref"] = str(resolve_ref(base_dir, agent_cfg["prompt_ref"]))
            agent_cfg["skills_enabled"] = self.is_enabled("skills", True)

            agent = AgentRuntime(
                agent_id=agent_id,
                config=agent_cfg,
                recorder=self.recorder,
                middleware=self.middleware,
                control=self.control,
                is_entry_agent=(agent_id == entry_agent_id),
            )

            # Register essential plugins
            # 1. Prompt provider
            _role_instructions = agent_cfg.get("role_instructions", "")
            _instructions_ref = agent_cfg.get("role_instructions_ref", "")
            _system_prompt = agent_cfg.get("system_prompt", "")
            if _role_instructions or _instructions_ref or _system_prompt:
                from mas.runtime.assembly.builder import ManifestPromptProvider
                # Reconstruct the spec sub-dict that ManifestPromptProvider.fetch_prompt
                # uses, preserving the same resolution order it implements internally.
                _role_spec: dict = {}
                if _role_instructions:
                    _role_spec["instructions"] = _role_instructions
                if _instructions_ref:
                    _role_spec["instructions_ref"] = _instructions_ref
                _spec_dict: dict = {}
                if _role_spec:
                    _spec_dict["role"] = _role_spec
                if _system_prompt:
                    _spec_dict["system_prompt"] = _system_prompt
                # Use _agent_dir when available so instructions_ref paths are
                # resolved relative to the agent YAML, not the MAS manifest dir.
                _manifest_dir = agent_cfg.get("_agent_dir") or base_dir
                prompt_provider = ManifestPromptProvider(
                    {"spec": _spec_dict},
                    manifest_dir=_manifest_dir,
                )
                agent.register_plugin(prompt_provider, name="manifest_prompt_provider", priority=100)
            else:
                prompt_provider = PluginFactory.create("mas.plugin.prompt.file_provider", base_dir=base_dir)
                agent.register_plugin(prompt_provider, name="file_prompt_provider", priority=100)

            # 2. LLM/Model provider — resolution order:
            #    a) flavour.mocking.enabled          → MockModelAccess (no network)
            #    b) flavour.providers (non-empty)    → best available via select_provider()
            #    c) flavour.has_llm (model or api_base) → OpenAIModelAccess with flavour params
            #    d) agent_cfg["llm_model"]            → OpenAIModelAccess with per-agent params
            #    e) no model anywhere                → MockModelAccess (offline fallback)
            if flavour is not None and flavour.use_mock:
                llm_plugin = PluginFactory.create("mas.plugin.model.mock")
                agent.register_plugin(llm_plugin, name="mock_llm", priority=100)
                logger.debug(f"[{agent_id}] LLM: mock (flavour={flavour.name})")
            elif flavour is not None and (prov := flavour.select_provider("llm")):
                from mas.runtime.secrets import resolve_secret as _resolve_secret
                api_key = _resolve_secret(prov.api_key_env) if prov.api_key_env else ""
                if not api_key:
                    logger.warning(
                        "[%s] API key %r not resolved — LLM calls may fail "
                        "with 401 errors. Check env vars or secrets provider.",
                        agent_id, prov.api_key_env or "(none)",
                    )
                llm_plugin = PluginFactory.create("mas.plugin.model.openai", api_base=prov.api_base, api_key=api_key)
                agent_cfg["llm_model"] = prov.llm_model
                agent_cfg["llm_api_base"] = prov.api_base
                agent_cfg["llm_temperature"] = flavour.llm.temperature
                agent_cfg["llm_max_tokens"] = flavour.llm.max_tokens
                agent.register_plugin(llm_plugin, name="openai_llm", priority=100)
                logger.debug(
                    f"[{agent_id}] LLM: {prov.llm_model} @ {prov.api_base} "
                    f"(provider={prov.id} locality={prov.locality} flavour={flavour.name})"
                )
            elif flavour is not None and flavour.has_llm:
                from mas.runtime.secrets import resolve_secret as _resolve_secret
                api_key = _resolve_secret(flavour.llm.api_key_env)
                if not api_key:
                    logger.warning(
                        "[%s] API key %r not resolved — LLM calls may fail "
                        "with 401 errors. Check env vars or secrets provider.",
                        agent_id, flavour.llm.api_key_env,
                    )
                llm_plugin = PluginFactory.create(
                    "mas.plugin.model.openai",
                    api_base=flavour.llm.api_base,
                    api_key=api_key,
                )
                agent_cfg["llm_model"] = flavour.llm.model
                agent_cfg["llm_api_base"] = flavour.llm.api_base
                agent_cfg["llm_temperature"] = flavour.llm.temperature
                agent_cfg["llm_max_tokens"] = flavour.llm.max_tokens
                agent.register_plugin(llm_plugin, name="openai_llm", priority=100)
                logger.debug(f"[{agent_id}] LLM: {flavour.llm.model} @ {flavour.llm.api_base} (flavour={flavour.name})")
            else:
                llm_model = agent_cfg.get("llm_model")
                if llm_model:
                    llm_plugin = PluginFactory.create(
                        "mas.plugin.model.openai",
                        api_base=agent_cfg.get("llm_api_base"),
                    )
                    agent.register_plugin(llm_plugin, name="openai_llm", priority=100)
                    logger.debug(
                        f"[{agent_id}] LLM: {llm_model} @ {agent_cfg.get('llm_api_base', 'default')} "
                        f"(api_key_env={agent_cfg.get('api_key_env', 'OPENAI_API_KEY')})"
                    )
                else:
                    llm_plugin = PluginFactory.create("mas.plugin.model.mock")
                    agent.register_plugin(llm_plugin, name="mock_llm", priority=100)
                    logger.warning(
                        "[%s] No LLM model configured (no flavour.yaml, no llm_model in agent config). "
                        "Falling back to MockModelAccess — all LLM responses will be static/fake.",
                        agent_id,
                    )

            # 3. Design Pattern — DPFactory raises ValueError on unknown names.
            pattern_framework = agent_cfg.get("pattern_framework", "react")
            pattern_params = agent_cfg.get("pattern_params") or {}
            from mas.runtime.contracts.dp_factory import DPFactory
            try:
                pattern = DPFactory.create(pattern_framework, **pattern_params)
                agent.register_plugin(pattern, name=f"pattern_{pattern_framework}", priority=50)
            except Exception as dp_exc:
                logger.error(
                    "[%s] could not load DP '%s': %s",
                    agent_id, pattern_framework, dp_exc, exc_info=True,
                )

            # 4a. Legacy tool provider
            tools_ref = agent_cfg.get("tools_ref", "")
            if tools_ref:
                resolved_tools_path: str = ""
                if flavour is not None and flavour.infra is not None:
                    resolved = flavour.infra.resolve_tool(tools_ref, base_dir)
                    if resolved is not None:
                        resolved_tools_path = str(resolved)
                    else:
                        logger.warning(
                            "[%s] tools_ref %r not found in InfraManifest ToolRegistry —"
                            " no tools loaded (register it in kind: ToolRegistry).",
                            agent_id, tools_ref,
                        )
                else:
                    logger.warning(
                        "[%s] tools_ref %r: no infra manifest available —"
                        " no tools loaded (add a ToolRegistry to your infra bundle).",
                        agent_id, tools_ref,
                    )
                if resolved_tools_path:
                    tool_provider = PluginFactory.create(
                        "mas.plugin.tool.local_provider",
                        tools_ref=resolved_tools_path,
                    )
                    agent.register_plugin(tool_provider, name="local_tools", priority=60)

            # 4b. OASF spec_tools
            spec_tools = agent_cfg.get("spec_tools")
            if spec_tools is not None:
                # Resolve semantic tool names (strings) via flavour tool_providers,
                # same as the standalone AgentBuilder does in _from_parsed_manifest.
                _string_tools = [t for t in spec_tools if isinstance(t, str)]
                _dict_tools = [t for t in spec_tools if isinstance(t, dict)]
                if _string_tools:
                    _providers = getattr(flavour, "tool_providers", {}) if flavour else {}
                    from mas.runtime.assembly.builder import _resolve_tool_contract
                    for _tname in _string_tools:
                        _tp = _providers.get(_tname)
                        if not _tp:
                            from mas.runtime.tools import resolve_standard_tool
                            _tp = resolve_standard_tool(_tname)
                            if _tp:
                                logger.debug(
                                    "[%s] Resolved tool '%s' from standard library → %s",
                                    agent_id, _tname, _tp["module"],
                                )
                        if _tp:
                            _contract = _resolve_tool_contract(_tname, _tp, base_dir)
                            _dict_tools.append({
                                "module_path": _tp.get("module"),
                                "class_name": _tp.get("class_name"),
                                "params": _tp.get("params", {}),
                                "_tool_contract": _contract,
                            })
                        else:
                            logger.warning(
                                "[%s] Tool '%s' not found in tool_providers or standard library — skipped",
                                agent_id, _tname,
                            )
                    spec_tools = _dict_tools
                tools_remove: set = set(agent_cfg.get("tools_remove") or [])
                if tools_remove and spec_tools:
                    def _tool_entry_name(t) -> str | None:
                        """Extract the logical tool name from a spec_tools entry.

                        Handles three formats:
                        - ``str`` → the name itself
                        - ``dict`` with ``name`` key → use it directly
                        - ``dict`` with ``ref`` key (OASF ref-style, e.g.
                          ``{ref: ../tools/get_logs.tool.yaml}``) → derive the
                          name from the file stem (strip ``.tool.yaml`` or
                          ``.yaml`` suffix).
                        """
                        if isinstance(t, str):
                            return t
                        if not isinstance(t, dict):
                            return None
                        if t.get("name"):
                            return t["name"]
                        ref = t.get("ref", "")
                        if ref:
                            stem = Path(ref).name
                            if stem.endswith(".tool.yaml"):
                                return stem[: -len(".tool.yaml")]
                            if stem.endswith(".yaml"):
                                return stem[: -len(".yaml")]
                            return stem
                        return None

                    before_names = {_tool_entry_name(t) for t in spec_tools}
                    spec_tools = [t for t in spec_tools if _tool_entry_name(t) not in tools_remove]
                    after_names = {_tool_entry_name(t) for t in spec_tools}
                    dropped = before_names - after_names
                    if dropped:
                        logger.debug(f"[{agent_id}] tools_remove: dropped {sorted(dropped)} from spec_tools")
                if spec_tools:
                    agent_dir = agent_cfg.get("_agent_dir", str(base_dir))
                    from mas.runtime.assembly.builder import _build_manifest_tool_provider
                    try:
                        tool_provider = _build_manifest_tool_provider(spec_tools, Path(agent_dir))
                        agent.register_plugin(tool_provider, name="spec_tools", priority=60)
                    except Exception as te:
                        logger.warning(f"[{agent_id}] failed to load spec_tools: {te}")

            # 5. Skills
            skills_dir = agent_cfg.get("skills_dir")
            if skills_dir:
                try:
                    build_skill_plugin = PluginFactory.resolve_class("mas.plugin.skill.builder")
                    sk = self.flavour.skills if self.flavour else None
                    backend = sk.backend if sk else "auto"
                    embed_model = embed_api_base = embed_api_key = None
                    if sk and backend != "keyword":
                        _embed_prov = (
                            self.flavour.select_provider("embed")
                            if self.flavour and self.flavour.providers
                            else None
                        )
                        if _embed_prov:
                            embed_model   = _embed_prov.embed_model
                            embed_api_base = _embed_prov.api_base
                            embed_api_key  = (
                                os.environ.get(_embed_prov.api_key_env, "")
                                if _embed_prov.api_key_env
                                else ""
                            )
                            logger.debug(
                                f"[{agent_id}] embed: {embed_model} @ {embed_api_base} "
                                f"(provider={_embed_prov.id} locality={_embed_prov.locality})"
                            )
                        else:
                            embed_model    = sk.embed_model
                            embed_api_base = sk.embed_api_base or self.flavour.llm.api_base
                            key_env        = sk.embed_api_key_env or self.flavour.llm.api_key_env
                            embed_api_key  = os.environ.get(key_env)
                    include_patterns = agent_cfg.get("skills_include") or None
                    exclude_patterns = agent_cfg.get("skills_exclude") or None
                    skill_plugin = build_skill_plugin(
                        skills_dir=skills_dir,
                        backend=backend,
                        embed_model=embed_model,
                        embed_api_base=embed_api_base,
                        embed_api_key=embed_api_key,
                        include_patterns=include_patterns,
                        exclude_patterns=exclude_patterns,
                    )
                    filter_info = ""
                    if include_patterns:
                        filter_info += f" include={include_patterns}"
                    if exclude_patterns:
                        filter_info += f" exclude={exclude_patterns}"
                    logger.debug(f"[{agent_id}] skills loaded (backend={backend!r}) from {skills_dir}{filter_info}")
                    agent.register_plugin(skill_plugin, name="skills", priority=70)
                except Exception as se:
                    logger.warning(f"[{agent_id}] failed to load skills: {se}", exc_info=True)

            # 6. Observability
            obs = PluginFactory.create("mas.plugin.observability.hook", recorder=self.recorder)
            agent.register_plugin(obs, name="observability", priority=9000)

            _obs_backend = (
                flavour.observability.backend
                if flavour is not None and hasattr(flavour, "observability")
                else "none"
            )
            _obs_spec = flavour.observability if flavour is not None else None
            _obs_output_path: Optional[str] = None
            if _obs_spec and getattr(_obs_spec, "output_path", None) and self._run_output_dir:
                _obs_output_path = str(Path(self._run_output_dir) / _obs_spec.output_path)
            _obs_endpoint: Optional[str] = None
            if _obs_spec and getattr(_obs_spec, "otlp_endpoint_env", None):
                _obs_endpoint = os.environ.get(_obs_spec.otlp_endpoint_env)

            if _obs_backend == "ioa_observe":
                _service_name = (
                    flavour.observability.service_name
                    if flavour is not None and hasattr(flavour.observability, "service_name")
                    else agent_id
                )
                try:
                    ioa_plugin = PluginFactory.create(
                        "mas.plugin.observability.ioa",
                        app_name=_service_name,
                        is_entry_agent=(agent_id == entry_agent_id),
                        endpoint=_obs_endpoint,
                        file_export_path=_obs_output_path,
                        trace_content=getattr(_obs_spec, "trace_content", True) if _obs_spec else True,
                    )
                    agent.register_plugin(ioa_plugin, name="ioa_observe", priority=2)
                    logger.debug("[%s] ioa_observe plugin registered (service=%s)", agent_id, _service_name)
                except Exception as exc:
                    logger.warning("[%s] failed to load ioa_observe plugin: %s", agent_id, exc)
            elif _obs_backend == "otel_sdk":
                _service_name = (
                    flavour.observability.service_name
                    if flavour is not None and hasattr(flavour.observability, "service_name")
                    else "agent-runtime"
                )
                otel_plugin = PluginFactory.create(
                    "mas.plugin.observability.otel",
                    service_name=_service_name,
                    file_export_path=_obs_output_path,
                    otlp_endpoint=_obs_endpoint,
                )
                otel_plugin.init()
                agent.register_plugin(otel_plugin, name="otel_sdk", priority=2)
                logger.debug("[%s] otel_sdk plugin registered (service=%s)", agent_id, _service_name)

            # 7. LLM cache (via ResourceEmulationPlugin)
            _cache_enabled = (
                self.is_enabled("llm_cache", False)
                or bool(os.getenv("MAS_LLM_CACHE_DIR", "").strip())
            )
            if _cache_enabled:
                cache_root_env = os.getenv("MAS_LLM_CACHE_DIR", "").strip()
                try:
                    cache_plugin = PluginFactory.create(
                        "mas.plugin.resource.emulation",
                        cache_root=Path(cache_root_env) if cache_root_env else None,
                    )
                    agent.register_plugin(cache_plugin, name="llm_cache", priority=1)
                    logger.debug(f"[{agent_id}] LLM cache plugin registered")
                except Exception as exc:
                    logger.warning("[%s] llm_cache enabled but plugin unavailable: %s", agent_id, exc)

            # 7b. Ontology alignment
            if self.is_enabled("ontology_alignment", False):
                _module_path: str = (
                    self.config.get("capabilities", {})
                    .get("ontology_alignment_module", "")
                    .strip()
                )
                if not _module_path:
                    logger.warning(
                        "[%s] ontology_alignment enabled but 'capabilities.ontology_alignment_module' "
                        "is not set — skipping.  Set it to a fully-qualified class path such as "
                        "'my_project.plugins.OntologyInjectorPlugin'.",
                        agent_id,
                    )
                else:
                    try:
                        _parts = _module_path.rsplit(".", 1)
                        if len(_parts) != 2:
                            raise ImportError(
                                f"'ontology_alignment_module' must be 'pkg.module.ClassName', got {_module_path!r}"
                            )
                        _mod = importlib.import_module(_parts[0])
                        _cls = getattr(_mod, _parts[1])
                        agent.register_plugin(_cls(), name="ontology_injector", priority=10)
                        logger.debug("[%s] ontology injector plugin registered (%s)", agent_id, _module_path)
                    except Exception as _oe:
                        logger.warning("[%s] failed to load ontology plugin %r: %s", agent_id, _module_path, _oe)

            # 8. Fault injection plugins
            _fault_caps = {
                k for k, v in self.config.get("capabilities", {}).items()
                if (k.startswith("fault_") or k == "mitm") and v
            }
            if _fault_caps:
                try:
                    from cognitive_lib import load_fault_plugins  # noqa: PLC0415  # type: ignore[import]
                    for _i, _fp in enumerate(
                        load_fault_plugins(self.config.get("capabilities", {}))
                    ):
                        agent.register_plugin(_fp, name=f"fault_plugin_{_i}", priority=20)
                        logger.debug(
                            "[%s] fault plugin registered: %s",
                            agent_id, getattr(_fp, "plugin_id", type(_fp).__name__),
                        )
                except ImportError:
                    logger.warning(
                        "[%s] fault_* capabilities declared (%s) but cognitive_lib is not "
                        "installed — plugins skipped.  Install: uv pip install -e cognitive-mas/libs",
                        agent_id, sorted(_fault_caps),
                    )

            # 9. Declarative plugins from spec.plugins
            for _pdef in (agent_cfg.get("spec_plugins") or []):
                if not _pdef.get("enabled", True):
                    continue
                _p_mod_path: str = _pdef.get("module_path", "")
                _p_cls_name: str = _pdef.get("class_name", "")
                if not _p_mod_path or not _p_cls_name:
                    logger.warning(
                        "[%s] spec.plugins entry missing module_path/class_name — skipped: %s",
                        agent_id, _pdef,
                    )
                    continue
                try:
                    _p_mod = importlib.import_module(_p_mod_path)
                    _p_cls = getattr(_p_mod, _p_cls_name)
                    _p_inst = _p_cls(**((_pdef.get("config")) or {}))
                    _p_priority: int = _pdef.get("priority", 100)
                    _p_name: str = _pdef.get("name") or _p_cls_name
                    agent.register_plugin(_p_inst, name=_p_name, priority=_p_priority)
                    logger.debug(
                        "[%s] plugin '%s' registered from spec.plugins (%s.%s)",
                        agent_id, _p_name, _p_mod_path, _p_cls_name,
                    )
                except Exception as _p_exc:
                    logger.warning(
                        "[%s] failed to load spec.plugins entry '%s' (%s.%s): %s",
                        agent_id, _pdef.get("name") or _p_cls_name,
                        _p_mod_path, _p_cls_name, _p_exc,
                    )

            agents[agent_id] = agent

        # --- Second pass: wire delegation for broker / orchestrator agents ---
        workflow_cfg = config.get("workflow", {})
        if workflow_cfg:
            try:
                from mas.runtime.manifest.workflow import WorkflowSpec
                from mas.runtime.manifest.agent_manifest import AgentCard
                from mas.runtime.contracts.delegation_contract import LocalAgentDelegate

                workflow = WorkflowSpec.from_dict(workflow_cfg)
                for node in workflow.nodes:
                    if not node.delegates_to:
                        continue
                    broker = agents.get(node.agent_id)
                    if broker is None:
                        continue

                    agent_infos = []
                    for delegate_id in node.delegates_to:
                        delegate_cfg = next(
                            (a for a in config.get("agents", []) if a["id"] == delegate_id), {}
                        )
                        agent_infos.append(AgentCard(
                            agent_id=delegate_id,
                            name=delegate_cfg.get("name", delegate_id),
                            description=delegate_cfg.get(
                                "description", f"Specialist agent: {delegate_id}"
                            ),
                        ))

                    def _make_factory(_agents: Dict[str, "AgentRuntime"]) -> Any:
                        def factory(agent_id: str, _manifest: Any = None) -> "AgentRuntime":
                            return _agents[agent_id]
                        return factory

                    delegation = LocalAgentDelegate(
                        orchestrator_agent_id=node.agent_id,
                        agent_infos=agent_infos,
                        agent_factory=_make_factory(agents),
                    )
                    broker.register_plugin(
                        delegation, name="delegation", priority=55
                    )
                    logger.info(
                        "[%s] delegation wired -> %s",
                        node.agent_id,
                        node.delegates_to,
                    )
            except Exception as exc:
                logger.warning("Could not wire delegation plugins: %s", exc)

        return agents

    def _build_main_loop(
        self,
        config: Dict[str, Any],
    ) -> "Any":
        """Instantiate the configured MainLoopContract plugin."""
        from mas.runtime.contracts.mainloop_contract import MainLoopContract
        SimpleMainLoop = PluginFactory.resolve_class("mas.plugin.mainloop.simple")
        SupervisorMainLoop = PluginFactory.resolve_class("mas.plugin.mainloop.supervisor")
        MainLoopContract.register_impl("simple", SimpleMainLoop)
        MainLoopContract.register_impl("supervisor", SupervisorMainLoop)

        name = config.get("mas", {}).get("main_loop", "simple")
        kwargs = config.get("mas", {}).get("main_loop_config") or {}
        return MainLoopContract.build(name, **kwargs)

    def run(
        self,
        prompt: str | None = None,
        prompt_ref_id: str | None = None,
        session_id: str | None = None,
    ) -> Dict[str, Any]:
        """Run the MAS for one user request via the configured MainLoopContract."""
        effective_ref = prompt_ref_id
        if effective_ref is None and prompt is None:
            effective_ref = self.config.get("mas", {}).get("entry_prompt_id", "coord-v1")
        task = self.build_task(prompt, effective_ref, session_id=session_id)
        return self.main_loop.run(self, task)

    def run_once(
        self,
        prompt: str | None = None,
        prompt_ref_id: str | None = None,
        session_id: str | None = None,
    ) -> Dict[str, Any]:
        """Backward-compatible alias for ``run()``."""
        return self.run(prompt=prompt, prompt_ref_id=prompt_ref_id, session_id=session_id)

    def run_autonomous(self, initial_prompt: str | None = None) -> None:
        """Run in autonomous mode — process an optional initial prompt then
        poll the inbox directory for subsequent JSON messages.

        Each message file must contain ``{"prompt": "..."}``.
        The loop is stopped with a single Ctrl-C (SIGINT).
        """
        logger.info("[MAS] Autonomous mode started — agents initialized and waiting")

        if initial_prompt:
            logger.info("[MAS] Processing initial prompt: %s", initial_prompt)
            self.run_once(initial_prompt)

        run_output = self._run_output_dir or os.getenv("RUN_OUTPUT_DIR")
        if not run_output:
            logger.warning("[MAS] run_output_dir not set — message queue disabled")
            inbox = None
        else:
            inbox = Path(run_output) / "inbox"
            inbox.mkdir(exist_ok=True, parents=True)
            logger.info("[MAS] Watching inbox: %s", inbox)

        try:
            while True:
                if inbox and inbox.exists():
                    for msg_file in sorted(inbox.glob("*.json")):
                        try:
                            content = msg_file.read_text(encoding="utf-8")
                            msg_file.unlink()
                            data = json.loads(content)
                            prompt = data.get("prompt")
                            if prompt:
                                logger.info("[MAS] Processing message: %s", prompt)
                                self.run_once(prompt)
                        except KeyboardInterrupt:
                            raise
                        except Exception as e:
                            logger.error("[MAS] Failed to process message %s: %s", msg_file, e)
                time.sleep(0.5)
        except KeyboardInterrupt:
            logger.info("[MAS] Autonomous mode stopped")
