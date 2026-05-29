"""
Experiment configuration for agent evaluations.

An experiment defines:
- Dataset to evaluate on
- Agent specification (with scenarios/patterns)
- Execution flavours (local, distributed, etc.)
- Evaluation method (user emulation, metrics)
- Plots to generate
"""

from __future__ import annotations

import os
import yaml
from pathlib import Path
from typing import Any, Dict, List, Optional
from dataclasses import dataclass, field


@dataclass
class AgentSpec:
    """Agent specification with scenarios."""
    
    base_manifest: Path
    """Base agent manifest (YAML)."""
    
    scenarios: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    """Scenarios to apply (e.g., design patterns). Each scenario is a named
    configuration that may involve one or more overlays.
    
    Example:
        {
            "cot": {"pattern": "chain_of_thought"},
            "react": {"pattern": "react"},
        }
    """
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any], base_dir: Path) -> AgentSpec:
        manifest = base_dir / data["manifest"]
        scenarios = data.get("scenarios", {})
        
        # Resolve scenario manifest paths relative to base_dir
        resolved_scenarios = {}
        for scen_name, scen_config in scenarios.items():
            resolved_config = scen_config.copy()
            if "manifest" in resolved_config:
                # Resolve relative to base_dir (experiment dir)
                resolved_config["manifest_path"] = str(base_dir / resolved_config["manifest"])
            resolved_scenarios[scen_name] = resolved_config
        
        return cls(base_manifest=manifest, scenarios=resolved_scenarios)


@dataclass
class FlavourSpec:
    """Execution flavour (runtime configuration)."""
    
    name: str
    """Flavour name (e.g., "local", "distributed")."""
    
    config: Dict[str, Any] = field(default_factory=dict)
    """Flavour-specific configuration.
    
    Example:
        {
            "mode": "single_process",
            "instrumentation": "otel",
            "timeout": 60
        }
    """
    
    @classmethod
    def from_dict(cls, name: str, data: Dict[str, Any]) -> FlavourSpec:
        return cls(name=name, config=data)


@dataclass
class EvaluationSpec:
    """Evaluation method specification."""
    
    method: str
    """Evaluation method: "user_emulation", "llm_judge", "metrics"."""
    
    config: Dict[str, Any] = field(default_factory=dict)
    """Method-specific configuration.
    
    For user_emulation:
        {
            "emulator_manifest": "path/to/emulator.yaml",
            "criteria": ["correctness", "helpfulness"],
        }
    """
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> EvaluationSpec:
        return cls(method=data["method"], config=data.get("config", {}))


@dataclass
class PlotSpec:
    """Plot specification."""
    
    name: str
    type: str
    params: Dict[str, Any] = field(default_factory=dict)
    
    @classmethod
    def from_dict(cls, name: str, data: Dict[str, Any]) -> PlotSpec:
        return cls(
            name=name,
            type=data["type"],
            params=data.get("params", {})
        )


def _scan_dir_for_dataset_name(directory: Path, name: str) -> Optional[Path]:
    """Scan *directory* for a Dataset manifest whose metadata.name matches *name*.

    Returns the matching Path or None.  Non-manifest YAML files (no kind:Dataset)
    are matched by file stem as a last resort so unlabelled legacy files still work.
    """
    if not directory.is_dir():
        return None
    stem_fallback: Optional[Path] = None
    for candidate in sorted(directory.glob("*.yaml")):
        try:
            data = yaml.safe_load(candidate.read_text())
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        meta_name = (
            (data.get("metadata") or {}).get("name")
            or data.get("name")
        )
        if meta_name == name:
            return candidate
        # Track stem match as a fallback for files without metadata.name
        if candidate.stem == name and stem_fallback is None:
            stem_fallback = candidate
    return stem_fallback


def _resolve_dataset_by_name(
    base_dir: Path, name: str, locator: Optional[str] = None
) -> Path:
    """Resolve a Dataset manifest by its metadata.name.

    **locator values:**

    ``None`` / ``"local"``
        Search in the lab's own ``datasets/`` sub-folder, then ``base_dir``
        itself.  This is the default and covers the vast majority of cases.

    ``"<package-name>"``
        Search inside an installed Python package or a workspace library path.
        Tries (in order):

        1. ``importlib.resources.files(package).joinpath("datasets")`` — works
           for any package installed in the active venv.
        2. sys.path scan — catches paths injected via the workspace
           ``libraries:`` key in ``mas-workspace.yaml``.  Each entry is
           treated as a root; the function looks for ``<root>/datasets/``.

        Use this form when a dataset is shared across many labs and lives in
        a library package (e.g. ``locator: mas.library.samples``).

    Cross-lab references are deliberately **not** supported.  If a dataset is
    needed by multiple labs, put it in a library package and install it (or
    add the local path to ``libraries:`` in ``mas-workspace.yaml``).
    """
    if not locator or locator == "local":
        # ── Local lookup ──────────────────────────────────────────────────
        for search_dir in [base_dir / "datasets", base_dir]:
            result = _scan_dir_for_dataset_name(search_dir, name)
            if result:
                return result
        # Bare filename fallback (no YAML loading needed)
        for search_dir in [base_dir / "datasets", base_dir]:
            candidate = search_dir / f"{name}.yaml"
            if candidate.exists():
                return candidate
        raise FileNotFoundError(
            f"No Dataset named {name!r} found locally in {base_dir}"
        )

    # ── Package / library locator ─────────────────────────────────────────
    return _resolve_dataset_from_package(name, locator)


def _resolve_dataset_from_package(name: str, package: str) -> Path:
    """Resolve dataset *name* from an installed package or workspace library.

    Tries importlib.resources first (installed packages), then a sys.path
    scan (local libraries added via ``mas-workspace.yaml libraries:``).
    """
    import sys

    # 1. Installed package via importlib.resources
    try:
        import importlib.resources
        import contextlib
        _res = importlib.resources.files(package).joinpath("datasets")
        with contextlib.ExitStack() as _stk:
            pkg_dir = _stk.enter_context(importlib.resources.as_file(_res))
            result = _scan_dir_for_dataset_name(Path(pkg_dir), name)
            if result:
                return result
    except (ModuleNotFoundError, FileNotFoundError, TypeError, Exception):
        pass

    # 2. sys.path scan — for local library paths injected by mas-lab
    # Package "my.sub" maps to "my/sub"; bare name "my-lib" stays as-is
    pkg_subpath = package.replace(".", "/")
    for sys_entry in sys.path:
        for subpath in ([package] if package == pkg_subpath else [package, pkg_subpath]):
            datasets_dir = Path(sys_entry) / subpath / "datasets"
            result = _scan_dir_for_dataset_name(datasets_dir, name)
            if result:
                return result

    raise FileNotFoundError(
        f"No Dataset named {name!r} in package {package!r}. "
        f"Is the package installed or listed under 'libraries:' in mas-workspace.yaml?"
    )


@dataclass
class ExperimentConfig:
    """Complete experiment configuration."""
    
    name: str
    description: str
    
    dataset: Path
    """Resolved path to the dataset file (after name-or-path resolution)."""
    
    flavours: List[FlavourSpec]
    """Execution flavours to test."""
    
    execution: Dict[str, Any]
    """Execution parameters (n_runs, timeout, etc.)."""
    
    agent: Optional[AgentSpec] = None
    """Agent specification with scenarios (single-scenario mode)."""
    
    scenarios: Dict[str, AgentSpec] = field(default_factory=dict)
    """Multiple scenarios (multi-scenario mode). Keys are scenario names."""
    
    evaluation: Optional[EvaluationSpec] = None
    """Evaluation method (optional)."""
    
    plots: List[PlotSpec] = field(default_factory=list)
    """Plots to generate."""
    
    output_dir: Path = Path("./output")
    """Output directory."""
    
    @property
    def is_multi_scenario(self) -> bool:
        """Check if experiment uses multiple scenarios."""
        return len(self.scenarios) > 0
    
    @classmethod
    def from_yaml(cls, path: Path) -> ExperimentConfig:
        """Load experiment config from YAML.
        
        Expected structure:
            experiment:
              name: "design-patterns-eval"
              description: "..."
              
              dataset:
                path: "./datasets/math_reasoning.yaml"
                filter:  # optional
                  category: "arithmetic"
              
              agent:
                manifest: "./agents/base_agent.yaml"
                scenarios:
                  cot:
                    pattern: "chain_of_thought"
                  react:
                    pattern: "react"
              
              flavours:
                local:
                  mode: "single_process"
                  timeout: 60
                distributed:
                  mode: "multi_process"
                  timeout: 120
              
              execution:
                n_runs: 5
                parallel_scenarios: 4  # max concurrent scenarios
                pause_between_runs: 1.0
              
              evaluation:
                method: "user_emulation"
                config:
                  emulator_manifest: "./emulator.yaml"
                  criteria: ["correctness", "helpfulness"]
              
              plots:
                latency_by_scenario:
                  type: "latency_distribution"
                  params:
                    facet_by: "scenario"
                success_rate:
                  type: "success_rate"
        """
        with open(path, "r") as f:
            data = yaml.safe_load(f)
        
        exp_data = data.get("experiment", data)
        base_dir = path.parent

        # Parse dataset — v2: name reference; v1: path reference (deprecated)
        dataset_config = exp_data["dataset"]
        if "name" in dataset_config:
            dataset_path = _resolve_dataset_by_name(
                base_dir,
                dataset_config["name"],
                locator=dataset_config.get("locator"),
            )
        elif "path" in dataset_config:
            dataset_path = base_dir / dataset_config["path"]
        else:
            raise ValueError("dataset must have either 'name' or 'path'")
        
        # Parse agent(s) - support both single and multi-scenario formats
        agent = None
        scenarios = {}
        
        if "scenarios" in exp_data:
            # Multi-scenario format
            for scenario_name, scenario_data in exp_data["scenarios"].items():
                scenarios[scenario_name] = AgentSpec.from_dict(
                    scenario_data["agent"],
                    base_dir
                )
        elif "agent" in exp_data:
            # Single-scenario format (backward compatible)
            agent = AgentSpec.from_dict(exp_data["agent"], base_dir)
        else:
            raise ValueError("Experiment must have either 'agent' or 'scenarios' field")
        
        # Parse flavours
        flavours = [
            FlavourSpec.from_dict(name, config)
            for name, config in exp_data.get("flavours", {"local": {}}).items()
        ]
        
        # Parse evaluation
        evaluation = None
        if "evaluation" in exp_data:
            evaluation = EvaluationSpec.from_dict(exp_data["evaluation"])
        
        # Parse plots
        plots = [
            PlotSpec.from_dict(name, config)
            for name, config in exp_data.get("plots", {}).items()
        ]
        
        # Output directory: explicit > $MAS_BENCHMARK_ROOT/<name> > ~/.mas-lab/benchmarks/<name>
        if "output_dir" in exp_data:
            explicit = Path(exp_data["output_dir"]).expanduser()
            if explicit.is_absolute():
                output_dir = explicit
            else:
                # Relative output_dir → anchor at canonical benchmark root,
                # never relative to the experiment YAML (workspace tree).
                from mas.lab import paths as _paths
                output_dir = _paths.benchmark_root() / explicit
        else:
            from mas.lab import paths as _paths
            output_dir = _paths.benchmark_root() / exp_data["name"]
        
        return cls(
            name=exp_data["name"],
            description=exp_data.get("description", ""),
            dataset=dataset_path,
            agent=agent,
            scenarios=scenarios,
            flavours=flavours,
            execution=exp_data.get("execution", {}),
            evaluation=evaluation,
            plots=plots,
            output_dir=output_dir,
        )
    
    def generate_scenarios(
        self,
        selected_scenarios: Optional[List[str]] = None,
        max_runs: Optional[int] = None,
        limit_scenarios: Optional[int] = None,
        sample_scenarios: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Generate all scenarios to execute.
        
        A scenario slot is: (scenario_name × scenario × flavour × dataset_item × run_id)
        Tests are deduplicated automatically - same test executed only once.
        
        Args:
            selected_scenarios: Optional list of scenario names to execute (None = all)
            max_runs: Override n_runs from config (useful for testing)
            limit_scenarios: Limit to first N scenarios (applied after sampling)
            sample_scenarios: Randomly sample N scenarios before limiting
            
        Returns:
            List of scenario specifications
        """
        import random
        from mas.lab.benchmark import Dataset
        
        # Load dataset
        dataset = Dataset.from_yaml(self.dataset)
        n_runs = max_runs if max_runs is not None else self.execution.get("n_runs", 1)
        
        scenarios = []
        
        # Determine which agent specs to use
        if self.is_multi_scenario:
            # Multi-scenario mode
            agent_specs = self.scenarios
            
            # Filter if specific scenarios requested
            if selected_scenarios:
                agent_specs = {
                    name: spec for name, spec in agent_specs.items()
                    if name in selected_scenarios
                }
        else:
            # Single-scenario mode (backward compatible)
            agent_specs = {"default": self.agent}
        
        # Generate all scenario slots
        for scenario_name, agent_spec in agent_specs.items():
            for scen_name in agent_spec.scenarios.keys():
                for flavour in self.flavours:
                    for item in dataset.items:
                        for run_id in range(1, n_runs + 1):
                            scenario_config = agent_spec.scenarios[scen_name]
                            scenarios.append({
                                "scenario_name": scenario_name,
                                "scenario": scen_name,
                                "flavour": flavour.name,
                                "dataset_item": item,
                                "run_id": run_id,
                                "scenario_config": scenario_config,
                                "flavour_config": flavour.config,
                                "base_manifest": str(agent_spec.base_manifest),
                                "overlay_manifest": scenario_config.get("manifest_path"),
                            })
        
        # Apply sampling if requested
        if sample_scenarios is not None and sample_scenarios < len(scenarios):
            random.shuffle(scenarios)
            scenarios = scenarios[:sample_scenarios]
        
        # Apply limit if requested
        if limit_scenarios is not None and limit_scenarios < len(scenarios):
            scenarios = scenarios[:limit_scenarios]
        
        return scenarios
