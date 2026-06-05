"""Lab configuration for MAS runs — interactive demo and batch experiment.

Two concrete run types share a common base (``MASRunBase``):

- ``LabConfig``          (lab-config.yaml)  MAS live UI, one run at a time
- ``MASExperimentConfig``(mas-experiment.yaml)  MAS batch benchmarking, all scenarios × flavours

Scenario resolution
-------------------
Use :func:`discover_scenario_stems` and :func:`load_scenario_config` for any
code that needs to enumerate or load scenarios from a directory.  Both helpers
support overlay directories (``*.yaml`` MAS overlay files) as well
as legacy ``configs/`` directories (``*.json`` files).

Both share EvaluationSpec and the dataset loading conventions from the benchmark
package, so evaluation criteria, emulator manifests, etc. are identical.

LabConfig YAML structure::

    lab:
      name: "sre-triage"
      description: "SRE incident triage multi-agent demo"

      mas:
        configs_dir: "../sre-triage/configs"
        base_scenario: "baseline"

      scenarios:
        - id: "baseline"
          description: "Standard baseline"
        - id: "challenge-communication"
          description: "Agents with divergent ontologies"

      dataset:
        path: "./datasets/prompts.yaml"

      evaluation:
        method: "metrics"
        config:
          criteria: [correctness, response_time, collaboration_quality]

      output_dir: "./output"

      ui:
        port: 8088
        mode: "interactive"          # "interactive" | "automated"
        layout: "dag"
        node_positions:
          sre:       {x: 400, y: 100}
          telemetry: {x: 200, y: 250}

MASExperimentConfig YAML structure::

    experiment:
      name: "sre-triage-benchmark"
      description: "Batch evaluation of all SRE-triage scenarios"

      mas:
        configs_dir: "../sre-triage/configs"
        base_scenario: "baseline"

      scenarios:
        - id: "baseline"
        - id: "challenge-communication"

      dataset:
        path: "./datasets/benchmark.yaml"

      evaluation:
        method: "llm_judge"
        config:
          criteria: [correctness, collaboration_quality]

      output_dir: "./output"

      execution:
        n_runs: 3
        parallel_scenarios: 4
        timeout: 300

        emulation:                        # layered resource emulation
          infra:                           # L1: backing resources
            llm: live                      # live | mock | replay
            tools: live                    # live | mock | stub
            memory: live                   # live | mock | snapshot | seeded | ephemeral
            embeddings: live               # live | mock | replay
            state: live                    # live | snapshot | seeded | ephemeral | mock
          runtime:                         # L3: execution engine
            transport: local               # local | grpc | emulated
            cache: content-addressed       # content-addressed | disabled | forced
          intercept:                       # L3–L6: hook-level interception
            mitm: false
            hooks: []

      flavours:
        local:
          mode: "single_process"
          instrumentation: "otel"
        distributed:
          mode: "multi_process"

      plots:
        success_rate:
          type: "success_rate"
        latency:
          type: "latency_distribution"
          params:
            facet_by: "scenario"
"""

from __future__ import annotations

import logging
import yaml

logger = logging.getLogger(__name__)
from mas.lab.manifests import load_experiment_data
from mas.runtime.package_refs import resolve_path_ref
from pathlib import Path
from typing import Any, Dict, List, Optional
from dataclasses import dataclass, field

# Reuse EvaluationSpec and FlavourSpec from the benchmark package — no duplication.
from mas.lab.benchmark.experiment import EvaluationSpec, FlavourSpec, PlotSpec


# ---------------------------------------------------------------------------
# Scenario utilities — shared across lab, demo, and benchmark code paths
# ---------------------------------------------------------------------------

def discover_scenario_stems(scenarios_dir: Path) -> List[str]:
    """Return sorted scenario stems from *scenarios_dir*.

    Supports both overlay directories (``*.yaml`` files, excluding
    ``mas.yaml``) and legacy JSON config directories (``*.json`` files).
    If both formats exist for the same stem, they are deduplicated.
    """
    stems: set[str] = set()
    if not scenarios_dir.exists():
        return []
    for p in scenarios_dir.glob("*.json"):
        stems.add(p.stem)
    for p in scenarios_dir.glob("*.yaml"):
        if p.stem != "mas":
            stems.add(p.stem)
    return sorted(stems)


def load_scenario_config(
    scenarios_dir: Path,
    scenario_id: str,
    mas_yaml: Optional[Path] = None,
) -> tuple[dict, Path]:
    """Load a scenario config from *scenarios_dir*, overlay-first.

    Resolution order:
    1. ``<scenarios_dir>/<scenario_id>.yaml``  — MAS overlay applied on top
       of the base ``mas.yaml``.  By default ``mas.yaml`` is expected at
       ``<scenarios_dir>/../mas.yaml``; pass *mas_yaml* to override this when
       the experiment keeps overlays in a subdirectory that is not adjacent to
       the shared ``mas.yaml`` (e.g. ``experiments/02-injection/overlays/``).
    2. ``<scenarios_dir>/<scenario_id>.json``  — legacy standalone JSON config.

    Overlay spec fields propagated into the merged config:

    * ``spec.patch.capabilities``  → ``config["capabilities"]``  (merge/update)
    * ``spec.patch.telemetry``     → ``config["mas"]["telemetry"]`` (merge/update)
    * ``spec.patch.params``        → ``config["params"]`` (replace)
      Domain-specific key/value pairs opaque to the runner.  Consumers (e.g.
      the demo server) may extract and act on them — for instance by writing
      ``artifacts/scene.yaml`` from ``params.incident_fixture``.
    * ``spec.patch.tools_remove``  → ``config["tools_remove"]`` (replace list)
    * ``spec.patch.skills_exclude``→ ``config["skills_exclude"]`` (replace list)

    Returns
    -------
    (config_dict, base_path)
        *config_dict* is the fully merged MAS config ready for ``MasRuntime``.
        *base_path* is the anchor for relative-path resolution (the ``mas.yaml``
        parent for overlays; the JSON file for legacy configs).

    Raises
    ------
    FileNotFoundError
        When neither a ``.yaml`` overlay nor a ``.json`` config is found.
    """
    # 1. Prefer overlay file
    overlay_path = scenarios_dir / f"{scenario_id}.yaml"
    if overlay_path.exists():
        import yaml as _yaml
        from mas.runtime.manifest.loaders import YAMLMASLoader

        with open(overlay_path, "r", encoding="utf-8") as f:
            overlay = _yaml.safe_load(f)

        # Distinguish standalone MAS manifests from scenario overlays.
        # Files with ``kind: MAS`` (or ``kind: Workflow``) are full manifests
        # that define their own agents and topology — load them directly
        # instead of patching a base mas.yaml.
        _overlay_kind = (overlay or {}).get("kind", "")
        if _overlay_kind in ("MAS", "Workflow"):
            mas_manifest = YAMLMASLoader().load_mas(overlay_path, validate=False)
            config = dict(mas_manifest._raw)
            # Store raw overlay for cache key coverage even on full-manifest overlays.
            config["_overlay_hash_input"] = [overlay]
            return config, overlay_path

        # Resolve mas.yaml: explicit argument > sibling of configs_dir
        _mas_yaml: Path = mas_yaml if mas_yaml is not None else scenarios_dir.parent / "mas.yaml"
        if not _mas_yaml.exists():
            raise FileNotFoundError(
                f"mas.yaml not found for overlay {overlay_path}: expected at {_mas_yaml}"
            )
        mas_yaml = _mas_yaml
        # validate=False: allow single-agent Workflow manifests in lab overlay contexts.
        mas_manifest = YAMLMASLoader().load_mas(mas_yaml, validate=False)  # type: ignore[arg-type]
        config = dict(mas_manifest._raw)

        # Inject overlay plugins into each agent in the MAS config so that
        # MasRuntime._build_agents can load them at runtime.
        # Supports both:
        #   spec.plugins         (direct overlay format)
        #   spec.patch.plugins   (kind:Patch format used by locomo mem0 overlays)
        overlay_spec = overlay.get("spec", {}).get("patch", {}) if overlay else {}
        if overlay:
            _overlay_agent_plugins = (
                overlay.get("spec", {}).get("plugins")
                or overlay_spec.get("plugins")
            )
            if _overlay_agent_plugins and config.get("agents"):
                for _agent_cfg in config["agents"]:
                    _existing = list(_agent_cfg.get("plugins") or [])
                    _agent_cfg["plugins"] = _existing + list(_overlay_agent_plugins)

        if "capabilities" in overlay_spec:
            config.setdefault("capabilities", {}).update(overlay_spec["capabilities"])
        if "telemetry" in overlay_spec:
            config.setdefault("mas", {}).setdefault("telemetry", {}).update(
                overlay_spec["telemetry"]
            )
        # Domain-specific params — opaque to the runtime, consumed by the caller
        # (e.g. the demo server writes artifacts/scene.yaml from params.incident_fixture).
        if "params" in overlay_spec:
            config["params"] = overlay_spec["params"]
        # Tool / skill filtering declared at overlay level
        if "tools_remove" in overlay_spec:
            config["tools_remove"] = overlay_spec["tools_remove"]
        if "skills_exclude" in overlay_spec:
            config["skills_exclude"] = overlay_spec["skills_exclude"]
        # skills_include: global skills to ADD to every agent (array-append semantics
        # that RFC 7396 Merge Patch cannot express natively).
        if "skills_include" in overlay_spec:
            config["skills_include"] = overlay_spec["skills_include"]
        # Per-agent overrides: spec.agents.<id>.role.instructions / design_pattern / tools_remove
        if "agents" in overlay_spec:
            overlay_agents: dict = overlay_spec["agents"]
            agents_list: list = config.get("agents", [])
            for agent_cfg in agents_list:
                agent_id = agent_cfg.get("id", "")
                per_agent = overlay_agents.get(agent_id, {})
                if not per_agent:
                    continue
                # New schema: role.instructions → written to role_instructions for runtime
                _role_override = per_agent.get("role") or {}
                if isinstance(_role_override, dict) and _role_override.get("instructions"):
                    agent_cfg["role_instructions"] = _role_override["instructions"]
                    logger.info("[overlay] agent '%s': role.instructions overridden (scenario=%s)", agent_id, scenario_id)
                # Legacy flat key (kept for backward compat)
                for key in ("role_instructions", "design_pattern"):
                    if key in per_agent:
                        agent_cfg[key] = per_agent[key]
                        logger.info("[overlay] agent '%s': %s overridden (scenario=%s)", agent_id, key, scenario_id)
                if "tools_remove" in per_agent:
                    existing = set(agent_cfg.get("tools_remove") or [])
                    added = set(per_agent["tools_remove"]) - existing
                    agent_cfg["tools_remove"] = sorted(existing | set(per_agent["tools_remove"]))
                    if added:
                        logger.info("[overlay] agent '%s': tools_remove += %s (scenario=%s)", agent_id, sorted(added), scenario_id)
                # Per-agent tools: merge new tool names into spec_tools.
                if "tools" in per_agent:
                    existing_tools = list(agent_cfg.get("spec_tools") or [])
                    for t in per_agent["tools"]:
                        if t not in existing_tools:
                            existing_tools.append(t)
                    agent_cfg["spec_tools"] = existing_tools
                    logger.info("[overlay] agent '%s': spec_tools = %s (scenario=%s)", agent_id, existing_tools, scenario_id)
                # Per-agent skills (add): merge new skill names.
                if "skills" in per_agent:
                    existing_skills = list(agent_cfg.get("skills") or [])
                    existing_set = set(existing_skills)
                    for sk in (per_agent["skills"] or []):
                        if sk not in existing_set:
                            existing_skills.append(sk)
                            existing_set.add(sk)
                    agent_cfg["skills"] = existing_skills
                    logger.info("[overlay] agent '%s': skills = %s (scenario=%s)", agent_id, existing_skills, scenario_id)
                # Per-agent llm override: deep-merge so individual keys can change.
                if "llm" in per_agent:
                    if isinstance(per_agent["llm"], dict):
                        base_llm = agent_cfg.get("llm") or {}
                        base_llm.update(per_agent["llm"])
                        agent_cfg["llm"] = base_llm
                        # Also keep flat llm_model in sync for runtimes that read it
                        if "model" in per_agent["llm"]:
                            agent_cfg["llm_model"] = per_agent["llm"]["model"]
                    else:
                        agent_cfg["llm"] = per_agent["llm"]
                    logger.info("[overlay] agent '%s': llm overridden (scenario=%s)", agent_id, scenario_id)
            unresolved = set(overlay_agents) - {a.get("id") for a in agents_list}
            if unresolved:
                logger.warning(
                    "[overlay] spec.agents keys not matched in mas.yaml agents: %s",
                    ", ".join(sorted(unresolved)),
                )

        # agents_remove: strip agents by ID.  Runs after per-agent overrides so that
        # agents_add can re-introduce a differently-configured variant of the same ID.
        agents_remove_ids: list = overlay_spec.get("agents_remove", []) or []
        if agents_remove_ids and config.get("agents"):
            _remove_set = set(agents_remove_ids)
            config["agents"] = [
                a for a in config["agents"] if a.get("id") not in _remove_set
            ]
            logger.debug("[overlay] agents_remove: %s (scenario=%s)", agents_remove_ids, scenario_id)

        # agents_add: append new agent entries.  Idempotent — entries whose id
        # already exists in the (post-remove) list are skipped.
        # When an entry has a ``ref`` field, load and expand it via YAMLMASLoader
        # so the runtime receives the same fully-expanded dict as for base agents.
        agents_add_list: list = overlay_spec.get("agents_add", []) or []
        if agents_add_list:
            from mas.runtime.manifest.loaders import YAMLMASLoader as _YAMLMASLoader
            _loader = _YAMLMASLoader()
            # mas_yaml is guaranteed to be set at this point (overlay path is used)
            _mas_base = mas_yaml.parent  # type: ignore[union-attr]
            _existing_ids = {a.get("id") for a in config.get("agents", [])}
            for _new_agent in agents_add_list:
                _aid = _new_agent.get("id")
                if _aid in _existing_ids:
                    continue
                _ref = _new_agent.get("ref")
                if _ref:
                    # Resolve ref relative to mas.yaml parent and expand into
                    # a fully-materialised runtime dict (role_instructions,
                    # llm_model, spec_tools, _agent_dir, …).
                    _ref_path = (_mas_base / _ref).resolve()
                    try:
                        _, _expanded = _loader._load_agent_ref(_ref_path)
                        # Preserve the declared ID in case the agent YAML uses a
                        # different metadata.name (agent IDs are overlay-authoritative).
                        _expanded["id"] = _aid
                        config.setdefault("agents", []).append(_expanded)
                    except Exception as _e:
                        logger.warning(
                            "[overlay] agents_add '%s': failed to load ref %s: %s (scenario=%s)",
                            _aid, _ref, _e, scenario_id,
                        )
                        config.setdefault("agents", []).append(_new_agent)
                else:
                    # Inline agent entry (no ref): append as-is.
                    config.setdefault("agents", []).append(_new_agent)
                _existing_ids.add(_aid)
                logger.debug("[overlay] agents_add: %s (scenario=%s)", _aid, scenario_id)

        # Global design-pattern override: spec.patch.design_pattern → set
        # pattern_framework (and optional pattern_params) on ALL agents.
        # Ignores spec.target — applies to all agents in the MAS.
        dp_spec = overlay_spec.get("design_pattern")
        if dp_spec and config.get("agents"):
            dp_type = dp_spec.get("type", "react") if isinstance(dp_spec, dict) else str(dp_spec)
            dp_params = (dp_spec.get("config") or dp_spec.get("params") or {}) if isinstance(dp_spec, dict) else {}
            for _agent_cfg in config["agents"]:
                _agent_cfg["pattern_framework"] = dp_type
                if dp_params:
                    _agent_cfg.setdefault("pattern_params", {}).update(dp_params)
            logger.debug("[overlay] design_pattern set to '%s' for all agents (scenario=%s)", dp_type, scenario_id)

        # Workflow topology override: spec.patch.workflow → config["workflow"].
        if "workflow" in overlay_spec:
            config["workflow"] = overlay_spec["workflow"]
            # Sync mas.entry_agent: DynamicWorkflow reads config["mas"]["entry_agent"]
            # (set by yaml_mas.py from workflow.entry at load time) — keep in sync.
            _new_entry = overlay_spec["workflow"].get("entry")
            if _new_entry:
                config.setdefault("mas", {})["entry_agent"] = _new_entry
            logger.debug("[overlay] workflow overridden (scenario=%s)", scenario_id)

        # Governance policies injection: spec.governance → GovernancePolicyEngine
        # plugin injected into all agents.
        gov_spec = overlay.get("spec", {}).get("governance") if overlay else None
        if gov_spec and config.get("agents"):
            gov_plugin = {
                "module_path": "mas.runtime.contracts.governance.policy_engine",
                "class_name": "GovernancePolicyEngine",
                "priority": 10,
                "params": gov_spec,
            }
            for _agent_cfg in config["agents"]:
                _existing = list(_agent_cfg.get("plugins") or [])
                _agent_cfg["plugins"] = _existing + [gov_plugin]
            logger.debug("[overlay] governance policies injected (scenario=%s)", scenario_id)

        # Embed the full raw overlay in the config so _compute_run_hash captures
        # every overlay dimension automatically — including any fields not yet
        # handled by explicit overlay application above.  The hash function's
        # _materialize_config deep-copies the config dict, so _overlay_hash_input
        # flows into the SHA-256 payload without any extra plumbing.
        config["_overlay_hash_input"] = [overlay]

        return config, mas_yaml

    # 2. Legacy JSON fallback
    json_path = scenarios_dir / f"{scenario_id}.json"
    if json_path.exists():
        from mas.runtime.config import load_config
        return load_config(str(json_path)), json_path

    raise FileNotFoundError(
        f"Scenario '{scenario_id}' not found in {scenarios_dir} "
        f"(checked {scenario_id}.yaml and {scenario_id}.json)"
    )


def load_stacked_config(
    mas_yaml: Path,
    overlay_ids: List[str],
    overlays_dir: Optional[Path] = None,
) -> tuple[dict, Path]:
    """Stack multiple overlays in order on top of the base ``mas.yaml``.

    Kustomize-style: overlay files are read from *overlays_dir* (defaulting to
    ``<mas_yaml_parent>/overlays/``) and applied sequentially.  Each overlay
    merges its ``spec`` fields into the accumulated config using the same rules
    as :func:`load_scenario_config`.

    Parameters
    ----------
    mas_yaml:
        Absolute path to the ``mas.yaml`` manifest.
    overlay_ids:
        Ordered list of overlay IDs (file stems, without ``.yaml``).
    overlays_dir:
        Directory containing overlay YAML files.  When *None*, defaults to
        ``mas_yaml.parent / "overlays"``.  Pass an explicit path when the
        experiment keeps its overlays separate from the app (e.g. a lab
        referencing an app via ``mas.app``).

    Returns
    -------
    (config_dict, mas_yaml)
        *config_dict* is the fully merged MAS config ready for ``MasRuntime``.
        *mas_yaml* is returned as the base path (for relative-path resolution).

    Raises
    ------
    FileNotFoundError
        When ``mas_yaml`` or any overlay file is missing.
    """
    if not mas_yaml.exists():
        raise FileNotFoundError(f"mas.yaml not found: {mas_yaml}")

    import yaml as _yaml
    from mas.runtime.manifest.loaders import YAMLMASLoader

    # validate=False: allow single-agent Workflow manifests in lab overlay contexts.
    mas_manifest = YAMLMASLoader().load_mas(mas_yaml, validate=False)
    config = dict(mas_manifest._raw)

    _overlays_dir = overlays_dir if overlays_dir is not None else mas_yaml.parent / "overlays"
    _applied_overlays: list = []
    for overlay_id in overlay_ids:
        overlay_path = _overlays_dir / f"{overlay_id}.yaml"
        if not overlay_path.exists():
            raise FileNotFoundError(
                f"Overlay '{overlay_id}' not found: {overlay_path}"
            )
        with open(overlay_path, "r", encoding="utf-8") as _f:
            overlay = _yaml.safe_load(_f)
        overlay_spec = overlay.get("spec", {}).get("patch", {})
        if "capabilities" in overlay_spec:
            config.setdefault("capabilities", {}).update(overlay_spec["capabilities"])
        if "telemetry" in overlay_spec:
            config.setdefault("mas", {}).setdefault("telemetry", {}).update(
                overlay_spec["telemetry"]
            )
        if "params" in overlay_spec:
            config["params"] = overlay_spec["params"]
        if "tools_remove" in overlay_spec:
            config["tools_remove"] = overlay_spec["tools_remove"]
        if "skills_exclude" in overlay_spec:
            config["skills_exclude"] = overlay_spec["skills_exclude"]
        if "skills_include" in overlay_spec:
            config["skills_include"] = overlay_spec["skills_include"]
        # Per-agent overrides: spec.agents.<id>.role.instructions / design_pattern / tools_remove
        if "agents" in overlay_spec:
            overlay_agents: dict = overlay_spec["agents"]
            agents_list: list = config.get("agents", [])
            for agent_cfg in agents_list:
                agent_id = agent_cfg.get("id", "")
                per_agent = overlay_agents.get(agent_id, {})
                if not per_agent:
                    continue
                # New schema: role.instructions → written to role_instructions for runtime
                _role_override = per_agent.get("role") or {}
                if isinstance(_role_override, dict) and _role_override.get("instructions"):
                    agent_cfg["role_instructions"] = _role_override["instructions"]
                # Legacy flat key (kept for backward compat)
                for key in ("role_instructions", "design_pattern"):
                    if key in per_agent:
                        agent_cfg[key] = per_agent[key]
                if "tools_remove" in per_agent:
                    existing = set(agent_cfg.get("tools_remove") or [])
                    agent_cfg["tools_remove"] = sorted(existing | set(per_agent["tools_remove"]))
                if "tools" in per_agent:
                    existing_tools = list(agent_cfg.get("spec_tools") or [])
                    for t in per_agent["tools"]:
                        if t not in existing_tools:
                            existing_tools.append(t)
                    agent_cfg["spec_tools"] = existing_tools
                if "skills" in per_agent:
                    existing_skills = list(agent_cfg.get("skills") or [])
                    existing_set = set(existing_skills)
                    for sk in (per_agent["skills"] or []):
                        if sk not in existing_set:
                            existing_skills.append(sk)
                            existing_set.add(sk)
                    agent_cfg["skills"] = existing_skills
                if "llm" in per_agent:
                    if isinstance(per_agent["llm"], dict):
                        base_llm = agent_cfg.get("llm") or {}
                        base_llm.update(per_agent["llm"])
                        agent_cfg["llm"] = base_llm
                        if "model" in per_agent["llm"]:
                            agent_cfg["llm_model"] = per_agent["llm"]["model"]
                    else:
                        agent_cfg["llm"] = per_agent["llm"]

        # agents_remove: strip agents by ID.
        _agents_remove: list = overlay_spec.get("agents_remove", []) or []
        if _agents_remove and config.get("agents"):
            _rm_set = set(_agents_remove)
            config["agents"] = [a for a in config["agents"] if a.get("id") not in _rm_set]

        # agents_add: append new agent entries (idempotent by ID, ref-expanded).
        _agents_add: list = overlay_spec.get("agents_add", []) or []
        if _agents_add:
            from mas.runtime.manifest.loaders import YAMLMASLoader as _YAMLMASLoader
            _loader2 = _YAMLMASLoader()
            _existing_ids = {a.get("id") for a in config.get("agents", [])}
            for _new_agent in _agents_add:
                _aid = _new_agent.get("id")
                if _aid in _existing_ids:
                    continue
                _ref = _new_agent.get("ref")
                if _ref:
                    _ref_path = (mas_yaml.parent / _ref).resolve()
                    try:
                        _, _expanded = _loader2._load_agent_ref(_ref_path)
                        _expanded["id"] = _aid
                        config.setdefault("agents", []).append(_expanded)
                    except Exception as _e:
                        logger.warning("[overlay] agents_add '%s': ref load failed: %s", _aid, _e)
                        config.setdefault("agents", []).append(_new_agent)
                else:
                    config.setdefault("agents", []).append(_new_agent)
                _existing_ids.add(_aid)

        # Global design-pattern override: spec.patch.design_pattern
        dp_spec = overlay_spec.get("design_pattern")
        if dp_spec and config.get("agents"):
            dp_type = dp_spec.get("type", "react") if isinstance(dp_spec, dict) else str(dp_spec)
            dp_params = (dp_spec.get("config") or dp_spec.get("params") or {}) if isinstance(dp_spec, dict) else {}
            for _agent_cfg in config["agents"]:
                _agent_cfg["pattern_framework"] = dp_type
                if dp_params:
                    _agent_cfg.setdefault("pattern_params", {}).update(dp_params)

        # Workflow topology override
        if "workflow" in overlay_spec:
            config["workflow"] = overlay_spec["workflow"]
            _new_entry = overlay_spec["workflow"].get("entry")
            if _new_entry:
                config.setdefault("mas", {})["entry_agent"] = _new_entry

        # Governance policies injection
        gov_spec = overlay.get("spec", {}).get("governance") if overlay else None
        if gov_spec and config.get("agents"):
            gov_plugin = {
                "module_path": "mas.runtime.contracts.governance.policy_engine",
                "class_name": "GovernancePolicyEngine",
                "priority": 10,
                "params": gov_spec,
            }
            for _agent_cfg in config["agents"]:
                _existing = list(_agent_cfg.get("plugins") or [])
                _agent_cfg["plugins"] = _existing + [gov_plugin]

        # Overlay-level plugins injection (spec.plugins)
        if overlay:
            _overlay_plugins = overlay.get("spec", {}).get("plugins")
            if _overlay_plugins and config.get("agents"):
                for _agent_cfg in config["agents"]:
                    _existing = list(_agent_cfg.get("plugins") or [])
                    _agent_cfg["plugins"] = _existing + list(_overlay_plugins)

        # Accumulate raw overlay for cache key (see load_scenario_config for rationale).
        _applied_overlays.append(overlay)

    # Embed all applied overlays so _compute_run_hash sees every dimension.
    config["_overlay_hash_input"] = _applied_overlays

    return config, mas_yaml


# ---------------------------------------------------------------------------
# MAS-specific specs (parallel to AgentSpec / FlavourSpec in experiment.py)
# ---------------------------------------------------------------------------

@dataclass
class MASScenarioSpec:
    """One selectable scenario — shared by LabConfig and MASExperimentConfig.

    Parallel to a *variant* in ExperimentConfig: it names one execution
    context for the MAS, optionally overlaying extra configuration on top of
    the base JSON config.
    """

    id: str
    """Scenario ID shown in reports and used as run directory name."""

    description: str = ""
    """Human-readable label shown in the UI dropdown or benchmark report."""

    version: Optional[int] = None
    """Scenario version — tracks overlay iteration history.

    When set, the output directory for this scenario is named
    ``{id}.v{version}`` instead of plain ``{id}``, so that runs from
    different overlay iterations coexist under the same experiment and can be
    compared directly.

    Declare this in the experiment YAML when an overlay has been deliberately
    revised (e.g.  after a new suppression technique is found)::

        scenarios:
          - id: c7-missing-evidence
            version: 2
            description: "Revised — stronger suppression via explicit negative"
          - id: baseline

    Omit ``version`` (or set ``version: 1``) for the first iteration of a
    scenario; increment it whenever the overlay definition changes in a way
    that would invalidate comparison with previous runs.
    """

    overlays: List[str] = field(default_factory=list)
    """Ordered list of overlay IDs to stack on top of mas.yaml.

    Kustomize-style: each entry names a file in the MAS use-case
    ``overlays/`` directory (without ``.yaml`` extension).  The overlays
    are applied in order, so later entries override earlier ones.

    Examples::

        overlays: [baseline]                          # single overlay
        overlays: [baseline, challenge-common-ground] # base + stressor

    Single-value (legacy) form is also accepted for backward compatibility::

        overlay: baseline  # promoted to overlays: [baseline]
    """

    tags: List[str] = field(default_factory=list)
    """Optional labels for grouping / filtering (e.g. ["challenge", "hard"])."""

    user_prompt: str = ""
    """Optional default prompt pre-filled in the topbar when this scenario is selected."""

    flavour: Optional[str] = None
    """Optional per-scenario flavour override.

    When set, this scenario uses the named flavour file instead of the
    experiment-level ``default_flavour``.  Resolved from the same
    search paths (experiment-local ``flavours/``, workspace root, bundled).
    """

    pipeline_resources: List[Dict[str, Any]] = field(default_factory=list)
    """Scoped resource declarations local to this scenario.

    Resources declared here are visible only to pipeline steps executing
    within this scenario (or narrower scopes).  They are merged with
    experiment-level ``pipeline_resources`` at execution time; a
    scenario-level resource with the same name overrides the
    experiment-level one.
    """

    @property
    def output_dir_name(self) -> str:
        """Return the directory name to use for this scenario's outputs.

        Returns ``{id}.v{version}`` when *version* is set, plain ``{id}``
        otherwise (backward-compatible for unversioned scenarios).
        """
        if self.version is not None:
            return f"{self.id}.v{self.version}"
        return self.id

    @classmethod
    def from_dict(cls, data: Dict[str, Any], base_dir: Path) -> "MASScenarioSpec":
        # Prefer the new list form; fall back to legacy singular "overlay" string.
        overlays: List[str] = []
        if "overlays" in data:
            v = data["overlays"]
            overlays = list(v) if isinstance(v, (list, tuple)) else [str(v)]
        elif "overlay" in data:
            v = data["overlay"]
            overlays = list(v) if isinstance(v, (list, tuple)) else [str(v)]
        # Parse version: accept int or string (e.g. "2" or 2)
        raw_version = data.get("version")
        version: Optional[int] = int(raw_version) if raw_version is not None else None
        return cls(
            id=data["id"],
            description=data.get("description", ""),
            version=version,
            overlays=overlays,
            flavour=data.get("flavour"),
            tags=data.get("tags", []),
            user_prompt=data.get("user_prompt", ""),
            pipeline_resources=data.get("pipeline_resources", []),
        )


@dataclass
class MASSpec:
    """Pointer to a MAS use-case (parallel to AgentSpec for single agents).

    A MAS use-case is a directory holding named scenario files.  Supports two
    resolution strategies:

    * **manifest** (new):  ``manifest: path/to/mas.yaml`` — overlays are
      loaded from ``<manifest_parent>/overlays/``.  Preferred for unified
      ``experiment.yaml`` files where scenarios declare
      ``overlays: [list]``.
    * **configs_dir** (legacy):  ``configs_dir: path/to/configs/`` — each
      ``<scenario_id>.yaml`` file is an overlay applied on top of the
      sibling ``mas.yaml``.

    Both overlay directories (``overlays/*.yaml``) and legacy JSON
    config directories (``configs/*.json``) are supported for auto-discovery.
    """

    configs_dir: Optional[Path] = None
    """Absolute path to the scenario directory (``overlays/`` or ``configs/``)."""

    manifest: Optional[Path] = None
    """Absolute path to the MAS ``mas.yaml`` manifest.

    When set, ``configs_dir`` defaults to ``manifest.parent / "overlays"``
    for auto-discovery and backward-compat helpers.
    """

    base_scenario: str = "baseline"
    """Default scenario to load on startup."""

    @property
    def effective_configs_dir(self) -> Optional[Path]:
        """Return configs_dir or derive it from the manifest parent."""
        if self.configs_dir:
            return self.configs_dir
        if self.manifest:
            return self.manifest.parent / "overlays"
        return None

    @classmethod
    def from_dict(cls, data: Dict[str, Any], base_dir: Path) -> "MASSpec":
        # ── app: <name>  (preferred — resolves from mas-apps registry) ──────
        if "app" in data:
            from mas.apps import get_app
            manifest = get_app(data["app"]) / "mas.yaml"
            configs_dir: Optional[Path] = None
            if "configs_dir" in data:
                configs_dir = resolve_path_ref(str(data["configs_dir"]), base_dir)
            return cls(
                manifest=manifest,
                configs_dir=configs_dir,
                base_scenario=data.get("base_scenario", "baseline"),
            )
        # ── manifest: path/to/mas.yaml  (explicit path) ──────────────────────
        if "manifest" in data:
            manifest = resolve_path_ref(str(data["manifest"]), base_dir)
            configs_dir = None
            if "configs_dir" in data:
                configs_dir = resolve_path_ref(str(data["configs_dir"]), base_dir)
            return cls(
                manifest=manifest,
                configs_dir=configs_dir,
                base_scenario=data.get("base_scenario", "baseline"),
            )
        # ── configs_dir: path/  (legacy) ─────────────────────────────────────
        if "configs_dir" not in data:
            raise ValueError(
                "MASSpec requires one of: 'app', 'manifest', or 'configs_dir'. "
                f"Got keys: {list(data.keys())}"
            )
        configs_dir = resolve_path_ref(str(data["configs_dir"]), base_dir)
        return cls(
            configs_dir=configs_dir,
            base_scenario=data.get("base_scenario", "baseline"),
        )


# ---------------------------------------------------------------------------
# UISpec — typed demo hints (used by LabConfig)
# ---------------------------------------------------------------------------

@dataclass
class UISpec:
    """Demo-specific UI configuration hints.

    Attributes
    ----------
    port:
        HTTP port for the demo UI server.  ``None`` means "use the CLI
        ``--port`` argument" (i.e. not explicitly set in lab.yaml).
    mode:
        ``"interactive"`` (user drives) or ``"automated"`` (runs without input).
    layout:
        Graph layout hint for the topology visualiser (``"dag"``, ``"grid"``, ``"default"``).
    node_positions:
        Optional per-agent canvas coordinates ``{agent_id: {x: float, y: float}}``.
        When provided, the UI pins agents at these positions instead of auto-laying them out.
    """

    port: Optional[int] = None
    mode: str = "interactive"
    layout: str = "default"
    node_positions: Dict[str, Dict[str, float]] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "UISpec":
        return cls(
            port=data.get("port"),  # None when absent — caller falls back to CLI --port
            mode=data.get("mode", "interactive"),
            layout=data.get("layout", "default"),
            node_positions=data.get("node_positions", {}),
        )


# ---------------------------------------------------------------------------
# EmulationSpec — layered resource emulation for controlled experiments
# ---------------------------------------------------------------------------

@dataclass
class InfraEmulationSpec:
    """L1 infrastructure emulation: which backing resources are live vs controlled.

    In a controlled experiment the researcher varies one parameter while holding
    everything else stable.  When the independent variable lives at a layer above
    infrastructure (e.g. design pattern, governance policy, coordination topology),
    the layers below must be **deterministic**.  ``InfraEmulationSpec`` declares
    how each resource class is handled:

    * ``live``   — real remote call (network latency, non-determinism, cost)
    * ``mock``   — canned in-process response (zero latency, deterministic, free)
    * ``replay`` — play back a recorded response from the trace cache
    * ``stub``   — minimal implementation that satisfies the contract interface
    * ``ephemeral`` — memory that exists only for the duration of a single run

    The lab runner resolves these declarations into concrete plugin bindings
    before each scenario execution.  ``live`` is the default for production;
    ``mock`` / ``replay`` for CI and offline reproducibility.
    """

    llm: str = "live"
    """LLM model access: ``live`` | ``mock`` | ``replay``.

    ``mock``   → MockModelAccess (no network, canned responses).
    ``replay`` → responses served from the content-addressed trace cache.
    ``live``   → real LLM endpoint (via flavour).
    """

    tools: str = "live"
    """Tool backends: ``live`` | ``mock`` | ``stub``.

    ``mock`` → tools return fixed synthetic results (e.g. web_search always
    returns a canned snippet).  ``stub`` → tools satisfy the ToolContract
    interface but perform no real work.
    """

    memory: str = "live"
    """Semantic memory & workspace files: ``live`` | ``mock`` | ``snapshot`` | ``seeded`` | ``ephemeral``.

    ``ephemeral``  → in-memory store discarded after each run (InMemoryBackend).
    ``snapshot``   → memory restored from a checkpoint before each run
                     (deterministic starting knowledge base).
    ``seeded``     → memory initialised from a fixture then evolves freely.
    ``mock``       → memory search returns canned results regardless of
                     what was indexed (isolates reasoning from retrieval).
    ``live``       → real persistent storage (production default).
    """

    embeddings: str = "live"
    """Embedding service: ``live`` | ``mock`` | ``replay``.

    ``mock``   → returns a fixed-dimension zero/random vector (deterministic,
                 no network call).  Sufficient when the experiment does not
                 study retrieval quality.
    ``replay`` → embeddings served from a prior recorded trace.
    ``live``   → real embedding endpoint (via flavour).
    """

    state: str = "live"
    """External global state (KG, shared scratchpad, cross-agent blackboard):
    ``live`` | ``snapshot`` | ``seeded`` | ``ephemeral`` | ``mock``.

    Covers any mutable shared state that is *not* the semantic memory store
    (which has its own field).  Examples: knowledge graphs, shared context
    variables, external databases written to by tools.
    """

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "InfraEmulationSpec":
        return cls(
            llm=data.get("llm", "live"),
            tools=data.get("tools", "live"),
            memory=data.get("memory", "live"),
            embeddings=data.get("embeddings", "live"),
            state=data.get("state", "live"),
        )


@dataclass
class RuntimeEmulationSpec:
    """L3 execution-engine emulation: how the runtime itself is controlled.

    Controls the runtime execution machinery independently of the resources
    it accesses (L1).  The key mechanism is the **content-addressed trace
    cache**: when ``cache`` is ``content-addressed``, a run that matches a
    previous (manifest, prompt, model, run_idx) fingerprint is skipped
    entirely — the cached trace is symlinked in place.  This is **execution
    replay**, not LLM replay: the entire MAS run (including all delegation,
    tool calls, and governance checks) is replayed from the event stream.

    ``transport`` controls agent-to-agent communication, which can be fully
    emulated in-process (``local``), routed over real gRPC (``grpc``), or
    simulated (``emulated``) with delay injection and message loss.
    """

    transport: str = "local"
    """Agent communication: ``local`` | ``grpc`` | ``emulated``."""

    cache: str = "content-addressed"
    """Trace cache policy: ``content-addressed`` | ``disabled`` | ``forced``.

    ``content-addressed`` — skip runs whose fingerprint already exists
    in the global cache (default, enables incremental experimentation).
    ``disabled`` — always execute live (useful for latency measurement).
    ``forced`` — fail if cache miss (fully offline replay).
    """

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RuntimeEmulationSpec":
        return cls(
            transport=data.get("transport", "local"),
            cache=data.get("cache", "content-addressed"),
        )


@dataclass
class InterceptSpec:
    """L3–L6 hook-level interception: MITM and fault injection.

    While overlays define *what* is intercepted (via ``capabilities.mitm``
    rules), this block declares the *experimental intent*: that hook-level
    interception is active and which hooks are targeted.  This makes the
    controlled-experiment design explicit in the experiment YAML, not buried
    in overlay files.

    When ``mitm`` is ``true``, the benchmark runner verifies that at least
    one scenario has a MITM overlay — a safety check that the interception
    is intentional, not accidental.
    """

    mitm: bool = False
    """Whether MITM hook interception is active in this experiment."""

    hooks: List[str] = field(default_factory=list)
    """Optional list of targeted hooks (e.g. ``["on_pre_llm_call"]``).

    Informational — used in experiment metadata and reports.
    """

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "InterceptSpec":
        return cls(
            mitm=data.get("mitm", False),
            hooks=data.get("hooks", []),
        )


@dataclass
class EmulationSpec:
    """Declares which layers of the execution stack are live vs controlled.

    The MAS-Lab architecture emulates the full execution engine (which in
    production might be Kubernetes, a gRPC mesh, real LLM endpoints, etc.).
    A controlled experiment requires **varying a single parameter** while
    keeping all other layers stable.  ``EmulationSpec`` makes this explicit:

    * **infra** (L1) — backing resources: LLM, tools, memory, embeddings, external state
    * **runtime** (L3) — execution engine: transport, trace cache
    * **intercept** (L3–L6) — hook-level interception: MITM, fault injection

    Layers not listed here (L2 structural, L5 trajectory, L6 governance,
    L7 interpretability, L8 evolution) are controlled via the specification
    itself (overlays, patches) or via post-hoc analysis, not via emulation.

    Example — study the effect of a design-pattern change (L5 independent
    variable) while holding infrastructure deterministic::

        emulation:
          infra:
            llm: replay        # L1: deterministic LLM responses from cache
            tools: mock        # L1: deterministic tool outputs
            memory: snapshot   # L1: memory restored from checkpoint
            embeddings: mock   # L1: fixed embedding vectors
          runtime:
            cache: content-addressed
          intercept:
            mitm: false        # no hook interception in this experiment
    """

    infra: InfraEmulationSpec = field(default_factory=InfraEmulationSpec)
    """L1 infrastructure emulation."""

    runtime: RuntimeEmulationSpec = field(default_factory=RuntimeEmulationSpec)
    """L3 execution-engine emulation."""

    intercept: InterceptSpec = field(default_factory=InterceptSpec)
    """L3–L6 hook-level interception."""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "EmulationSpec":
        return cls(
            infra=InfraEmulationSpec.from_dict(data.get("infra", {})),
            runtime=RuntimeEmulationSpec.from_dict(data.get("runtime", {})),
            intercept=InterceptSpec.from_dict(data.get("intercept", {})),
        )


# ---------------------------------------------------------------------------
# ExecutionSpec — batch execution parameters (used by MASExperimentConfig)
# ---------------------------------------------------------------------------

@dataclass
class MASExecutionSpec:
    """Batch execution parameters for MASExperimentConfig.

    Parallel to the ``execution:`` block in single-agent ``ExperimentConfig``.
    """

    n_runs: int = 3
    """Number of times each scenario × flavour combination is executed."""

    parallel_scenarios: int = 4
    """Maximum number of concurrent MAS runs."""

    timeout: int = 300
    """Per-run timeout in seconds."""

    pause_between_runs: float = 1.0
    """Pause in seconds between runs to let resources settle."""

    replay: Optional["ReplaySpec"] = None
    """Multi-turn replay configuration.  When set, dataset items with a
    ``turns`` list are executed as multi-turn conversations."""

    emulation: EmulationSpec = field(default_factory=EmulationSpec)
    """Layered emulation configuration.

    Declares which layers of the execution stack are live vs controlled
    (mocked / replayed / intercepted).  This is the mechanism that enables
    controlled experiments: vary one parameter, keep the rest stable.
    """

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MASExecutionSpec":
        replay_data = data.get("replay")
        emulation_data = data.get("emulation", {})
        return cls(
            n_runs=data.get("n_runs", 3),
            parallel_scenarios=data.get("parallel_scenarios", 4),
            timeout=data.get("timeout", 300),
            pause_between_runs=data.get("pause_between_runs", 1.0),
            replay=ReplaySpec.from_dict(replay_data) if replay_data else None,
            emulation=EmulationSpec.from_dict(emulation_data),
        )


# ---------------------------------------------------------------------------
# ReplaySpec — multi-turn conversation replay configuration
# ---------------------------------------------------------------------------

@dataclass
class ReplaySpec:
    """Controls how multi-turn dataset items are replayed.

    When a dataset item contains a ``turns`` list, the benchmark runner
    feeds each turn sequentially to the same MAS runtime instance (preserving
    session context).  The ``replay`` block in the experiment YAML controls
    additional replay behaviour.

    Modes
    -----
    ``scripted``  (default)
        Every turn in ``item.turns`` is replayed exactly as written.
        HITL responses are injected from the dataset.

    ``cache-and-diverge``
        Uses the trace-cache from a previous run.  Replays cached turns until
        data diverges, then continues live.

    HITL source
    -----------
    ``dataset``
        HITL responses are read from the ``turns`` list.

    ``recording``
        HITL responses are loaded from a recording file (``agent-runtime --record``).
    """

    mode: str = "scripted"
    """Replay mode: ``scripted`` or ``cache-and-diverge``."""

    hitl_source: str = "dataset"
    """Source for HITL responses: ``dataset`` or ``recording``."""

    recording_path: Optional[str] = None
    """Path to a recording JSON (when hitl_source='recording')."""

    diverge_from_cache: bool = True
    """In cache-and-diverge mode, continue live after first divergence."""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ReplaySpec":
        return cls(
            mode=data.get("mode", "scripted"),
            hitl_source=data.get("hitl_source", "dataset"),
            recording_path=data.get("recording_path"),
            diverge_from_cache=data.get("diverge_from_cache", True),
        )


# ---------------------------------------------------------------------------
# PipelineStepSpec — one step in an inline experiment pipeline
# ---------------------------------------------------------------------------

@dataclass
class PipelineStepSpec:
    """Specification for a single step in an inline experiment pipeline.

    Inline pipeline steps are declared inside the ``pipeline:`` section of
    an experiment YAML and are expanded / executed automatically after the
    benchmark run completes.

    **v1 format** — flat list with ``per_scenario: true``:

    .. code-block:: yaml

        pipeline:
          - name: normalize
            type: normalize_events
            per_scenario: true
            config:
              log_path: "{events_jsonl}"

    **v2 format** — level-scoped with ``in:``/``out:`` artifact references:

    .. code-block:: yaml

        run:
          pipeline:
            - name: normalize
              type: normalize_events
              in: trace
              out: kg

    Both formats are supported.  v2 is detected when the experiment YAML
    contains ``run:``, ``test:``, or ``scenario:`` level sections.
    """

    type: str
    """Step type key (e.g. ``eval_ioc``, ``processor``, ``normalize_events``)."""

    name: Optional[str] = None
    """Optional explicit step name.  Auto-generated when absent."""

    per_scenario: bool = False
    """(v1) When True, expand this step once for each scenario."""

    phase: str = "post"
    """Execution phase: ``pre`` (before benchmark loop) or ``post`` (after)."""

    scope: str = ""
    """Execution scope assigned by the level section (``run``, ``test``,
    ``scenario``, ``experiment``).  In v1, set explicitly or inferred
    from ``per_scenario``."""

    config: Dict[str, Any] = field(default_factory=dict)
    """Step-type-specific configuration (merged with injected template vars)."""

    depends_on: List[str] = field(default_factory=list)
    """Names of steps that must complete before this step runs."""

    inputs: List[str] = field(default_factory=list)
    """(v2) Input artifact names.  When a step at level L references an
    artifact from level L-1, it fans in all instances."""

    outputs: List[str] = field(default_factory=list)
    """(v2) Output artifact names.  Must match artifacts declared at the
    step's level."""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PipelineStepSpec":
        # Parse in/out — accept scalar or list
        raw_in = data.get("in", [])
        inputs = [raw_in] if isinstance(raw_in, str) else list(raw_in)
        raw_out = data.get("out", [])
        outputs = [raw_out] if isinstance(raw_out, str) else list(raw_out)

        return cls(
            type=data["type"],
            name=data.get("name"),
            per_scenario=data.get("per_scenario", False),
            phase=data.get("phase", "post"),
            scope=data.get("scope", ""),
            config=data.get("config", {}),
            depends_on=data.get("depends_on", []),
            inputs=inputs,
            outputs=outputs,
        )


# ---------------------------------------------------------------------------
# ArtifactSpec — named data product at a hierarchy level
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Artifact type registry
# ---------------------------------------------------------------------------

# Default path templates keyed by artifact type.
# Users can register custom types via ``register_artifact_type()``.
_ARTIFACT_TYPE_REGISTRY: Dict[str, Dict[str, Any]] = {
    "trace": {
        "path": "{run_dir}/traces/events.jsonl",
        "format": "jsonl",
        "description": "Raw observability event stream from a single run.",
    },
    "run_info": {
        "path": "{run_dir}/run_info.json",
        "format": "json",
        "description": "Run metadata (hash, model, timing, status).",
    },
    "knowledge_graph": {
        "path": "{run_dir}/kg.json",
        "format": "json",
        "description": "Ontology-annotated knowledge graph from trace normalization.",
    },
    "normalized_trace": {
        "path": "{run_dir}/normalized_trace.jsonl",
        "format": "jsonl",
        "description": "Normalized event stream (after ontology annotation).",
    },
    "metrics": {
        "path": "{level_dir}/metrics.json",
        "format": "json",
        "schema": "artefacts/metrics.schema.json",
        "description": "Quality metrics computed by evaluation providers.",
    },
    "dataframe": {
        "path": "{level_dir}/data.csv",
        "format": "csv",
        "description": "Tidy CSV dataframe for analysis and plotting.",
    },
    "plot": {
        "path": "{level_dir}/plot.png",
        "format": "png",
        "description": "Visualization output (PNG, SVG, HTML, or PDF).",
    },
}

# Keep backward compat alias
_ARTIFACT_DEFAULT_PATHS: Dict[str, str] = {
    k: v["path"] for k, v in _ARTIFACT_TYPE_REGISTRY.items()
}


def register_artifact_type(
    name: str,
    path: str,
    format: str = "json",
    description: str = "",
    schema: Optional[str] = None,
) -> None:
    """Register a custom artifact type.

    Custom types can then be referenced in experiment YAML::

        artifacts:
            my_data: my_custom_type

    Args:
        name: Type identifier (e.g. ``"embeddings"``).
        path: Default path template with ``{run_dir}``/``{level_dir}`` vars.
        format: File format hint (``json``, ``csv``, ``jsonl``, ``parquet``, ``png``).
        description: Human-readable description.
        schema: Optional JSON schema path for validation.
    """
    _ARTIFACT_TYPE_REGISTRY[name] = {
        "path": path,
        "format": format,
        "description": description,
        **({"schema": schema} if schema else {}),
    }
    _ARTIFACT_DEFAULT_PATHS[name] = path


def list_artifact_types() -> Dict[str, Dict[str, Any]]:
    """Return all registered artifact types."""
    return dict(_ARTIFACT_TYPE_REGISTRY)


@dataclass
class ArtifactSpec:
    """A named, typed data product declared at a hierarchy level.

    Artifacts can be declared in short form (``name: type``) or long form:

    .. code-block:: yaml

        artifacts:
          kg: knowledge_graph              # short
          trajectory:                      # long
            type: plot
            path: "{run_dir}/trajectory.html"
            validate: true

    Built-in artifacts ``trace`` and ``run_info`` are auto-created by the
    execution engine at run level.
    """

    name: str
    """Artifact name (unique within the level)."""

    type: str
    """Type key from the artifact library (e.g. ``knowledge_graph``, ``plot``)."""

    path: Optional[str] = None
    """Path template.  If None, uses the default for the type."""

    validate: bool = False
    """Whether to validate the artifact schema after creation."""

    @property
    def effective_path(self) -> str:
        """Return the path template, falling back to the type default."""
        return self.path or _ARTIFACT_DEFAULT_PATHS.get(self.type, "{level_dir}/{name}")

    @property
    def format(self) -> str:
        """Return the file format for this artifact type."""
        info = _ARTIFACT_TYPE_REGISTRY.get(self.type, {})
        return info.get("format", "")

    @property
    def description(self) -> str:
        """Return the description for this artifact type."""
        info = _ARTIFACT_TYPE_REGISTRY.get(self.type, {})
        return info.get("description", "")

    @classmethod
    def from_entry(cls, name: str, value: Any) -> "ArtifactSpec":
        """Parse a single artifact entry from the YAML artifacts map.

        *value* is either a string (short form) or a dict (long form).
        """
        if isinstance(value, str):
            return cls(name=name, type=value)
        if isinstance(value, dict):
            return cls(
                name=name,
                type=value["type"],
                path=value.get("path"),
                validate=value.get("validate", False),
            )
        raise ValueError(f"Invalid artifact spec for '{name}': expected str or dict, got {type(value)}")


# ---------------------------------------------------------------------------
# LevelSpec — artifacts + pipeline at a hierarchy level
# ---------------------------------------------------------------------------

@dataclass
class LevelSpec:
    """Artifacts and pre/post pipeline hooks at one level of the experiment hierarchy.

    Levels (innermost → outermost):
        ``run`` → ``test`` → ``scenario`` → ``experiment`` / ``application``

    Each level can declare:
    * ``pre: [pipeline_phase, ...]``  — list of pipelines executed *before* the level
    * ``post: [pipeline_phase, ...]`` — list of pipelines executed *after* the level
    * ``pipeline: [step, ...]``       — DEPRECATED: single implicit post pipeline

    A ``pipeline_phase`` is one of:
    * inline shorthand: a list of step dicts
    * ``{steps: [...]}`` — long form inline
    * ``{ref: "path"}``  — external file reference (resolved at execution time)
    * ``{id: "name"}``   — library pipeline ID (resolved at execution time)
    * string             — file path shorthand

    Variables available at each level:

    ============  ============================================================
    Level         Variables
    ============  ============================================================
    run           {run_dir} {run_idx} {events_jsonl} {item_id} {scenario_id}
    test          {test_dir} {item_id} {scenario_id}
    scenario      {scenario_dir} {scenario_id}
    experiment    {output_dir} {experiment_name}
    application   {output_dir} {experiment_name}
    ============  ============================================================
    """

    level: str
    """Level name: ``run``, ``test``, ``scenario``, ``experiment``, or ``application``."""

    artifacts: List[ArtifactSpec] = field(default_factory=list)
    """Artifacts declared at this level."""

    pipeline: List[PipelineStepSpec] = field(default_factory=list)
    """DEPRECATED. Flat list of steps as a single implicit post pipeline.

    Use ``post`` instead: ``post: [{steps: [...]}]``.
    Kept for backward compatibility with v1/v2 experiment YAML files.
    """

    pre: List[PipelineStepSpec] = field(default_factory=list)
    """Steps from all ``pre:`` pipeline phases (phase attribute set to ``"pre"``)."""

    post: List[PipelineStepSpec] = field(default_factory=list)
    """Steps from all ``post:`` pipeline phases (phase attribute set to ``"post"``)."""

    @staticmethod
    def _parse_pipeline_list(
        phases: List[Any],
        level: str,
        phase: str,
    ) -> List["PipelineStepSpec"]:
        """Expand a list of pipeline phases into a flat list of PipelineStepSpec.

        Each phase can be an inline steps list, a ``{steps: [...]}`` dict,
        a ``{ref: ...}`` / ``{id: ...}`` reference (not yet resolved), or a
        string file path (not yet resolved).  Unresolvable phases emit a
        warning and are skipped.
        """
        import warnings
        steps: List[PipelineStepSpec] = []
        for pp in phases:
            if isinstance(pp, list):
                # Inline shorthand — the phase IS the list of step dicts
                for step_dict in pp:
                    if isinstance(step_dict, dict) and "type" in step_dict:
                        steps.append(
                            PipelineStepSpec.from_dict({**step_dict, "scope": level, "phase": phase})
                        )
            elif isinstance(pp, dict):
                if "steps" in pp:
                    for step_dict in pp["steps"]:
                        if isinstance(step_dict, dict) and "type" in step_dict:
                            steps.append(
                                PipelineStepSpec.from_dict({**step_dict, "scope": level, "phase": phase})
                            )
                elif "ref" in pp or "id" in pp:
                    warnings.warn(
                        f"Pipeline {phase!r}: ref/id reference {pp!r} at level {level!r} "
                        "is not resolved at parse time — resolved at execution time.",
                        UserWarning,
                        stacklevel=4,
                    )
                else:
                    warnings.warn(
                        f"Pipeline {phase!r}: unrecognised pipeline phase format {pp!r} at level {level!r}.",
                        UserWarning,
                        stacklevel=4,
                    )
            elif isinstance(pp, str):
                warnings.warn(
                    f"Pipeline {phase!r}: file reference {pp!r} at level {level!r} "
                    "is not resolved at parse time — resolved at execution time.",
                    UserWarning,
                    stacklevel=4,
                )
        return steps

    @classmethod
    def from_dict(cls, level: str, data: Dict[str, Any]) -> "LevelSpec":
        artifacts = [
            ArtifactSpec.from_entry(name, value)
            for name, value in data.get("artifacts", {}).items()
        ]
        # Deprecated: pipeline: — flat list of steps as one implicit post pipeline
        pipeline = [
            PipelineStepSpec.from_dict({**step, "scope": level, "phase": "post"})
            for step in data.get("pipeline", [])
        ]
        # New: pre/post as lists of pipeline phases
        pre = cls._parse_pipeline_list(data.get("pre", []), level=level, phase="pre")
        post = cls._parse_pipeline_list(data.get("post", []), level=level, phase="post")
        return cls(level=level, artifacts=artifacts, pipeline=pipeline, pre=pre, post=post)


# ---------------------------------------------------------------------------
# Lab context discovery
# ---------------------------------------------------------------------------

def _discover_lab_name(yaml_path: Path) -> Optional[str]:
    """Infer the lab name for an experiment YAML from its surrounding context.

    Resolution order (first match wins):

    1. ``lab.yaml`` in the same directory as *yaml_path* — reads
       ``lab.name`` (or bare ``name:`` key at root level).
    2. Parent directory whose name ends with ``.lab`` — strips the suffix,
       e.g. ``ioc-challenges.lab/`` → ``ioc-challenges``.
    3. Returns ``None`` — no lab context, output falls back to
       ``benchmark_root() / experiment_name``.

    The ``lab.yaml`` file is the preferred mechanism because it can carry
    additional metadata (description, owner, tags) beyond just a name.
    """
    lab_yaml = yaml_path.parent / "lab.yaml"
    if lab_yaml.exists():
        try:
            import yaml as _yaml
            _data = _yaml.safe_load(lab_yaml.read_text(encoding="utf-8"))
            # Accept both `lab: {name: foo}` and bare `name: foo` at root
            _lab_section = _data.get("lab", _data) if isinstance(_data, dict) else {}
            _name = _lab_section.get("name")
            if _name:
                return str(_name)
        except Exception:
            pass  # fall through to directory convention

    # Fallback: parent dir ends with ".lab"
    parent = yaml_path.parent
    if parent.name.endswith(".lab"):
        return parent.name[:-4]  # strip ".lab" suffix

    return None


# ---------------------------------------------------------------------------
# MASRunBase — shared base for LabConfig and MASExperimentConfig
# ---------------------------------------------------------------------------

@dataclass
class MASRunBase:
    """Shared base for all MAS run configs (lab and experiment).

    Relationship to single-agent ExperimentConfig
    ---------------------------------------------
    * ``scenarios``  ↔  variants (named execution contexts)
    * ``dataset``    ↔  dataset path (same JSON format)
    * ``evaluation`` ↔  EvaluationSpec (shared class, zero duplication)
    * ``output_dir`` ↔  output_dir (aligned with BenchmarkRunManager)
    * ``mas``        — replaces ``agent`` (multi-agent pointer instead of single manifest)
    """

    name: str
    description: str = ""

    lab_name: Optional[str] = None
    """Lab this experiment belongs to.

    Auto-discovered from a sibling ``lab.yaml`` file (``lab.name`` field)
    or from the ``.lab`` directory naming convention.  When set, the
    output-directory hierarchy becomes::

        <labs_root>/<lab_name>/<experiment_name>/

    instead of the flat ``benchmark_root()/<experiment_name>`` path.
    """

    mas: Optional[MASSpec] = None
    """MAS configuration pointer (required for any run)."""

    scenarios: List[MASScenarioSpec] = field(default_factory=list)
    """Ordered list of scenario specs.

    If empty, scenarios are auto-discovered from ``mas.configs_dir/*.json``.
    """

    dataset: Optional[Path] = None
    """Optional path to a prompts dataset JSON (same format as ExperimentConfig)."""

    dataset_filter: Dict[str, Any] = field(default_factory=dict)
    """Metadata filters applied after loading the dataset (e.g. ``group: single_agent``)."""

    dataset_limit: Optional[int] = None
    """Maximum number of dataset items to use (applied after filtering)."""

    evaluation: Optional[EvaluationSpec] = None
    """Evaluation spec — reused verbatim from ExperimentConfig conventions."""

    output_dir: Path = field(default_factory=lambda: Path("./output"))
    """Where per-run outputs are written (JSONL feeds, artefacts, metrics)."""

    trace_cache_dir: Optional[Path] = None
    """Override the global trace-cache directory for this experiment.

    Priority chain (highest first):
    1. CLI ``--trace-cache`` flag
    2. This YAML field (``trace_cache_dir:``)
    3. Env var ``MAS_TRACE_CACHE``
    4. Default ``~/.mas-lab/trace-cache``
    """

    pipeline: List["PipelineStepSpec"] = field(default_factory=list)
    """Inline pipeline executed after the benchmark run completes.

    In **v1 format**, steps use ``per_scenario: true`` for scope control.
    In **v2 format**, this is the experiment-level pipeline.  Level-specific
    pipelines are in ``levels["run"]``, ``levels["scenario"]``, etc.
    """

    levels: Dict[str, "LevelSpec"] = field(default_factory=dict)
    """(v2) Level sections: ``run``, ``test``, ``scenario``.

    Each level declares its own artifacts and pipeline.  The experiment-level
    pipeline and artifacts live directly in ``pipeline`` / ``artifacts`` fields
    on the parent config (not in a separate level).
    """

    artifacts: List["ArtifactSpec"] = field(default_factory=list)
    """(v2) Experiment-level artifact declarations.

    Short form: ``kg: knowledge_graph``.
    Long form: ``trajectory: {type: plot, path: "..."}``.
    """

    pipeline_resources: List[Dict[str, Any]] = field(default_factory=list)
    """Scoped resource declarations for the pipeline.

    Resources are instantiated at their declared scope and shared with steps
    that reference them via ``@resource:<name>`` in their config.

    Example::

        pipeline_resources:
          - name: shared-kg
            type: kg
            scope: test      # persists across runs within a test
    """

    # Keep a reference to the source file for relative-path resolution.
    _path: Optional[Path] = field(default=None, repr=False, compare=False)

    # ------------------------------------------------------------------
    # Shared accessors
    # ------------------------------------------------------------------

    @property
    def is_v2(self) -> bool:
        """Detect v2 level-based format (any of run:/test:/scenario:/experiment: present)."""
        return bool(self.levels)

    def all_artifacts(self) -> Dict[str, "ArtifactSpec"]:
        """Return all artifacts across all levels + experiment, keyed by name."""
        result: Dict[str, ArtifactSpec] = {}
        for level_spec in self.levels.values():
            for art in level_spec.artifacts:
                result[art.name] = art
        for art in self.artifacts:
            result[art.name] = art
        return result

    def all_pipeline_steps(self) -> List["PipelineStepSpec"]:
        """Return all pipeline steps from all levels + experiment.

        Steps are returned in order: pre-phase steps (innermost level first),
        then post-phase steps (innermost level first).  Each step has its
        ``scope`` and ``phase`` attributes set.

        Supported level sections (innermost → outermost):
        ``run``, ``test``, ``scenario``, ``experiment``, ``application``.

        Within each level, the order is:
        1. ``pre:`` steps (phase="pre")
        2. deprecated ``pipeline:`` steps (phase="post")
        3. ``post:`` steps (phase="post")

        The legacy flat ``pipeline: [...]`` at the top level is appended last
        for backward compatibility.
        """
        steps: List[PipelineStepSpec] = []
        for level_name in ("run", "test", "scenario", "experiment", "application"):
            if level_name in self.levels:
                lv = self.levels[level_name]
                steps.extend(lv.pre)       # pre-phase steps
                steps.extend(lv.pipeline)  # deprecated: single implicit post pipeline
                steps.extend(lv.post)      # post-phase steps
        # Backward-compat: flat top-level pipeline: [] (v1 / pre-v2)
        steps.extend(self.pipeline)
        return steps

    def scenario_ids(self) -> List[str]:
        """Return the ordered list of scenario IDs.

        Uses the declared ``scenarios`` list when present (preserves order and
        allows custom descriptions).  Falls back to alphabetical discovery
        from ``mas.effective_configs_dir`` when the list is empty.
        """
        if self.scenarios:
            return [s.id for s in self.scenarios]
        if self.mas:
            cd = self.mas.effective_configs_dir
            if cd and cd.exists():
                return discover_scenario_stems(cd)
        return []

    def get_scenario(self, scenario_id: str) -> Optional[MASScenarioSpec]:
        """Look up a declared scenario by ID (returns None if not found)."""
        for s in self.scenarios:
            if s.id == scenario_id:
                return s
        return None

    def configs_dir(self) -> Optional[Path]:
        """Return the MAS configs directory (convenience accessor)."""
        return self.mas.effective_configs_dir if self.mas else None

    # ------------------------------------------------------------------
    # Internal YAML loader helper
    # ------------------------------------------------------------------

    @classmethod
    def _load_base_fields(
        cls,
        data: Dict[str, Any],
        base_dir: Path,
        yaml_path: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """Parse the shared fields from a raw YAML dict.

        *yaml_path* is the source file path — used for lab-context discovery
        (``lab.yaml`` neighbour or ``.lab`` parent-directory convention).
        Pass it whenever the path is known.

        Returns a kwargs dict that subclass ``from_yaml`` methods can spread
        into their constructors.
        """
        from mas.lab import paths as _paths

        mas: Optional[MASSpec] = None
        if "mas" in data:
            mas = MASSpec.from_dict(data["mas"], base_dir)
        elif "applications" in data:
            # applications: [{app: trip-planner}]  →  mas: {app: trip-planner}
            apps_list = data["applications"]
            if isinstance(apps_list, list) and apps_list:
                mas = MASSpec.from_dict(apps_list[0], base_dir)

        scenarios = [
            MASScenarioSpec.from_dict(s, base_dir)
            for s in data.get("scenarios", [])
        ]

        dataset: Optional[Path] = None
        dataset_filter: Dict[str, Any] = {}
        dataset_limit: Optional[int] = None
        if "dataset" in data:
            ds = data["dataset"]
            if "app" in ds:
                # app: trip-planner  →  apps/trip-planner/datasets/<name>.yaml
                from mas.apps import get_app
                _dataset_name = ds.get("name", "benchmark")
                dataset = (get_app(ds["app"]) / "datasets" / f"{_dataset_name}.yaml").resolve()
            elif "name" in ds:
                # name: foo  →  <experiment_dir>/datasets/foo.yaml
                # Fallback: search libraries declared in lab.yaml
                _ds_rel = f"datasets/{ds['name']}.yaml"
                _candidate = resolve_path_ref(_ds_rel, base_dir)
                if not _candidate.exists() and yaml_path is not None:
                    _lab_yaml = yaml_path.parent / "lab.yaml"
                    if _lab_yaml.exists():
                        try:
                            import yaml as _yaml_mod
                            _lab_data = _yaml_mod.safe_load(_lab_yaml.read_text(encoding="utf-8"))
                            _lab_section = _lab_data.get("lab", _lab_data) if isinstance(_lab_data, dict) else {}
                            for _lib in _lab_section.get("libraries", []):
                                _lib_root = (yaml_path.parent / _lib).resolve()
                                _lib_candidate = _lib_root / "datasets" / f"{ds['name']}.yaml"
                                if _lib_candidate.exists():
                                    _candidate = _lib_candidate
                                    break
                        except Exception:
                            pass
                dataset = _candidate
            else:
                dataset = resolve_path_ref(ds["path"], base_dir)
            # Filtering: group shorthand or explicit filter dict
            if "group" in ds:
                dataset_filter["group"] = ds["group"]
            if "filter" in ds:
                dataset_filter.update(ds["filter"])
            if "limit" in ds:
                dataset_limit = int(ds["limit"])

        evaluation: Optional[EvaluationSpec] = None
        if "evaluation" in data:
            evaluation = EvaluationSpec.from_dict(data["evaluation"])

        # ------------------------------------------------------------------
        # Output directory resolution (priority: explicit > lab-aware auto)
        # ------------------------------------------------------------------
        exp_name = data.get("name", "unnamed")
        lab_name: Optional[str] = None

        if "output_dir" in data:
            import warnings
            warnings.warn(
                f"output_dir in experiment YAML '{exp_name}' is deprecated. "
                "Remove it — output is now auto-derived as "
                "<labs_root>/<lab>/<experiment> or <benchmark_root>/<experiment>.",
                DeprecationWarning,
                stacklevel=3,
            )
            _raw_out = data["output_dir"]
            _out_path = Path(_raw_out).expanduser()
            if not _out_path.is_absolute():
                output_dir = (base_dir / _out_path).resolve()
            else:
                output_dir = _out_path.resolve()
        else:
            # Auto-derive — discover lab context from yaml_path.
            if yaml_path is not None:
                lab_name = _discover_lab_name(yaml_path)
            if lab_name:
                output_dir = _paths.labs_root() / lab_name / exp_name
            else:
                output_dir = _paths.benchmark_root() / exp_name

        trace_cache_dir: Optional[Path] = None
        if "trace_cache_dir" in data:
            trace_cache_dir = (base_dir / data["trace_cache_dir"]).resolve()

        pipeline: List["PipelineStepSpec"] = []
        raw_pipeline = data.get("pipeline", [])
        if isinstance(raw_pipeline, dict) and "app" in raw_pipeline:
            # pipeline: {app: trip-planner}  →  load from app's pipeline.yaml
            from mas.apps import get_app
            import yaml as _yaml
            _pipe_name = raw_pipeline.get("name", "pipeline")
            _pipe_path = get_app(raw_pipeline["app"]) / f"{_pipe_name}.yaml"
            with open(_pipe_path) as _pf:
                _pipe_data = _yaml.safe_load(_pf)
            _steps_raw = _pipe_data.get("pipeline", {}).get("steps", [])
            pipeline = [PipelineStepSpec.from_dict(step) for step in _steps_raw]
        elif isinstance(raw_pipeline, list):
            pipeline = [
                PipelineStepSpec.from_dict(step)
                for step in raw_pipeline
            ]

        pipeline_resources: List[Dict[str, Any]] = data.get("pipeline_resources", [])

        # v2 level sections (run, test, scenario, experiment, application)
        # 'experiment' and 'application' are symmetric counterparts to run/test/scenario —
        # they replace the legacy flat 'pipeline:' key at the top level.
        levels: Dict[str, LevelSpec] = {}
        for level_name in ("run", "test", "scenario", "experiment", "application"):
            if level_name in data:
                levels[level_name] = LevelSpec.from_dict(level_name, data[level_name])

        # Backward-compat: pipelines-pre: / pipelines: at experiment top level
        # map to application.pre / application.post respectively.
        _app_pre = data.get("pipelines-pre", [])
        _app_post = data.get("pipelines", [])
        if _app_pre or _app_post:
            if "application" not in levels:
                _app_data: Dict[str, Any] = {}
                if _app_pre:
                    _app_data["pre"] = _app_pre
                if _app_post:
                    _app_data["post"] = _app_post
                levels["application"] = LevelSpec.from_dict("application", _app_data)
            else:
                # Merge into existing application level
                _existing = levels["application"]
                if _app_pre:
                    _existing.pre.extend(LevelSpec._parse_pipeline_list(_app_pre, "application", "pre"))
                if _app_post:
                    _existing.post.extend(LevelSpec._parse_pipeline_list(_app_post, "application", "post"))

        # v2 experiment-level artifacts
        artifacts: List[ArtifactSpec] = [
            ArtifactSpec.from_entry(name, value)
            for name, value in data.get("artifacts", {}).items()
        ]

        # If levels are present (v2), stamp the experiment-level pipeline
        # steps with scope="experiment" when they don't have one.
        if levels:
            for step in pipeline:
                if not step.scope:
                    step.scope = "experiment"

        return dict(
            name=exp_name,
            description=data.get("description", ""),
            lab_name=lab_name,
            mas=mas,
            scenarios=scenarios,
            dataset=dataset,
            dataset_filter=dataset_filter,
            dataset_limit=dataset_limit,
            evaluation=evaluation,
            output_dir=output_dir,
            trace_cache_dir=trace_cache_dir,
            pipeline=pipeline,
            pipeline_resources=pipeline_resources,
            levels=levels,
            artifacts=artifacts,
        )


# ---------------------------------------------------------------------------
# LabConfig — interactive MAS demo
# ---------------------------------------------------------------------------

@dataclass
class LabConfig(MASRunBase):
    """Lab configuration — interactive execution of a MAS across named scenarios.

    Loaded from a ``lab-config.yaml`` file.  Adds ``ui: UISpec`` on top of the shared
    ``MASRunBase`` fields (port, layout, node positions for the topology view).

    What LabConfig does NOT have (vs MASExperimentConfig):
    * ``flavours``  — demo always runs in "local" mode
    * ``execution`` — one run at a time, driven by the UI
    * ``plots``     — replaced by the live UI visualisation
    """

    ui: UISpec = field(default_factory=UISpec)
    """Demo-specific UI hints: port, mode, layout, per-agent node positions."""

    default_flavour: Optional[str] = None
    """Optional runtime flavour name for interactive demo execution."""

    @classmethod
    def from_yaml(cls, path: Path) -> "LabConfig":
        """Load a LabConfig from a ``lab-config.yaml`` file.

        Supports both ``lab:`` as the top-level key and a bare dict (no prefix).
        Backward-compatible: also accepts the legacy ``lab.yaml`` file name.
        """
        data, _manifest_version = load_experiment_data(path)

        lab_data = data.get("lab", data)
        base_dir = path.parent

        base = cls._load_base_fields(lab_data, base_dir, yaml_path=path)
        ui = UISpec.from_dict(lab_data.get("ui", {}))

        config = cls(**base, ui=ui, default_flavour=lab_data.get("default_flavour"))
        config._path = path
        return config


# ---------------------------------------------------------------------------
# MASExperimentConfig — batch MAS benchmarking
# ---------------------------------------------------------------------------

@dataclass
class MASExperimentConfig(MASRunBase):
    """Batch experiment configuration for running a MAS across scenarios × flavours.

    Loaded from a ``mas-experiment.yaml`` file (top-level key ``experiment:``).
    Mirrors the structure of single-agent ``ExperimentConfig`` but uses
    ``MASRunBase`` (multi-agent pointer + MASScenarioSpec list) instead of
    ``AgentSpec``.

    What MASExperimentConfig adds over LabConfig:
    * ``execution`` — n_runs, parallelism, timeout
    * ``flavours``  — runtime flavours (local, distributed, …)
    * ``plots``     — post-run plot specifications
    """

    execution: MASExecutionSpec = field(default_factory=MASExecutionSpec)
    """Batch execution parameters."""

    flavours: Dict[str, FlavourSpec] = field(default_factory=dict)
    """Runtime flavours to benchmark (keyed by flavour name)."""

    default_flavour: Optional[str] = None
    """Default flavour name used when --flavour is not passed on the CLI."""

    default_infra: Optional[str] = None
    """Default infra bundle name used when --infra is not passed on the CLI.

    An infra bundle is a ``services.yaml``-format YAML file in the
    ``infra/`` directory (e.g. ``infra/local-test.yaml``).  It declares
    the services that ``service_start`` / ``service_stop`` pipeline steps
    can provision.  The bundle is selected by its filename stem:

    .. code-block:: yaml

        # experiment.yaml
        experiment:
          default_infra: local-test   # → infra/local-test.yaml
    """

    plots: List[PlotSpec] = field(default_factory=list)
    """Post-run plot specifications."""

    @classmethod
    def from_yaml(cls, path: Path) -> "MASExperimentConfig":
        """Load a MASExperimentConfig from a ``mas-experiment.yaml`` file.

        Supports both ``experiment:`` as the top-level key and a bare dict.
        Raises ``ValueError`` if the YAML does not contain an ``experiment.mas``
        key — use ``ExperimentConfig.from_yaml`` for single-agent experiments.
        """
        data, _manifest_version = load_experiment_data(path)

        exp_data = data.get("experiment", data)
        base_dir = path.parent

        if "mas" not in exp_data and "applications" not in exp_data:
            raise ValueError(
                f"{path}: not a MAS experiment (missing 'experiment.mas' or "
                "'experiment.applications' key). "
                "Use ExperimentConfig for single-agent experiments."
            )

        base = cls._load_base_fields(exp_data, base_dir, yaml_path=path)

        execution = MASExecutionSpec.from_dict(exp_data.get("execution", {}))

        flavours: Dict[str, FlavourSpec] = {
            name: FlavourSpec.from_dict(name, cfg)
            for name, cfg in exp_data.get("flavours", {}).items()
        }

        plots: List[PlotSpec] = [
            PlotSpec.from_dict(name, cfg)
            for name, cfg in exp_data.get("plots", {}).items()
        ]

        default_flavour = exp_data.get("default_flavour") or (next(iter(flavours), None))
        default_infra = exp_data.get("default_infra") or None

        config = cls(**base, execution=execution, flavours=flavours, plots=plots, default_flavour=default_flavour, default_infra=default_infra)
        config._path = path
        return config
