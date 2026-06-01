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

import yaml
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
        mas_yaml = _mas_yaml  # rebind for rest of function
        # validate=False: allow single-agent Workflow manifests (which carry
        # inline model: fields) to be loaded in lab / overlay contexts.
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
        # skills_include: global skills to ADD to every agent (array-append convention
        # that RFC 7396 cannot express natively).
        if "skills_include" in overlay_spec:
            config["skills_include"] = overlay_spec["skills_include"]

        # Per-agent overrides: spec.patch.agents.<id> — apply merge_agent_overlay
        # for each agent present in the base MAS.  Supported per-agent fields:
        # design_pattern, llm, tools, tools_remove, skills, skills_include,
        # skills_exclude, plugins, context, memory, execution.
        agent_overrides: dict = overlay_spec.get("agents", {}) or {}
        if agent_overrides and isinstance(agent_overrides, dict) and config.get("agents"):
            from mas.runtime.manifest.composition import merge_agent_overlay
            for _agent_cfg in config["agents"]:
                aid = _agent_cfg.get("id") or _agent_cfg.get("ref", "")
                if aid in agent_overrides:
                    _per_agent_patch = agent_overrides[aid]
                    if isinstance(_per_agent_patch, dict):
                        # Wrap in spec envelope expected by merge_agent_overlay
                        _merged = merge_agent_overlay(
                            {"spec": _agent_cfg}, {"spec": _per_agent_patch}
                        )
                        _agent_cfg.update(_merged["spec"])

        # agents_remove: remove agents by ID before adding new ones so that
        # agents_add can re-introduce a differently-configured variant.
        agents_remove: list = overlay_spec.get("agents_remove", []) or []
        if agents_remove and config.get("agents"):
            _remove_set = set(agents_remove)
            config["agents"] = [
                a for a in config["agents"] if a.get("id") not in _remove_set
            ]

        # agents_add: append new agent entries to the MAS.  Idempotent — entries
        # whose id already exists in the (post-remove) agent list are skipped.
        # Entries with a ``ref`` are loaded via YAMLMASLoader so the runtime
        # receives a fully-expanded dict (role_instructions, llm_model, etc.).
        agents_add: list = overlay_spec.get("agents_add", []) or []
        if agents_add:
            from mas.runtime.manifest.loaders import YAMLMASLoader as _YAMLMASLoader
            _loader = _YAMLMASLoader()
            _mas_base = mas_yaml.parent  # type: ignore[union-attr]
            _existing_ids = {a.get("id") for a in config.get("agents", [])}
            for _new_agent in agents_add:
                _aid = _new_agent.get("id")
                if _aid in _existing_ids:
                    continue
                _ref = _new_agent.get("ref")
                if _ref:
                    _ref_path = (_mas_base / _ref).resolve()
                    try:
                        _, _expanded = _loader._load_agent_ref(_ref_path)
                        _expanded["id"] = _aid
                        config.setdefault("agents", []).append(_expanded)
                    except Exception as _e:
                        logger.warning("[overlay] agents_add '%s': ref load failed: %s", _aid, _e)
                        config.setdefault("agents", []).append(_new_agent)
                else:
                    config.setdefault("agents", []).append(_new_agent)
                _existing_ids.add(_aid)

        # Design pattern override: set pattern_framework (and pattern_params)
        # on all agents. Supports spec.patch.design_pattern: {type, config}.
        # Ignores spec.target (applies to all agents in the MAS).
        dp_spec = overlay_spec.get("design_pattern")
        if dp_spec and config.get("agents"):
            dp_type = dp_spec.get("type", "react")
            dp_params = dp_spec.get("config") or dp_spec.get("params") or {}
            for _agent_cfg in config["agents"]:
                _agent_cfg["pattern_framework"] = dp_type
                if dp_params:
                    _agent_cfg.setdefault("pattern_params", {}).update(dp_params)

        # Workflow topology override: set config["workflow"] from
        # spec.patch.workflow so topology overlays can change the MAS topology.
        if "workflow" in overlay_spec:
            config["workflow"] = overlay_spec["workflow"]
            # Sync mas.entry_agent: DynamicWorkflow reads config["mas"]["entry_agent"]
            # (set by yaml_mas.py from workflow.entry at load time) — keep in sync.
            _new_entry = overlay_spec["workflow"].get("entry")
            if _new_entry:
                config.setdefault("mas", {})["entry_agent"] = _new_entry

        # Governance policies: spec.governance.policies → inject
        # GovernancePolicyEngine plugin into all agents.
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

        # Embed raw overlay for content-addressed cache key coverage.
        # _compute_run_hash serializes the full materialized config; storing
        # the overlay here ensures any unhandled overlay field still invalidates
        # the cache correctly without requiring extra plumbing.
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

        _applied_overlays.append(overlay)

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
    revised (e.g.  after a new suppression technique is found):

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
    """Optional default prompt injected when the UI auto-runs this scenario.

    When the operator opens the demo and selects this scenario the topbar
    prompt input is pre-filled with this text so the user can immediately
    click *Send* without typing.  Leave empty to keep the input blank.
    """

    pipeline_resources: List[Dict[str, Any]] = field(default_factory=list)
    """Scoped resource declarations local to this scenario.

    Resources declared here are visible only to pipeline steps executing
    within this scenario (or narrower scopes).  They are merged with
    experiment-level ``pipeline_resources`` at execution time; a
    scenario-level resource with the same name overrides the
    experiment-level one.

    Example::

        scenarios:
          - id: baseline
            pipeline_resources:
              - name: scenario-kg
                type: kg
                scope: scenario   # shared across items & runs in this scenario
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

    strategy: str = "coverage"
    """Execution ordering strategy.

    ``coverage`` (default): breadth-first — complete one round across **all**
    (scenario × item) pairs before starting the next round.  A benchmark
    interrupted after *k* rounds still has at least one reading per condition,
    which is usually more valuable than having ``n_runs`` readings for only a
    subset of conditions.

    ``depth``: depth-first — finish all ``n_runs`` for a single
    (scenario × item) pair before moving to the next.  Useful when
    within-condition variance matters more than cross-condition coverage.
    """

    replay: Optional["ReplaySpec"] = None
    """Multi-turn replay configuration.  When set, dataset items with a
    ``turns`` list are executed as multi-turn conversations."""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MASExecutionSpec":
        replay_data = data.get("replay")
        return cls(
            n_runs=data.get("n_runs", 3),
            parallel_scenarios=data.get("parallel_scenarios", 4),
            timeout=data.get("timeout", 300),
            pause_between_runs=data.get("pause_between_runs", 1.0),
            strategy=data.get("strategy", "coverage"),
            replay=ReplaySpec.from_dict(replay_data) if replay_data else None,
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

    Example experiment YAML::

        execution:
          n_runs: 5
          replay:
            mode: scripted          # scripted | cache-and-diverge
            hitl_source: dataset    # dataset | recording

    Modes
    -----
    ``scripted``  (default)
        Every turn in ``item.turns`` is replayed exactly as written.
        HITL responses (``role: hitl``) are injected from the dataset.
        LLM calls are live (not mocked).

    ``cache-and-diverge``
        Uses the trace-cache from a previous run.  Replays from cache until
        data diverges from what was observed, then continues live.  This is
        useful when you change an overlay or skill and want to skip
        unchanged early turns.

    HITL source
    -----------
    ``dataset``
        HITL responses are read from the ``turns`` list in each dataset item.

    ``recording``
        HITL responses are loaded from a recording file (produced by
        ``agent-runtime --record``).  The ``recording_path`` field in the
        dataset item or execution config points to the file.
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

    Steps that set ``per_scenario: true`` are expanded into one concrete
    step per scenario, with ``{scenario_id}``, ``{run_dir}`` and
    ``{events_jsonl}`` template variables injected into their ``config``.
    """

    type: str
    """Step type key (e.g. ``eval_ioc``, ``processor``, ``normalize_events``)."""

    name: Optional[str] = None
    """Optional explicit step name.  Auto-generated when absent."""

    per_scenario: bool = False
    """When True, expand this step once for each scenario in the experiment."""

    scope: str = ""
    """Execution scope: ``run``, ``test``, ``scenario``, or ``experiment``.

    When set, this step runs at the declared scope level.  Replaces the
    boolean ``per_scenario`` for finer-grained control.  When empty,
    ``per_scenario`` is used for backward compatibility."""

    config: Dict[str, Any] = field(default_factory=dict)
    """Step-type-specific configuration (merged with injected template vars)."""

    depends_on: List[str] = field(default_factory=list)
    """Names of steps that must complete before this step runs."""

    phase: str = "post"
    """Execution phase: ``pre`` (before benchmark loop) or ``post`` (after)."""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PipelineStepSpec":
        return cls(
            type=data["type"],
            name=data.get("name"),
            per_scenario=data.get("per_scenario", False),
            scope=data.get("scope", ""),
            config=data.get("config", {}),
            depends_on=data.get("depends_on", []),
            phase=data.get("phase", "post"),
        )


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

    Setting this explicitly in a YAML is rarely needed; prefer the
    ``lab.yaml`` convention.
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
    4. Default ``~/.mas-lab/data/trace-cache``
    """

    pipeline: List["PipelineStepSpec"] = field(default_factory=list)
    """Inline pipeline executed after the benchmark run completes.

    Steps with ``per_scenario: true`` are expanded once per scenario, with
    template variables ``{scenario_id}``, ``{run_dir}`` and ``{events_jsonl}``
    injected into their config before execution.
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
            elif "path" in ds:
                dataset = (base_dir / ds["path"]).resolve()
            else:
                # name-only shorthand: ./datasets/<name>.yaml relative to experiment dir
                _dataset_name = ds.get("name", "benchmark")
                dataset = (base_dir / "datasets" / f"{_dataset_name}.yaml").resolve()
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
        # Preferred: omit output_dir entirely — auto-derived as:
        #   <labs_root>/<lab_name>/<experiment_name>/   (when inside a .lab)
        #   <benchmark_root>/<experiment_name>/          (standalone experiment)
        #
        # Explicit output_dir (absolute or relative) is still accepted for
        # backward compatibility but emits a deprecation warning.
        # ------------------------------------------------------------------
        exp_name = data.get("name", "unnamed")
        lab_name: Optional[str] = None

        if "output_dir" in data:
            import warnings
            warnings.warn(
                f"output_dir in experiment YAML '{exp_name}' is deprecated. "
                "Remove it — output is now auto-derived as "
                "<labs_root>/<lab>/<experiment> or <benchmark_root>/<experiment>. "
                "See mas-lab/docs/lab-hierarchy.md for the new layout.",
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

        if "mas" not in exp_data:
            raise ValueError(
                f"{path}: not a MAS experiment (missing 'experiment.mas' key). "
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

        config = cls(**base, execution=execution, flavours=flavours, plots=plots, default_flavour=default_flavour)
        config._path = path
        return config
