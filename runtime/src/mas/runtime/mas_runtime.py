"""Multi-agent system runtime orchestrator.

Extracted from runtime.py for better modularity.
Handles multi-agent configuration, transport, and workflow orchestration.
"""
from __future__ import annotations

import importlib
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, TYPE_CHECKING

from .config import resolve_ref
from .control_protocol import AgentState
from .control import FileBasedControlPlane
from .contracts.plugin_factory import PluginFactory
from .contracts.dp_factory import DPFactory

if TYPE_CHECKING:
    from .runtime import AgentRuntime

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
        run_seed: int = 0,
    ) -> None:
        self._run_seed = run_seed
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
        # Generate a unique run_id for this MasRuntime instance.  Passed to
        # LocalToolProvider so all agents in this run share the same tool
        # package namespace (same _scene), while different runs are isolated.
        import uuid as _uuid
        self._tool_run_id: str = str(_uuid.uuid4())
        self.agents = self._build_agents(config, base_dir, flavour)
        # Transport as plugin — protocol driven by flavour.agent_comm.protocol
        self.bus = self._build_transport(flavour)
        self.bus.attach_mas(self.agents)
        for agent in self.agents.values():
            agent.transport_bus = self.bus

        # Workflow contract — execution topology (dynamic vs supervised…)
        self.workflow = self._build_workflow(config)

    def is_enabled(self, key: str, default: bool = False) -> bool:
        capabilities = self.config.get("capabilities", {})
        return bool(capabilities.get(key, default))

    def subscribe_eval_plugin(self, plugin: "Any") -> None:
        """Attach a live evaluation plugin to all agents.

        Called by mas-lab **after** the runtime is constructed but **before**
        ``run()`` is called.  The plugin receives raw hook events from every
        agent in real-time and must implement ``on_event(event_dict)``.
        """
        for agent in self.agents.values():
            agent.register_plugin(plugin, name="live_eval", priority=-1)
        logger.debug("Live eval plugin attached to %d agents", len(self.agents))

    def subscribe_eval_normalizer(self, normalizer: "Any") -> None:
        """Deprecated alias for :meth:`subscribe_eval_plugin`."""
        self.subscribe_eval_plugin(normalizer)

    def build_task(self, prompt: str | None, prompt_ref_id: str | None) -> Dict[str, Any]:
        task: Dict[str, Any] = {}
        if prompt_ref_id:
            task["prompt_ref"] = {"id": prompt_ref_id}
        if prompt:
            task["prompt"] = prompt
        return task

    def _build_transport(self, flavour: Optional["FlavourManifest"]) -> Any:
        """Construct the correct transport plugin from *flavour.agent_comm*.

        Protocol mapping:
        - ``local`` / unset → :class:`LocalTransportPlugin`
        - ``grpc``   → :class:`GRPCTransportPlugin` (requires grpcio)
        - ``hybrid`` → :class:`HybridTransportPlugin` (local + selective gRPC)

        The ``agents`` map in ``flavour.agent_comm`` is loaded into the plugin
        for grpc / hybrid modes so no Python code changes are needed to route
        a given agent over gRPC — just update the flavour file.
        """
        if flavour is None:
            logger.debug("[transport] no flavour → LocalTransportPlugin")
            return PluginFactory.create("mas.plugin.transport.local")

        protocol = (flavour.agent_comm.protocol or "local").lower()
        addresses: Dict[str, str] = dict(flavour.agent_comm.agents or {})

        if protocol == "grpc":
            try:
                bus = PluginFactory.create("mas.plugin.transport.grpc")
                for agent_id, addr in addresses.items():
                    bus.register_agent(agent_id, addr)  # type: ignore[attr-defined]
                logger.debug("[transport] GRPCTransportPlugin (agents=%s)", list(addresses))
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
                logger.debug("[transport] HybridTransportPlugin (remotes=%s)", list(addresses))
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

    # ------------------------------------------------------------------
    # Context / prompt plugin registration (extracted from _build_agents)
    # ------------------------------------------------------------------

    def _register_context_plugins(
        self,
        agent: "AgentRuntime",
        agent_id: str,
        *,
        spec_context: "dict | None",
        role_instructions: str,
        instructions_ref: str,
        system_prompt: str,
        manifest_dir: "str | Path",
        base_dir: Path,
    ) -> None:
        """Register prompt and context providers for a single agent.

        Three paths (mirrors builder.py step 5):
          A) spec_context dict → DefaultContextPlugin (per-section tracked parts)
          B) role_instructions / system_prompt → ManifestPromptProvider + RoleInstructionsProvider
          C) fallback → FilePromptProvider (legacy JSON deployments)
        """
        has_prompt = role_instructions or instructions_ref or system_prompt

        if spec_context:
            # Path A — each section becomes a tracked ContextPart.
            from mas.library.standard.plugins.context.default import DefaultContextPlugin
            agent.register_plugin(
                DefaultContextPlugin(sections=spec_context, manifest_dir=str(manifest_dir)),
                name="default_context", priority=95,
            )
            if has_prompt:
                self._register_manifest_prompt(
                    agent, role_instructions, instructions_ref, system_prompt, manifest_dir,
                )

        elif has_prompt:
            # Path B — legacy: prompt provider + bridge to ContextContract.
            prompt_provider = self._register_manifest_prompt(
                agent, role_instructions, instructions_ref, system_prompt, manifest_dir,
            )
            from mas.library.standard.plugins.role_instructions_provider import RoleInstructionsProvider
            agent.register_plugin(
                RoleInstructionsProvider(prompt_provider=prompt_provider, pinned=True),
                name="role_instructions_ctx", priority=95,
            )

        else:
            # Path C — no YAML prompt source.
            agent.register_plugin(
                PluginFactory.create("mas.plugin.prompt.file_provider", base_dir=base_dir),
                name="file_prompt_provider", priority=100,
            )

    @staticmethod
    def _register_manifest_prompt(
        agent: "AgentRuntime",
        role_instructions: str,
        instructions_ref: str,
        system_prompt: str,
        manifest_dir: "str | Path",
    ) -> "Any":
        """Build and register a ManifestPromptProvider; return the instance."""
        from mas.runtime.assembly.builder import ManifestPromptProvider

        role_spec: dict = {}
        if role_instructions:
            role_spec["instructions"] = role_instructions
        if instructions_ref:
            role_spec["instructions_ref"] = instructions_ref

        spec_dict: dict = {}
        if role_spec:
            spec_dict["role"] = role_spec
        if system_prompt:
            spec_dict["system_prompt"] = system_prompt

        provider = ManifestPromptProvider({"spec": spec_dict}, manifest_dir=manifest_dir)
        agent.register_plugin(provider, name="manifest_prompt_provider", priority=100)
        return provider

    # ------------------------------------------------------------------ helpers

    def _resolve_agent_refs(self, agent_cfg: dict, base_dir: Path) -> None:
        """Resolve file-reference fields in agent config to absolute paths."""
        for key in ("skills_ref", "tools_ref", "prompt_ref"):
            if agent_cfg.get(key):
                agent_cfg[key] = str(resolve_ref(base_dir, agent_cfg[key]))
        agent_cfg["skills_enabled"] = self.is_enabled("skills", True)

    def _register_agent_llm(
        self,
        agent: AgentRuntime,
        agent_id: str,
        agent_cfg: dict,
        flavour: "Any | None",
    ) -> None:
        """Register the LLM/model plugin for this agent (flavour-aware)."""
        if flavour is not None and flavour.use_mock:
            llm_plugin = PluginFactory.create("mas.plugin.model.mock")
            agent.register_plugin(llm_plugin, name="mock_llm", priority=100)
            logger.debug("[%s] LLM: mock (flavour=%s)", agent_id, flavour.name)
            return

        if flavour is not None and (prov := flavour.select_provider("llm")):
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
            return

        if flavour is not None and flavour.has_llm:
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
            if flavour.llm.model:
                agent_cfg["llm_model"] = flavour.llm.model
            elif not agent_cfg.get("llm_model"):
                agent_cfg["llm_model"] = flavour.llm.model
            agent_cfg["llm_api_base"] = flavour.llm.api_base
            agent_cfg["llm_temperature"] = flavour.llm.temperature
            agent_cfg["llm_max_tokens"] = flavour.llm.max_tokens
            agent.register_plugin(llm_plugin, name="openai_llm", priority=100)
            _effective_model = agent_cfg.get("llm_model") or flavour.llm.model
            logger.debug("[%s] LLM: %s @ %s (flavour=%s)", agent_id, _effective_model, flavour.llm.api_base, flavour.name)
            return

        # No flavour or flavour has no model — fall back to per-agent config.
        _infra = getattr(flavour, "infra", None) if flavour else None
        llm_model = agent_cfg.get("llm_model")
        if llm_model and _infra:
            llm_model = _infra.models.resolve(llm_model)
            agent_cfg["llm_model"] = llm_model
        if not llm_model:
            raise RuntimeError(
                f"[{agent_id}] No LLM model configured — neither the flavour "
                f"nor the agent manifest provides a model. "
                f"Set spec.providers[*].llm_model in your flavour YAML "
                f"(e.g. labs/.../flavours/outshift.yaml) or add "
                f"spec.models[*].model to the agent manifest.",
            )
        llm_plugin = PluginFactory.create(
            "mas.plugin.model.openai",
            api_base=agent_cfg.get("llm_api_base"),
        )
        agent.register_plugin(llm_plugin, name="openai_llm", priority=100)
        logger.debug(
            "[%s] LLM: %s @ %s (api_key_env=%s)",
            agent_id, llm_model, agent_cfg.get("llm_api_base", "default"),
            agent_cfg.get("api_key_env", "OPENAI_API_KEY"),
        )

    def _register_agent_dp(
        self,
        agent: AgentRuntime,
        agent_id: str,
        agent_cfg: dict,
        base_dir: Path,
    ) -> None:
        """Register the design pattern plugin unless this is an orchestrator agent."""
        pattern_framework = agent_cfg.get("pattern_framework", "react")
        if pattern_framework == "orchestrator":
            return
        from mas.runtime.contracts.dp_factory import DPFactory
        try:
            _dp_plugin_path = agent_cfg.get("dp_plugin_path")
            if _dp_plugin_path:
                _agent_dir = Path(agent_cfg.get("_agent_dir", str(base_dir)))
                _dp_resolved = Path(_dp_plugin_path)
                if not _dp_resolved.is_absolute():
                    _dp_resolved = (_agent_dir / _dp_resolved).resolve()
                logger.warning(
                    "[%s] Loading external design pattern plugin '%s' from %s",
                    agent_id, pattern_framework, _dp_resolved,
                )
                DPFactory.register_from_path(str(_dp_resolved), pattern_framework)
            _dp_params = agent_cfg.get("pattern_params", {})
            pattern = DPFactory.create(pattern_framework, **(_dp_params or {}))
            agent.register_plugin(pattern, name=f"pattern_{pattern_framework}", priority=50)
        except Exception as dp_exc:
            logger.error(
                "[%s] could not load DP '%s': %s",
                agent_id, pattern_framework, dp_exc, exc_info=True,
            )

    def _register_agent_tools(
        self,
        agent: AgentRuntime,
        agent_id: str,
        agent_cfg: dict,
        base_dir: Path,
    ) -> None:
        """Register tool providers (legacy JSON manifest + OASF spec_tools)."""
        tools_ref = agent_cfg.get("tools_ref", "")
        if tools_ref:
            tool_provider = PluginFactory.create(
                "mas.plugin.tool.local_provider",
                tools_ref=tools_ref,
                tools_remove=list(agent_cfg.get("tools_remove") or []),
                run_id=self._tool_run_id,
            )
            agent.register_plugin(tool_provider, name="local_tools", priority=60)

        spec_tools = agent_cfg.get("spec_tools")
        if spec_tools is None:
            return
        tools_remove: set = set(agent_cfg.get("tools_remove") or [])
        if tools_remove and spec_tools:
            def _tool_name_for_remove(tool_spec: Any) -> Any:
                if isinstance(tool_spec, str):
                    return tool_spec
                if not isinstance(tool_spec, dict):
                    return None
                if tool_spec.get("name"):
                    return tool_spec.get("name")
                ref = tool_spec.get("ref")
                if isinstance(ref, str) and ref:
                    return Path(ref).stem.replace(".tool", "")
                return None

            spec_tools = [
                t for t in spec_tools
                if _tool_name_for_remove(t) not in tools_remove
            ]
            remaining = {_tool_name_for_remove(t) for t in spec_tools}
            removed = tools_remove - remaining
            if removed:
                logger.debug("[%s] tools_remove: dropped %s from spec_tools", agent_id, sorted(removed))
        if not spec_tools:
            return
        agent_dir = agent_cfg.get("_agent_dir", str(base_dir))
        from mas.runtime.assembly.builder import _build_manifest_tool_provider
        try:
            _string_tools = [t for t in spec_tools if isinstance(t, str)]
            _dict_tools = [t for t in spec_tools if isinstance(t, dict)]
            if _string_tools:
                _fm = self.flavour
                _providers = getattr(_fm, "tool_providers", {}) if _fm else {}
                from mas.runtime.tools import resolve_standard_tool
                for _tname in _string_tools:
                    _tp = _providers.get(_tname)
                    if not _tp:
                        _tp = resolve_standard_tool(_tname)
                    if _tp:
                        _dict_tools.append({
                            "module_path": _tp.get("module"),
                            "class_name": _tp.get("class_name"),
                            "params": _tp.get("params", {}),
                        })
                    else:
                        logger.warning(
                            "[%s] tool '%s' not in tool_providers or standard library — skipped",
                            agent_id, _tname,
                        )
                spec_tools = _dict_tools
            tool_provider = _build_manifest_tool_provider(spec_tools, Path(agent_dir))
            agent.register_plugin(tool_provider, name="spec_tools", priority=60)
        except Exception as te:
            logger.warning("[%s] failed to load spec_tools: %s", agent_id, te)

    def _register_agent_skills(
        self,
        agent: AgentRuntime,
        agent_id: str,
        agent_cfg: dict,
    ) -> None:
        """Register the skills plugin if a skills directory is configured."""
        skills_dir = agent_cfg.get("skills_dir")
        if not skills_dir:
            return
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
            logger.debug("[%s] skills loaded (backend=%r) from %s%s", agent_id, backend, skills_dir, filter_info)
            agent.register_plugin(skill_plugin, name="skills", priority=70)
        except Exception as se:
            logger.warning("[%s] failed to load skills: %s", agent_id, se, exc_info=True)

    def _register_agent_cache(self, agent: AgentRuntime, agent_id: str) -> None:
        """Register the LLM cache plugin when the llm_cache capability is enabled."""
        _cache_enabled = (
            self.is_enabled("llm_cache", False)
            or bool(os.getenv("MAS_LLM_CACHE_DIR", "").strip())
        )
        if not _cache_enabled:
            return
        cache_root_env = os.getenv("MAS_LLM_CACHE_DIR", "").strip()
        try:
            cache_plugin = PluginFactory.create(
                "mas.plugin.resource.emulation",
                cache_root=Path(cache_root_env) if cache_root_env else None,
                seed=self._run_seed,
            )
            agent.register_plugin(cache_plugin, name="llm_cache", priority=1)
            logger.debug("[%s] LLM cache plugin registered (seed=%d)", agent_id, self._run_seed)
        except Exception as exc:
            logger.warning("[%s] llm_cache enabled but plugin unavailable: %s", agent_id, exc)

    def _register_agent_ontology(self, agent: AgentRuntime, agent_id: str) -> None:
        """Register the ontology alignment plugin when enabled."""
        if not self.is_enabled("ontology_alignment", False):
            return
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
            return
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

    def _wire_llm_judge(self, agent: AgentRuntime, agent_id: str, agent_cfg: dict) -> None:
        """Wire an LLM judge function into GovernancePolicyEngine plugins that require it."""
        try:
            from mas.runtime.contracts.governance.policy_engine import GovernancePolicyEngine as _GPE
            _all_plugin_instances = [e.instance for e in agent.plugins.get_plugins()]
            for _plg in _all_plugin_instances:
                if not isinstance(_plg, _GPE):
                    continue
                _needs_judge = any(
                    getattr(getattr(p, "trigger", None), "evaluation", None) == "llm_judge"
                    for p in _plg._policies
                )
                if not _needs_judge:
                    continue

                def _llm_judge_fn(
                    policy_name: str, condition: str, data: dict,
                    _agent: "AgentRuntime" = agent,
                    _model: str = agent_cfg.get("llm_model", ""),
                ) -> bool:
                    prompt = (
                        f"You are a strict policy enforcer.\n"
                        f"Policy '{policy_name}' condition: {condition}\n"
                        f"Evaluate the following data and answer only YES or NO — "
                        f"does it violate the policy condition?\n\nData: {data}"
                    )
                    try:
                        resp = _agent.llm_call(
                            messages=[{"role": "user", "content": prompt}],
                            model=_model or None,
                            temperature=0.0,
                            _hooks_applied=True,
                        )
                        text = resp.content if hasattr(resp, "content") else str(resp)
                        return "YES" in text.upper()
                    except Exception as _je:
                        logger.error(
                            "[%s] llm_judge call failed for policy %s: %s",
                            _agent.agent_id, policy_name, _je,
                        )
                        return False

                _plg.set_llm_judge(_llm_judge_fn)
                logger.debug("[%s] wired llm_judge into %s", agent_id, type(_plg).__name__)
        except Exception as _judge_err:
            logger.warning("[%s] llm_judge wiring failed: %s", agent_id, _judge_err)

    def _register_agent_faults(self, agent: AgentRuntime, agent_id: str) -> None:
        """Register fault injection plugins when fault_* capabilities are declared."""
        _fault_caps = {
            k for k, v in self.config.get("capabilities", {}).items()
            if (k.startswith("fault_") or k == "mitm") and v
        }
        if not _fault_caps:
            return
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
        except ImportError as _e:
            raise RuntimeError(
                f"[{agent_id}] fault_* capabilities declared "
                f"({sorted(_fault_caps)}) but cognitive_lib is not installed. "
                f"Install it with: uv pip install -e cognitive-mas/libs"
            ) from _e

    def _register_agent_plugins(
        self,
        agent: AgentRuntime,
        agent_id: str,
        agent_cfg: dict,
        base_dir: Path,
    ) -> None:
        """Instantiate and register declarative plugin definitions from the agent config."""
        for _pdef in list(agent_cfg.get("plugins") or []):
            if not _pdef.get("enabled", True):
                continue
            _p_mod = _pdef.get("module_path")
            _p_cls = _pdef.get("class_name")
            if not _p_mod and _pdef.get("type"):
                _type_str = _pdef["type"]
                if ":" in _type_str:
                    _p_mod, _p_cls = _type_str.rsplit(":", 1)
            if not _p_mod or not _p_cls:
                logger.warning("[%s] plugins entry missing module_path/class_name — skipped: %s", agent_id, _pdef)
                continue
            _params = _pdef.get("params") or _pdef.get("config") or {}
            _p_priority: int = _pdef.get("priority", 80)
            try:
                _is_file_path = (
                    _p_mod.endswith(".py")
                    or "/" in _p_mod
                    or _p_mod.startswith(".")
                )
                if _is_file_path:
                    _agent_dir = Path(agent_cfg.get("_agent_dir", str(base_dir)))
                    _module_path = Path(_p_mod)
                    if not _module_path.is_absolute():
                        _module_path = (_agent_dir / _module_path).resolve()
                    if not _module_path.exists():
                        raise FileNotFoundError(f"Plugin module not found: {_module_path}")
                    _unique = f"mas_runtime_dynamic_plugin_{agent_id}_{_p_cls}_{abs(hash(str(_module_path)))}"
                    _spec = importlib.util.spec_from_file_location(_unique, str(_module_path))
                    if _spec is None or _spec.loader is None:
                        raise ImportError(f"Cannot load module spec from {_module_path}")
                    _plug_mod = importlib.util.module_from_spec(_spec)
                    _spec.loader.exec_module(_plug_mod)
                else:
                    _plug_mod = importlib.import_module(_p_mod)
                _plug_cls = getattr(_plug_mod, _p_cls)
                _plug_inst = _plug_cls(**_params)
                _plug_name = _pdef.get("name") or _p_cls
                agent.register_plugin(_plug_inst, name=_plug_name, priority=_p_priority)
                logger.debug("[%s] declarative plugin registered: %s.%s", agent_id, _p_mod, _p_cls)
            except Exception as _plug_err:
                logger.error("[%s] failed to load declarative plugin %s.%s: %s", agent_id, _p_mod, _p_cls, _plug_err)

    def _wire_agent_memory(self, agent: AgentRuntime, agent_id: str) -> None:
        """Wire MemoryContract backend to all plugins that consume it."""
        try:
            from mas.runtime.contracts.memory_contract import MemoryContract as _MC
            _all_plugin_instances = [e.instance for e in agent.plugins.get_plugins()]
            _mem_backend = next((p for p in _all_plugin_instances if isinstance(p, _MC)), None)
            if _mem_backend is None:
                return
            for _plg in _all_plugin_instances:
                if hasattr(_plg, "_memory") and getattr(_plg, "_memory", None) is None:
                    if not isinstance(_plg, _MC):
                        _plg._memory = _mem_backend
                        logger.debug("[%s] wired %s → %s", agent_id,
                                     type(_plg).__name__, type(_mem_backend).__name__)
                if hasattr(_plg, "_tool_instances"):
                    for _tool_inst in _plg._tool_instances:
                        if hasattr(_tool_inst, "_memory") and getattr(_tool_inst, "_memory", None) is None:
                            _tool_inst._memory = _mem_backend
                            logger.debug("[%s] wired tool %s → %s", agent_id,
                                         type(_tool_inst).__name__, type(_mem_backend).__name__)
        except Exception as _wire_err:
            logger.warning("[%s] memory wiring failed: %s", agent_id, _wire_err)

    def _seed_agent_memory(
        self, agent: AgentRuntime, agent_id: str, agent_cfg: Dict[str, Any]
    ) -> None:
        """Seed the agent's memory backend from spec.memory_seed items.

        Called after _wire_agent_memory so the MemoryContract backend is
        already registered and wired.  Each item must have a ``content`` key;
        ``source`` is optional metadata.  Silently no-ops when no memory
        backend is present or no seeds are defined.
        """
        seed_items = agent_cfg.get("memory_seed")
        if not seed_items:
            return
        try:
            from mas.runtime.contracts.memory_contract import MemoryContract as _MC
            _all_plugins = [e.instance for e in agent.plugins.get_plugins()]
            _mem_backend = next((p for p in _all_plugins if isinstance(p, _MC)), None)
            if _mem_backend is None:
                logger.debug("[%s] memory_seed defined but no MemoryContract backend found", agent_id)
                return
            if not hasattr(_mem_backend, "index_document"):
                logger.debug("[%s] memory backend has no index_document — skipping seed", agent_id)
                return
            _seeded = 0
            for item in seed_items:
                content = item.get("content", "")
                if not content:
                    continue
                source = item.get("source", "seed")
                doc_id = item.get("key") or None
                _mem_backend.index_document(source, content, doc_id=doc_id)
                _seeded += 1
            logger.debug("[%s] seeded %d memory items", agent_id, _seeded)
        except Exception as _se:
            logger.warning("[%s] memory seed failed: %s", agent_id, _se)

    def _wire_agent_context_assembler(self, agent: AgentRuntime, agent_id: str) -> None:
        """Auto-register ContextAssemblerPlugin when ContextContract providers are present."""
        try:
            from mas.runtime.contracts.context_contract import ContextContract as _CC
            _all_plugins = [e.instance for e in agent.plugins.get_plugins()]
            _has_assembler = any(type(p).__name__ == "ContextAssemblerPlugin" for p in _all_plugins)
            _has_ctx_providers = any(isinstance(p, _CC) for p in _all_plugins)
            if _has_ctx_providers and not _has_assembler:
                from mas.library.standard.plugins.context.assembler import ContextAssemblerPlugin as _CAP
                agent.register_plugin(_CAP(), name="context_assembler", priority=90)
                logger.debug("[%s] auto-registered ContextAssemblerPlugin", agent_id)
        except Exception as _ctx_err:
            logger.warning("[%s] context assembler auto-register failed: %s", agent_id, _ctx_err)

    def _wire_delegation(
        self,
        agents: Dict[str, AgentRuntime],
        config: Dict[str, Any],
    ) -> None:
        """Second pass: wire LocalAgentDelegate for broker/orchestrator agents."""
        workflow_cfg = config.get("workflow", {})
        if not workflow_cfg:
            return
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

                try:
                    WorkflowPromptInjector = PluginFactory.resolve_class(
                        "mas.plugin.prompt.workflow_injector"
                    )
                except Exception:
                    from mas.library.standard.plugins.workflow_prompt_injector import (  # noqa: PLC0415
                        WorkflowPromptInjector,
                    )
                broker.register_plugin(
                    WorkflowPromptInjector(agent_infos=agent_infos),
                    name="delegation_context",
                    priority=56,
                )

                logger.info(
                    "[%s] delegation wired -> %s",
                    node.agent_id,
                    node.delegates_to,
                )
        except Exception as exc:
            logger.warning("Could not wire delegation plugins: %s", exc)

    def _build_agents(
        self,
        config: Dict[str, Any],
        base_dir: Path,
        flavour: "Any | None" = None,
    ) -> Dict[str, "AgentRuntime"]:
        # Import here to avoid circular dependency
        from .runtime import AgentRuntime
        
        agents = {}
        entry_agent_id = config.get("mas", {}).get("entry_agent")
        mas_id: str = config.get("mas", {}).get("id") or ""
        # Provide observability plugins with a stable, serializable snapshot of
        # the full application spec (manifest + resolved runtime config).
        app_spec_snapshot = json.loads(json.dumps(config, default=str))

        for agent_cfg in config.get("agents", []):
            agent_cfg = dict(agent_cfg)
            agent_cfg["_app_spec"] = app_spec_snapshot
            agent_id = agent_cfg["id"]
            self._resolve_agent_refs(agent_cfg, base_dir)
            agent = AgentRuntime(
                agent_id=agent_id,
                config=agent_cfg,
                recorder=self.recorder,
                middleware=self.middleware,
                control=self.control,
                is_entry_agent=(agent_id == entry_agent_id),
            )
            # Propagate run output directory so per-agent stats sidecar
            # (stats-<agent_id>.json) gets written next to events.jsonl.
            agent._run_output_dir = self._run_output_dir
            self._register_context_plugins(
                agent, agent_id,
                spec_context=agent_cfg.get("spec_context"),
                role_instructions=agent_cfg.get("role_instructions", ""),
                instructions_ref=agent_cfg.get("role_instructions_ref", ""),
                system_prompt=agent_cfg.get("system_prompt", ""),
                manifest_dir=agent_cfg.get("_agent_dir") or base_dir,
                base_dir=base_dir,
            )
            self._register_agent_llm(agent, agent_id, agent_cfg, flavour)
            # NOTE: design-pattern auto-registration is performed by
            # AgentRuntime.__init__ from agent_cfg['pattern_framework'].
            # Re-registering here would violate the 'dp' contract cardinality
            # (exactly_one). Only invoke if the agent did not auto-register
            # (e.g. external dp_plugin_path scenarios where load order matters).
            if agent.pattern is None:
                self._register_agent_dp(agent, agent_id, agent_cfg, base_dir)
            self._register_agent_tools(agent, agent_id, agent_cfg, base_dir)
            self._register_agent_skills(agent, agent_id, agent_cfg)
            from mas.runtime.observability_setup import register_observability_plugins
            register_observability_plugins(
                agent=agent,
                agent_id=agent_id,
                entry_agent_id=entry_agent_id,
                mas_id=mas_id,
                recorder=self.recorder,
                flavour=flavour,
                run_output_dir=self._run_output_dir,
                plugin_factory=PluginFactory,
            )
            self._register_agent_cache(agent, agent_id)
            self._register_agent_ontology(agent, agent_id)
            self._register_agent_faults(agent, agent_id)
            self._register_agent_plugins(agent, agent_id, agent_cfg, base_dir)
            self._wire_llm_judge(agent, agent_id, agent_cfg)
            self._wire_agent_memory(agent, agent_id)
            self._seed_agent_memory(agent, agent_id, agent_cfg)
            self._wire_agent_context_assembler(agent, agent_id)
            # Assembly complete for this agent
            from mas.runtime.execution.phases import RuntimePhase
            agent.phase = RuntimePhase.READY
            agents[agent_id] = agent

        self._wire_delegation(agents, config)
        return agents

    def _build_workflow(
        self,
        config: Dict[str, Any],
    ) -> "WorkflowContract":
        """Instantiate the configured WorkflowContract plugin.

        Reads ``config["mas"]["workflow"]`` (default ``"dynamic"``).  Accepts
        an extra ``config["mas"]["workflow_config"]`` dict that is passed as
        keyword arguments to the constructor.

        Implementations are discovered via ``WorkflowContract._REGISTRY``,
        which each plugin populates at import time via
        ``WorkflowContract.register_impl(name, cls)``.  We import the
        built-in plugins here to ensure they are registered before calling
        ``build()``.

        Local workflow plugins can be loaded from the filesystem by adding
        a ``workflow.plugin`` key in the MAS manifest::

            workflow:
              type: physics_research
              plugin: ./plugins/physics_research_workflow.py
              entry: orchestrator

        The plugin file must call ``WorkflowContract.register_impl(name, cls)``
        at module scope.
        """
        from mas.runtime.contracts.workflow_contract import WorkflowContract
        # Import and explicitly register built-in implementations.
        # Explicit register_impl calls make the dependency obvious and prevent
        # a maintainer from silently removing these as "unused imports".
        DynamicWorkflow = PluginFactory.resolve_class("mas.plugin.workflow.dynamic")
        SupervisedWorkflow = PluginFactory.resolve_class("mas.plugin.workflow.supervised")
        WorkflowContract.register_impl("dynamic", DynamicWorkflow)
        WorkflowContract.register_impl("supervised", SupervisedWorkflow)

        # Load local workflow plugin from filesystem if specified.
        workflow_spec = config.get("workflow", {})
        if isinstance(workflow_spec, dict):
            plugin_path_str = workflow_spec.get("plugin")
            if plugin_path_str:
                plugin_path = Path(plugin_path_str)
                if not plugin_path.is_absolute():
                    plugin_path = (self.base_dir / plugin_path).resolve()
                if plugin_path.exists():
                    import importlib.util
                    _unique = f"mas_workflow_plugin_{abs(hash(str(plugin_path)))}"
                    _spec = importlib.util.spec_from_file_location(_unique, str(plugin_path))
                    if _spec and _spec.loader:
                        _mod = importlib.util.module_from_spec(_spec)
                        _spec.loader.exec_module(_mod)
                        logger.info("[workflow] loaded local plugin from %s", plugin_path)
                    else:
                        logger.warning("[workflow] cannot load module spec from %s", plugin_path)
                else:
                    logger.warning("[workflow] plugin file not found: %s", plugin_path)

        name = (workflow_spec.get("type") if isinstance(workflow_spec, dict) else None) or "dynamic"
        kwargs = config.get("mas", {}).get("workflow_config") or {}
        return WorkflowContract.build(name, **kwargs)

    def run(
        self,
        prompt: str | None = None,
        prompt_ref_id: str | None = None,
        session_id: str | None = None,
    ) -> Dict[str, Any]:
        """Run the MAS for one user request via the configured WorkflowContract.

        The execution topology (dynamic vs supervised, etc.) is
        determined by ``config["mas"]["workflow"]`` — not by which DP the
        orchestrator uses.  Any DP works with any workflow.
        """
        # Only apply the entry_prompt_id default when no direct prompt is given.
        effective_ref = prompt_ref_id
        if effective_ref is None and prompt is None:
            effective_ref = self.config.get("mas", {}).get("entry_prompt_id", "coord-v1")
        task = self.build_task(prompt, effective_ref)
        if session_id:
            task["session_id"] = session_id
        return self.workflow.run(self, task)

    def run_once(
        self,
        prompt: str | None = None,
        prompt_ref_id: str | None = None,
        session_id: str | None = None,
    ) -> Dict[str, Any]:
        """Alias for :meth:`run` — execute one request and return the result."""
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
            self.run(initial_prompt)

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
                                self.run(prompt)
                        except KeyboardInterrupt:
                            # Re-raise so the outer handler terminates the loop.
                            # Swallowing it here would make Ctrl-C during a task
                            # silently resume polling instead of stopping the process.
                            raise
                        except Exception as e:
                            logger.error("[MAS] Failed to process message %s: %s", msg_file, e)
                time.sleep(0.5)
        except KeyboardInterrupt:
            logger.info("[MAS] Autonomous mode stopped")
