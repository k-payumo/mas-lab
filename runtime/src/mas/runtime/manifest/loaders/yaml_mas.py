"""YAMLMASLoader — MASManifestLoader for the MAS manifest v1 format.

Reads ``mas.yaml`` files with ``api_version: mas/v1, kind: MAS`` and
produces a MASManifest with one AgentManifest per agent ref.

Each agent entry in ``spec.agency.agents`` can be either:

  - A ref to a per-agent YAML file:
      agents:
        - ref: agents/sre/agent.yaml

  - An inline agent dict (for compact single-file configs):
      agents:
        - apiVersion: mas/v1
          kind: Agent
          metadata: ...

The loader resolves refs relative to the directory that contains ``mas.yaml``.
After loading it produces a dict in the JSON MAS format (``mas``, ``agents``)
and stores it in ``_raw`` so that existing validators and runtime tools that
operate on the raw dict can process the manifest unchanged.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Union

import yaml

from mas.runtime.manifest.patch_manifest import _merge_patch

from mas.runtime.manifest.agent_manifest import AgentManifest
from mas.runtime.manifest.mas_manifest import MASManifest
from mas.runtime.manifest.workflow import WorkflowSpec
from mas.runtime.manifest.contract import MASManifestLoader
from mas.runtime.manifest.validator import validate_manifest


class YAMLMASLoader(MASManifestLoader):
    """Loads MASManifest from an OASF YAML ``mas.yaml`` file."""

    def load_mas(
        self,
        source: Union[str, Path, Dict[str, Any]],
        *,
        validate: bool = False,
    ) -> MASManifest:
        """Load from a ``mas.yaml`` file or a pre-parsed dict.

        Args:
            source: Path (str or Path) to a ``*.yaml`` file, or a plain dict.
            validate: When ``True``, enforce schema and separation rules.
                Defaults to ``False`` so existing repo manifests in supported
                legacy shapes remain loadable through execution and inspection
                paths. Use the explicit validation CLI when strict conformance
                is required.
        """
        if isinstance(source, dict):
            data = source
            source_path: Optional[Path] = None
        else:
            source_path = Path(source)
            with open(source_path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
            if not isinstance(data, dict):
                raise ValueError(
                    f"YAMLMASLoader: expected YAML mapping in {source_path}, "
                    f"got {type(data)}"
                )

        api_version = data.get("apiVersion", "")
        kind = data.get("kind", "")
        _accepted_kinds = ("app", "workflow", "mas", "agent", "")
        if kind and kind.lower() not in _accepted_kinds:
            raise ValueError(
                f"YAMLMASLoader: unexpected kind '{kind}' "
                f"(expected one of: App, Workflow, MAS)"
            )
        _accepted_prefixes = ("mas/", "agent/", "workflow/", "oasf")  # oasf kept for legacy
        if api_version and not any(api_version.startswith(p) for p in _accepted_prefixes):
            raise ValueError(
                f"YAMLMASLoader: unexpected api_version '{api_version}' — "
                f"expected mas/v1 (or agent/v1, workflow/v1)"
            )

        validate_manifest(
            data,
            source=str(source_path) if source_path else "<inline>",
            kind="mas",
            strict=validate,
        )

        metadata = data.get("metadata", {})
        spec = data.get("spec", {})
        base_dir = source_path.parent if source_path else Path(".")

        # --- kind: App support ---
        # When the root file is a kind: App entry point, agents and orchestration
        # live in the baseline_workflow file (spec.baseline_workflow). Auto-load
        # it and merge its spec.agents and spec.orchestration into the effective
        # spec so all downstream logic runs unchanged.
        if kind.lower() == "app":
            # ``workflow`` is the v1 field name; ``baseline_workflow`` is legacy.
            baseline_ref = spec.get("workflow") or spec.get("baseline_workflow")
            if baseline_ref:
                wf_path = base_dir / baseline_ref
                if wf_path.exists():
                    with open(wf_path, "r", encoding="utf-8") as _f:
                        wf_data = yaml.safe_load(_f)
                    wf_spec = wf_data.get("spec", {}) if isinstance(wf_data, dict) else {}
                    # Merge workflow fields into spec (don't overwrite App-level keys)
                    if "agents" not in spec and "agents" in wf_spec:
                        spec["agents"] = wf_spec["agents"]
                    if "orchestration" not in spec and "orchestration" in wf_spec:
                        spec["orchestration"] = wf_spec["orchestration"]
                    # Merge workflow into spec
                    if "workflow" not in spec and "workflow" in wf_spec:
                        spec["workflow"] = wf_spec["workflow"]
                    if "agency" not in spec and "agency" in wf_spec:
                        spec["agency"] = wf_spec["agency"]

        # --- load agents ---
        # spec.agency.agents is the ONLY canonical source.
        # spec.agents (flat shorthand) was removed — raise if present.
        if "agents" in spec:
            raise ValueError(
                f"spec.agents is no longer supported in {path}. "
                "Use spec.agency.agents instead (supports id, ref, role, delegates_to)."
            )
        agents: List[AgentManifest] = []
        raw_agents: List[Dict[str, Any]] = []
        _agency = spec.get("agency", {})
        _agency_agents = _agency.get("agents", []) if isinstance(_agency, dict) else []
        for entry in _agency_agents:
            if "ref" in entry:
                # Resolve ref relative to mas.yaml directory
                ref_path = base_dir / entry["ref"]
                agent, raw_agent = self._load_agent_ref(ref_path)
            else:
                # Inline agent dict
                agent, raw_agent = self._load_agent_inline(entry)
            # MAS-level id overrides the agent's metadata.name so that the
            # workflow and transport registry use the MAS-declared id.
            if "id" in entry:
                raw_agent["id"] = entry["id"]
                raw_agent["name"] = entry["id"]
                agent.agent_id = entry["id"]
                agent.name = entry["id"]
            agents.append(agent)
            raw_agents.append(raw_agent)

        # --- kind: Agent — wrap the document as a single-agent MAS ---
        # When the manifest is ``kind: Agent`` (not MAS/Workflow/App), the
        # document IS the agent — there's no spec.agents list.  Synthesise a
        # one-element agents list so the experiment runner can address it.
        if not agents and kind.lower() == "agent" and source_path:
            agent, raw_agent = self._load_agent_ref(source_path)
            agents.append(agent)
            raw_agents.append(raw_agent)

        # --- Convention-based skills_dir discovery ---
        # skills_dir is NOT part of the MAS manifest (it's infrastructure).
        # Convention: if ``./skills/`` exists relative to the MAS manifest,
        # auto-inject it into each agent that declares skills.
        # Legacy: explicit ``spec.skills_dir`` still accepted for backward compat.
        _mas_skills_dir = spec.get("skills_dir")  # legacy: explicit in spec
        if not _mas_skills_dir:
            _candidate = base_dir / "skills"
            if _candidate.is_dir():
                _mas_skills_dir = "skills"
        if _mas_skills_dir:
            _skills_dir_abs = str((base_dir / _mas_skills_dir).resolve())
            for ra in raw_agents:
                if ra.get("skills") and "skills_dir" not in ra:
                    ra["skills_dir"] = _skills_dir_abs

        # --- workflow (optional) ---
        # Canonical field name is ``workflow`` (topology only).
        workflow: Optional[WorkflowSpec] = None
        orch_data = spec.get("workflow")
        if orch_data:
            if isinstance(orch_data, str):
                # Path reference (e.g. ``workflow: workflows/default.yaml``).
                # Resolve relative to the MAS manifest directory and load the file.
                workflow_path = base_dir / orch_data
                if workflow_path.exists():
                    with open(workflow_path) as _wf:
                        wf_doc = yaml.safe_load(_wf) or {}
                    # Full manifest (kind: Workflow) — use the spec section.
                    # Legacy flat dicts have no "spec" key and are used as-is.
                    orch_data = wf_doc.get("spec", wf_doc) if "spec" in wf_doc else wf_doc
                else:
                    orch_data = {}
            # If spec.workflow has no nodes but spec.agency.agents declares the
            # topology (new format), synthesize nodes so WorkflowSpec sees a
            # complete spec without requiring duplicate declarations in mas.yaml.
            if isinstance(orch_data, dict) and not orch_data.get("nodes") and _agency_agents:
                orch_data = {
                    **orch_data,
                    "nodes": [
                        {
                            "id": a.get("id", ""),
                            "agent": a.get("id", ""),
                            "role": a.get("role", "specialist"),
                            "delegates_to": a.get("delegates_to", []),
                        }
                        for a in _agency_agents
                    ],
                }
            workflow = WorkflowSpec.from_dict(orch_data)

        # Resolve entry_agent: metadata takes priority, then workflow.entry, then
        # auto-infer when there is exactly one agent (single-agent MAS).
        # This allows mas.yaml files to omit the redundant metadata.entry_agent
        # field and declare the entry point exclusively inside workflow.entry.
        entry_agent = (
            metadata.get("entry_agent")
            or (workflow.entry if workflow else None)
            or (agents[0].agent_id if len(agents) == 1 else "")
        )

        # Build synthetic JSON-format dict for backward-compat (_raw, validator)
        # Pass resolved orch_data (already normalised from string path or inline dict).
        raw = self._to_json_compat(metadata, spec, raw_agents, data, orch_data or {})
        # Propagate resolved entry_agent into the compat dict so validators
        # and MasRuntime see a consistent value regardless of where it came from.
        if entry_agent and not raw.get("mas", {}).get("entry_agent"):
            raw.setdefault("mas", {})["entry_agent"] = entry_agent

        manifest = MASManifest(
            # New schema uses ``name``; legacy schema used ``id``.
            mas_id=metadata.get("name") or metadata.get("id", ""),
            version=metadata.get("version", "0.1.0"),
            description=metadata.get("description", ""),
            entry_agent=entry_agent,
            agents=agents,
            workflow=workflow,
            capabilities=spec.get("capabilities", {}),
            transport=spec.get("transport", {}),
            telemetry=spec.get("telemetry", {}),
            source_path=source_path,
            _raw=raw,
        )

        if not manifest.description:
            entry_m = manifest.entry_agent_manifest()
            if entry_m:
                agent_desc = entry_m.description or entry_m.name or entry_m.agent_id
                manifest.description = (
                    f"Multi-agent system orchestrated by {agent_desc}."
                )
            else:
                manifest.description = f"Multi-agent system: {manifest.mas_id}"

        manifest.ensure_workflow()
        return manifest

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _load_agent_ref(
        self, ref_path: Path
    ) -> tuple[AgentManifest, Dict[str, Any]]:
        """Load an agent from a per-agent YAML file."""
        with open(ref_path, "r", encoding="utf-8") as f:
            agent_data = yaml.safe_load(f)

        # Validate the agent file itself (non-strict: the MAS can be partially
        # assembled from files that vary in completeness).
        try:
            validate_manifest(
                agent_data,
                source=str(ref_path),
                kind="agent",
                strict=False,
                base_dir=ref_path.parent,
            )
        except Exception:  # noqa: BLE001  — validation errors are warnings here
            pass  # already emitted as logger.warning inside validate_manifest

        agent_meta = agent_data.get("metadata", {})
        agent_spec = agent_data.get("spec", {})
        agent_id = agent_meta.get("name", ref_path.stem)

        manifest = AgentManifest.from_dict(agent_data)
        # Augment with runtime fields from spec
        manifest = self._augment_from_spec(manifest, agent_spec)

        raw_agent = self._agent_to_runtime_dict(
            agent_id, agent_meta, agent_spec, agent_dir=ref_path.parent
        )
        return manifest, raw_agent

    def _load_agent_inline(
        self, entry: Dict[str, Any]
    ) -> tuple[AgentManifest, Dict[str, Any]]:
        """Load an agent from an inline dict.

        Supports two formats:

        1. **OASF / mas/v1 Agent format**: top-level ``metadata.name`` + ``spec.*``.
        2. **Workflow inline format**: flat ``id:`` at top level (used in
           ``kind: Workflow`` ``spec.agency.agents`` entries).  Fields are
           ``id``, ``role_ref``, ``tools``, ``skills_refs``, ``design_pattern``.
        """
        # Detect workflow inline format (flat id: without metadata wrapper).
        if "id" in entry and "metadata" not in entry:
            agent_id = entry["id"]
            agent_meta: Dict[str, Any] = {"name": agent_id}
            # Forward all entry fields as the spec so _agent_to_runtime_dict
            # can find system_prompt, models, role, skills, execution, etc.
            agent_spec: Dict[str, Any] = {
                k: v for k, v in entry.items() if k != "id"
            }
            manifest = AgentManifest(
                agent_id=agent_id,
                name=agent_id,
            )
            dp = entry.get("design_pattern", {})
            if dp:
                manifest.pattern_framework = dp.get("type", manifest.pattern_framework)
            manifest = self._augment_from_spec(manifest, agent_spec)
            raw_agent = self._agent_to_runtime_dict(agent_id, agent_meta, agent_spec)
            return manifest, raw_agent

        # Standard agent/v1 format (metadata wrapper).
        agent_meta = entry.get("metadata", {})
        agent_spec = entry.get("spec", {})
        agent_id = agent_meta.get("name", "unknown")

        manifest = AgentManifest.from_dict(entry)
        manifest = self._augment_from_spec(manifest, agent_spec)

        raw_agent = self._agent_to_runtime_dict(agent_id, agent_meta, agent_spec)
        return manifest, raw_agent

    @staticmethod
    def _augment_from_spec(
        manifest: AgentManifest, spec: Dict[str, Any]
    ) -> AgentManifest:
        """Populate runtime-level fields from the agent spec block."""
        models = spec.get("models", [])
        if models:
            manifest.llm_model = models[0].get("model")
            manifest.llm_api_base = models[0].get("api_base")

        dp = spec.get("design_pattern", {})
        if dp:
            manifest.pattern_framework = dp.get("type", manifest.pattern_framework)

        cm = spec.get("context_manager")
        if cm:
            manifest.context_manager_spec = cm if isinstance(cm, dict) else {"type": str(cm)}

        role = spec.get("role")
        if isinstance(role, dict):
            manifest.role_description = role.get("description", manifest.role_description)
            ref = role.get("instructions_ref")
            if ref:
                manifest.instructions_ref = ref

        # spec.description — preferred routing-facing description (new format).
        _spec_desc = spec.get("description", "")
        if _spec_desc:
            manifest.description = _spec_desc

        manifest.ontologies = spec.get("ontologies", manifest.ontologies)

        # intent: application-level purpose (used as AgentCard description fallback).
        # New format puts it inside spec.context.intent; legacy has spec.intent.
        _context = spec.get("context")
        _ctx_intent = _context.get("intent", "") if isinstance(_context, dict) else ""
        manifest.intent = spec.get("intent", "") or _ctx_intent

        # v1: skills is a flat list of names
        if "skills" in spec:
            manifest.skills = spec["skills"]

        return manifest

    @staticmethod
    def _agent_to_runtime_dict(
        agent_id: str,
        meta: Dict[str, Any],
        spec: Dict[str, Any],
        agent_dir: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """Produce a runtime agent dict from agent/v1 metadata and spec.

        Includes ``system_prompt``, ``spec_tools``, and ``_agent_dir`` so that
        the MAS runtime can register the correct prompt/tool providers.
        """
        models = spec.get("models", [])
        design_pattern = spec.get("design_pattern", {})
        raw: Dict[str, Any] = {
            "id": agent_id,
            "name": meta.get("display_name", meta.get("name", agent_id)),
            "pattern_framework": design_pattern.get("type", "react"),
            "pattern_params": design_pattern.get("params", {}),
            # True when spec.design_pattern was explicitly declared (not defaulted).
            "has_design_pattern": bool(design_pattern),
        }
        # Forward plugin_path so the MAS runtime can load external DPs.
        _dp_plugin_path = design_pattern.get("plugin_path")
        if _dp_plugin_path:
            raw["dp_plugin_path"] = _dp_plugin_path
        # spec.intent or spec.context.intent — application-level purpose.
        _rt_context = spec.get("context")
        _rt_ctx_intent = _rt_context.get("intent", "") if isinstance(_rt_context, dict) else ""
        intent = spec.get("intent", "") or _rt_ctx_intent
        if intent:
            raw["intent"] = intent
        # spec.description — routing-facing description (preferred, new format).
        spec_description = spec.get("description", "")
        if spec_description:
            raw["description"] = spec_description
        # spec.role.description — legacy routing text (backward compat).
        role_description = spec.get("role", {}).get("description", "") if isinstance(spec.get("role"), dict) else ""
        if role_description:
            raw["role_description"] = role_description
        # Effective description for AgentCard: spec.description > role.description > intent.
        if not raw.get("description"):
            raw["description"] = role_description or intent
        if models:
            raw["llm_model"] = models[0].get("model")
            raw["llm_api_base"] = models[0].get("api_base")
            raw["models"] = models

        # Pass system_prompt through so MAS runtime can build a ManifestPromptProvider.
        # Resolution: spec.system_prompt > spec.context.role (tutorial/simple format).
        system_prompt = spec.get("system_prompt")
        if not system_prompt:
            _ctx = spec.get("context")
            if isinstance(_ctx, dict):
                system_prompt = _ctx.get("role") or ""
        if system_prompt:
            raw["system_prompt"] = system_prompt

        # Forward spec.context dict so _build_agents can register
        # DefaultContextPlugin (tracked per-section context parts).
        _spec_context = spec.get("context")
        if isinstance(_spec_context, dict):
            raw["spec_context"] = _spec_context

        # New format: instructions live under spec.role.instructions (inline text)
        # or spec.role.instructions_ref (external file reference).  Both must be
        # included in the raw dict so that the content-addressed cache hash in
        # mas-lab reflects any change to agent instructions.
        _role_spec = spec.get("role", {}) if isinstance(spec.get("role"), dict) else {}
        _role_instructions = _role_spec.get("instructions", "")
        if _role_instructions:
            raw["role_instructions"] = _role_instructions
        _instructions_ref = _role_spec.get("instructions_ref")
        if _instructions_ref:
            raw["role_instructions_ref"] = str(_instructions_ref)

        # Pass tools list and agent directory so MAS runtime can load tools from
        # filesystem paths relative to the agent YAML location.
        # Use 'is not None' to distinguish absent (skip) from explicit [] (clear all tools).
        tools = spec.get("tools")
        if tools is not None:
            raw["spec_tools"] = tools
        if agent_dir is not None:
            raw["_agent_dir"] = str(agent_dir)

        # tools_ref: declarative JSON file listing tool names by identifier.
        # Forwarded as-is so runtime.py can resolve it relative to the MAS manifest dir.
        tools_ref = spec.get("tools_ref")
        if tools_ref:
            raw["tools_ref"] = tools_ref

        # skills: flat list of names passed to the skill plugin.
        skills = spec.get("skills")
        if skills is not None:
            raw["skills"] = skills

        # Skill filtering: forward include/exclude pattern lists verbatim.
        # These are used by build_skill_plugin to whitelist / blacklist .md stems.
        if "skills_include" in spec:
            raw["skills_include"] = spec["skills_include"]  # list[str] or []
        if "skills_exclude" in spec:
            raw["skills_exclude"] = spec["skills_exclude"]  # list[str] or []

        # tools_remove: names to strip from spec_tools (for ablation overlays).
        if "tools_remove" in spec:
            raw["tools_remove"] = spec["tools_remove"]  # list[str]

        # plugins: declarative list — forwarded so the MAS runtime can
        # instantiate and register each entry after the flavour stack is built.
        if "plugins" in spec:
            raw["plugins"] = spec["plugins"]  # list[dict]

        return raw

    @staticmethod
    def _to_json_compat(
        metadata: Dict[str, Any],
        spec: Dict[str, Any],
        raw_agents: List[Dict[str, Any]],
        original: Dict[str, Any],
        orch_data: Dict[str, Any] = None,
    ) -> Dict[str, Any]:
        """Build a JSON-format dict (``mas`` + ``agents``) for backward-compat.

        This mirrors the structure expected by ``MASSpecValidator`` so that
        YAML-loaded manifests can be validated by the same code path.

        ``orch_data`` is the *resolved* routing/workflow dict (may originate
        from an inline block or from loading a file reference).
        """
        orch = orch_data or {}
        return {
            "mas": {
                # New schema uses ``name``; legacy schema used ``id``.
                "id": metadata.get("name") or metadata.get("id", ""),
                "version": metadata.get("version", "0.1.0"),
                "description": metadata.get("description", ""),
                # entry_agent: metadata takes priority, then routing entry.
                "entry_agent": (
                    metadata.get("entry_agent")
                    or orch.get("entry", "")
                ),
                "transport": spec.get("transport", {}),
                "telemetry": spec.get("telemetry", {}),
            },
            "capabilities": spec.get("capabilities", {}),
            "agents": raw_agents,
            # Exposed as "workflow" for backward-compat with validators/runtime.
            "workflow": orch,
            "memory_stores": spec.get("memory_stores", {}),
            "mocking": spec.get("mocking", {}),
            # Preserve test_knowledge for check-run only when explicitly declared.
            **({"test_knowledge": original["test_knowledge"]} if "test_knowledge" in original else {}),
        }


def load_overlay_as_spec(overlay_path: Union[str, Path], overlay: dict) -> dict:
    """Resolve a ``kind: Patch`` into a merged spec dict.

    Searches for a sibling ``mas.yaml`` (parent/parent then parent of
    *overlay_path*), loads it via :class:`YAMLMASLoader`, applies patch
    payload (``spec.patch.telemetry``, ``spec.patch.capabilities``,
    ``spec.patch.mocking``, ``spec.patch.transport``, top-level
    ``test_knowledge``), and returns the merged raw spec dict.

    Args:
        overlay_path: Filesystem path to the patch YAML file.
        overlay: Parsed patch dict (already loaded by the caller).

    Returns:
        Merged spec dict (same shape as ``MASManifest._raw``).

    Raises:
        FileNotFoundError: If no sibling ``mas.yaml`` can be found.
        Exception: Any error raised by :class:`YAMLMASLoader`.
    """
    overlay_path = Path(overlay_path)
    candidates = [
        overlay_path.parent.parent / "mas.yaml",  # overlays/<name>.yaml → ../mas.yaml
        overlay_path.parent / "mas.yaml",
    ]
    mas_yaml: Optional[Path] = next((c for c in candidates if c.exists()), None)
    if mas_yaml is None:
        raise FileNotFoundError(
            f"Patch '{overlay_path.name}': could not find sibling mas.yaml "
            f"(tried {[str(c) for c in candidates]})"
        )

    manifest = YAMLMASLoader().load_mas(mas_yaml)
    spec = dict(manifest._raw)

    # Apply patch payload (RFC 7396 merge): data lives under spec.patch.
    overlay_spec = overlay.get("spec", {}).get("patch", {})
    _merge_patch(spec, overlay_spec)
    if "test_knowledge" in overlay:
        spec["test_knowledge"] = overlay["test_knowledge"]

    return spec
