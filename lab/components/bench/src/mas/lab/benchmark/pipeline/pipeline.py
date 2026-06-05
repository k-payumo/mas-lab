"""
Pipeline data structures and configuration.
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import inspect
import sys
import warnings as _warnings_module
import yaml
from pathlib import Path
from typing import Any, ClassVar, Dict, Iterable, List, Optional, Tuple, Union
from dataclasses import dataclass, field
from abc import ABC, abstractmethod

# ---------------------------------------------------------------------------
# Schema validation constants
# ---------------------------------------------------------------------------

#: Keys accepted at the step level in a pipeline YAML.
_STEP_KNOWN_KEYS: frozenset = frozenset({
    "name", "type", "config", "depends_on", "description", "persist", "phase",
})

#: Keys accepted at the pipeline-config level.
_CONFIG_KNOWN_KEYS: frozenset = frozenset({
    "name", "version", "description", "output", "steps",
})


# ---------------------------------------------------------------------------
# ConfigParam — declarative step parameter descriptor
# ---------------------------------------------------------------------------

_MISSING = object()  # sentinel for "no default"


@dataclass
class ConfigParam:
    """Declarative descriptor for a single config key of a pipeline step.

    Steps declare their accepted parameters via a class-level ``PARAMS`` list::

        class MyStep(PipelineStep):
            PARAMS = [
                ConfigParam("events_jsonl", str, required=True,
                            description="Path to the events.jsonl trace file."),
                ConfigParam("batch_size", int, default=200),
            ]

    These descriptors are used by ``mas-lab benchmark step-info`` to generate
    human-readable documentation.
    """

    name: str
    """Config key name (as used in the YAML ``config:`` block)."""

    type: type = str
    """Python type expected for this parameter."""

    default: Any = _MISSING
    """Default value.  Use :data:`_MISSING` (sentinel) for required params."""

    description: str = ""
    """Human-readable description shown in ``step-info`` output."""

    @property
    def required(self) -> bool:
        """True when the parameter has no default value."""
        return self.default is _MISSING

    def default_repr(self) -> str:
        """String representation of the default value."""
        if self.default is _MISSING:
            return "(required)"
        if self.default is None:
            return "null"
        return repr(self.default)


@dataclass
class StepOutput:
    """Output from a pipeline step execution."""
    
    data: Dict[str, Any] = field(default_factory=dict)
    """In-memory data to pass to dependent steps."""
    
    files: List[Path] = field(default_factory=list)
    """Files created by this step."""
    
    metadata: Dict[str, Any] = field(default_factory=dict)
    """Metadata about execution (timing, counts, etc.)."""

    warnings: List[str] = field(default_factory=list)
    """Non-fatal issues raised during execution.

    The pipeline continues; warnings are collected and surfaced to the user
    at the end of the run.  A step that only has warnings is still passing.
    Raise a Python exception to abort the pipeline at that step.
    """


@dataclass
class PipelineConfig:
    """Pipeline-wide configuration."""
    
    name: str
    version: str = "v1"
    description: str = ""
    
    output: Dict[str, Any] = field(default_factory=lambda: {"base_dir": "./output"})
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> PipelineConfig:
        return cls(
            name=data["name"],
            version=data.get("version", "v1"),
            description=data.get("description", ""),
            output=data.get("output", {"base_dir": "./output"}),
        )


class PipelineStep(ABC):
    """Base class for pipeline steps.

    Subclass this to create custom steps. Set ``type`` as a class
    attribute and implement :meth:`execute`::

        from mas.lab.benchmark.pipeline.pipeline import PipelineStep, StepOutput

        class MyStep(PipelineStep):
            type = "my_step"

            async def execute(self, ctx) -> StepOutput:
                # ... your logic ...
                return StepOutput(data={"result": 42})

    Register via dotted path in experiment YAML::

        pipeline:
          - name: custom
            type: "my_package.my_module:MyStep"

    Or via file path (resolved relative to experiment YAML)::

        pipeline:
          - name: custom
            type: "./steps/my_step.py:MyStep"
    """
    
    type: str = "base"  # Override in subclasses

    persistent: bool = False
    """Whether to persist the in-memory StepOutput to disk after execution.

    When ``True``, the executor serialises outputs to ``.cache/<step>/output.json``
    so that on the next run, a cached step whose downstream needs to re-run can
    restore its output from disk instead of being re-executed.
    Subclasses that are expensive (LLM calls, large ETL) should set this to ``True``.
    Individual instances can also opt in via the YAML config key ``persist: true``.
    """

    PARAMS: ClassVar[List[ConfigParam]] = []
    """Declarative parameter descriptors.  Subclasses override this to list
    their accepted config keys with types, defaults, and descriptions.
    Used by ``mas-lab benchmark step-info`` and future validation logic.
    """
    
    def __init__(
        self,
        name: str,
        config: Dict[str, Any],
        depends_on: Optional[List[str]] = None,
        phase: str = "post",
    ):
        self.name = name
        self.config = config
        self.depends_on = depends_on or []
        self.phase = phase
        """Execution phase: ``pre`` (before benchmark loop) or ``post`` (after)."""

    def is_persistent(self) -> bool:
        """Return True if this step's output should be persisted to disk."""
        cfg_val = self.config.get("persist")
        if cfg_val is not None:
            return bool(cfg_val)
        return getattr(self.__class__, "persistent", True)
        
    @abstractmethod
    async def execute(self, ctx: "ExecutionContext") -> StepOutput:
        """Execute the step.
        
        Args:
            ctx: Execution context with pipeline state and utilities
            
        Returns:
            StepOutput with data, files, and metadata
        """
        pass
    
    def outputs_exist(self, output_dir: Path) -> bool:
        """Check if expected outputs exist.
        
        Override in subclasses for specific output verification.
        """
        return True  # Default: assume outputs exist

    @property
    def output_artifacts(self) -> "List[Tuple[str, Any]]":
        """Declare the artifacts this step produces, as ``(data_key, Artifact)`` pairs.

        ``data_key`` is the key under which the loaded value will appear in
        :attr:`StepOutput.data` when the step is restored from cache.

        Steps that persist results to disk SHOULD override this property so
        that the executor can restore their :class:`StepOutput` without
        re-running the step.  The default is an empty list (non-resumable).

        Example::

            from mas.lab.benchmark.pipeline.resources import Artifact, Scope

            @property
            def output_artifacts(self):
                path = self.config.get("output", "results.csv")
                return [("csv_path", Artifact(name=Path(path).stem, format="csv"))]
        """
        return []
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any], base_dir: Optional[Path] = None) -> PipelineStep:
        """Create step from config dictionary.

        Step type resolution order:

        1. **Built-in registry** — short names like ``plotnine``,
           ``collect_metrics``, ``normalize_events`` etc.
        2. **Dotted import path** — ``my_package.module:MyStep`` or
           ``my_package.module.MyStep``.  The class must be a
           :class:`PipelineStep` subclass.
        3. **File path** — ``./steps/custom.py:MyStep`` or
           ``steps/custom.py:MyStep``.  Resolved relative to *base_dir*
           (the experiment YAML directory) when set, otherwise CWD.

        Args:
            data: Step specification dict (from YAML).
            base_dir: Base directory for resolving relative file paths
                in ``type`` specs.  Typically the experiment YAML directory.

        This allows users to define custom steps in their experiment
        directory without modifying the mas-lab library::

            # experiment.yaml
            pipeline:
              - name: my-analysis
                type: "./steps/analysis.py:MyAnalysisStep"
                config:
                  threshold: 0.5
        """
        step_type = data["type"]
        step_class = _resolve_step_class(step_type, base_dir=base_dir)

        # Warn on unknown top-level keys so pipeline YAML authors catch typos early.
        unknown_keys = set(data.keys()) - _STEP_KNOWN_KEYS
        if unknown_keys:
            _warnings_module.warn(
                f"Step {data.get('name', '?')!r}: unknown key(s) {sorted(unknown_keys)!r} "
                f"in pipeline YAML.  Did you mean to put them under 'config:'?",
                stacklevel=2,
            )

        # For ProcessorStep: merge the step-level 'processor' key into config
        # so that YAML like `processor: multilevel-trajectory-plotter` (outside
        # the config block) is visible to ProcessorStep.__init__.
        cfg = dict(data.get("config", {}))
        if step_type == "processor" and "processor" in data:
            cfg.setdefault("processor", data["processor"])

        return step_class(
            name=data["name"],
            config=cfg,
            depends_on=data.get("depends_on", []),
            phase=data.get("phase", "post"),
        )

    @classmethod
    def manifest(cls) -> Optional["StepManifest"]:
        """Return the step's manifest, loaded from a sibling YAML file if present."""
        src_file = inspect.getfile(cls)
        manifest_file = Path(src_file).with_suffix(".yaml")
        if manifest_file.exists():
            return StepManifest.from_yaml(manifest_file)
        return None


# ---------------------------------------------------------------------------
# Step class resolution — built-in registry + dynamic import
# ---------------------------------------------------------------------------

def _builtin_step_registry() -> Dict[str, type]:
    """Return the built-in step class registry (lazy-loaded)."""
    from mas.lab.benchmark.pipeline.steps import (
        DatasetStep,
        ExperimentStep,
        AnalysisStep,
        PlotStep,
        PlotTrajectoryStep,
        PlotTrajectoryBatchStep,
        MetricStep,
        EvalIoCStep,
        ExtractTrajectoriesStep,
        AnnotateMetricsStep,
        EvalMceStep,
        GenerateDatasetStep,
        EmbedStep,
        ComputeDriftStep,
        EmbedStatesStep,
        ToImpactDataFrameStep,
        NormalizeEventsStep,
        NormalizeOtelStep,
        NormalizeObserveStep,
        Neo4jPushStep,
        GatherLevelStep,
        ProcessorStep,
        MetricsComparisonPlotStep,
        CollectMetricsStep,
        CollectDataFrameStep,
        GatherLevelStep,
        PlotNineStep,
        EvalBatchStep,
        EvalAdversarialStep,
        EvalAdversarialKGStep,
        EvalTripPlannerGTStep,
        ToDataFrameStep,
        JoinDataFrameStep,
        LoCoMoCsvEvalStep,
        LoCoMoIngestStep,
        LoCoMoMemoryBuildStep,
        CIPlotStep,
        ComputeCIStep,
        PipelineDiagramStep,
        ExtractTraceStatsStep,
        ExtractMealyStatsStep,
        PlotPipelineStep,
    )

    registry: Dict[str, type] = {
        "dataset": DatasetStep,
        "experiment": ExperimentStep,
        "analysis": AnalysisStep,
        "plot": PlotStep,
        "plot_trajectory": PlotTrajectoryStep,
        "plot_trajectory_batch": PlotTrajectoryBatchStep,
        "metric": MetricStep,
        "eval_ioc": EvalIoCStep,
        "extract_trajectories": ExtractTrajectoriesStep,
        "annotate_metrics": AnnotateMetricsStep,
        "eval_mce": EvalMceStep,
        "generate_dataset": GenerateDatasetStep,
        "embed_trajectories": EmbedStep,
        "compute_drift": ComputeDriftStep,
        "embed_states": EmbedStatesStep,
        "to_impact_dataframe": ToImpactDataFrameStep,
        "processor": ProcessorStep,
        "metrics_comparison_plot": MetricsComparisonPlotStep,
        "collect_metrics": CollectMetricsStep,
        "collect_dataframe": CollectDataFrameStep,
        "gather_level": GatherLevelStep,
        "plotnine": PlotNineStep,
        "ggplot": PlotPipelineStep,
        "ci_plot": CIPlotStep,
        "compute_ci": ComputeCIStep,
        "eval_batch": EvalBatchStep,
        "eval_adversarial": EvalAdversarialStep,
        "eval_adversarial_kg": EvalAdversarialKGStep,
        "eval_trip_planner_gt": EvalTripPlannerGTStep,
        "to_dataframe": ToDataFrameStep,
        "join_dataframe": JoinDataFrameStep,
        "pipeline_diagram": PipelineDiagramStep,
        "locomo_csv_eval": LoCoMoCsvEvalStep,
        "locomo_ingest": LoCoMoIngestStep,
        "locomo_memory_build": LoCoMoMemoryBuildStep,
        "extract_trace_stats": ExtractTraceStatsStep,
        "extract_mealy_stats": ExtractMealyStatsStep,
    }

    # Graph steps are optional (mas-lab-graph extra)
    if NormalizeEventsStep is not None:
        registry["normalize_events"] = NormalizeEventsStep
    if NormalizeOtelStep is not None:
        registry["normalize_otel"] = NormalizeOtelStep
    if NormalizeObserveStep is not None:
        registry["normalize_observe"] = NormalizeObserveStep
    if Neo4jPushStep is not None:
        registry["neo4j_push"] = Neo4jPushStep

    # CompareKG — optional graph step
    try:
        from mas.lab.graph.steps import CompareKGStep
        registry["compare_kg"] = CompareKGStep
    except ImportError:
        pass

    # ValidateKG — optional graph step (ontology-based structural validation)
    try:
        from mas.lab.graph.steps import ValidateKGStep
        registry["validate_kg"] = ValidateKGStep
    except ImportError:
        pass

    # service_start / service_stop — infrastructure service lifecycle steps.
    # Start services (e.g. fake OTel collector) before the benchmark loop and
    # stop them afterwards.  Both steps delegate to ServiceManager.
    try:
        from mas.lab.benchmark.pipeline.steps.service_start import ServiceStartStep
        from mas.lab.benchmark.pipeline.steps.service_stop import ServiceStopStep
        registry["service_start"] = ServiceStartStep
        registry["service_stop"] = ServiceStopStep
    except ImportError:
        pass

    # export_otel — per-run OTel span export (v2 levels.run pipeline).
    # Bridges the pipelines/ per-run step into the batch pipeline registry.
    try:
        from mas.lab.benchmark.pipelines.steps.export_otel import ExportOtelStep as _ExportOtelImpl

        class _ExportOtelAdapter(PipelineStep):
            """Routes ``export_otel`` to the per-run pipelines/ implementation.

            The ``events_jsonl`` config key is expected to already be an
            absolute path (injected by the v2 pipeline expansion before this
            step is registered), so ``ctx.output_dir`` is not used.
            """

            type = "export_otel"

            def outputs_exist(self, output_dir: Path) -> bool:
                # OTLP push steps produce no deterministic on-disk output;
                # never serve them from cache so every run actually pushes spans.
                destination = self.config.get("destination", "json").lower()
                if destination in ("otlp", "mock"):
                    return False
                return True  # "json" destination writes a file — cacheable

            async def execute(self, ctx: "ExecutionContext") -> StepOutput:
                class _MinCtx:
                    """Minimal duck-type context for ExportOtelStep."""
                    output_dir = Path(".")
                    template_vars: dict = {}

                impl = _ExportOtelImpl(
                    name=self.name,
                    config=self.config,
                    depends_on=self.depends_on,
                )
                return await impl.execute(_MinCtx())  # type: ignore[arg-type]

        registry["export_otel"] = _ExportOtelAdapter
    except ImportError:
        pass

    # Steps that live in pipelines/ (plural) — bridge into the canonical registry
    try:
        from mas.lab.benchmark.pipelines.steps.plot_multilevel_trajectory import PlotMultilevelTrajectoryStep
        from mas.lab.benchmark.pipelines.steps.plot_multilevel_trajectory_batch import PlotMultilevelTrajectoryBatchStep
        from mas.lab.benchmark.pipelines.steps.plot_communication_flow import PlotCommunicationFlowStep
        from mas.lab.benchmark.pipelines.steps.plot_message_graph import PlotMessageGraphStep
        registry["plot_multilevel_trajectory"] = PlotMultilevelTrajectoryStep
        registry["plot_multilevel_trajectory_batch"] = PlotMultilevelTrajectoryBatchStep
        registry["plot_communication_flow"] = PlotCommunicationFlowStep
        registry["plot_message_graph"] = PlotMessageGraphStep
    except ImportError:
        pass

    try:
        from mas.lab.benchmark.pipelines.steps.serialize import SerializeStep
        from mas.lab.benchmark.pipelines.steps.deserialize import DeserializeStep
        registry["serialize"] = SerializeStep
        registry["deserialize"] = DeserializeStep
    except ImportError:
        pass

    try:
        from mas.lab.benchmark.pipelines.steps.list_clickhouse_sessions import ListClickhouseSessionsStep
        registry["list_clickhouse_sessions"] = ListClickhouseSessionsStep
    except ImportError:
        pass

    try:
        from mas.lab.benchmark.pipelines.steps.export_otel import ExportOtelStep as _DirectExportOtelStep
        if "export_otel" not in registry:
            registry["export_otel"] = _DirectExportOtelStep
    except ImportError:
        pass

    # visualize_kg — optional graph visualisation step
    try:
        from mas.lab.benchmark.pipelines.steps.visualize_kg import VisualizeKGStep
        registry["visualize_kg"] = VisualizeKGStep
        registry["visualize-kg"] = VisualizeKGStep
    except ImportError:
        pass

    # Additional graph steps beyond those already registered above
    try:
        from mas.lab.graph.steps import (
            NormalizeEventsBatchStep, Neo4jDumpStep,
            Neo4jAnnotateMetricsStep, ClickhouseDumpStep, VerifyOtelStep,
        )
        registry.update({
            "normalize_events_batch":    NormalizeEventsBatchStep,
            "neo4j_dump":                Neo4jDumpStep,
            "neo4j_annotate_metrics":    Neo4jAnnotateMetricsStep,
            "clickhouse_dump":           ClickhouseDumpStep,
            "verify_otel":               VerifyOtelStep,
        })
    except ImportError:
        pass

    # Neo4j batch steps — optional
    try:
        from mas.lab.benchmark.pipelines.steps.list_neo4j_sessions import ListNeo4jSessionsStep
        from mas.lab.benchmark.pipelines.steps.eval_mce_neo4j_batch import EvalMceNeo4jBatchStep
        registry["list_neo4j_sessions"] = ListNeo4jSessionsStep
        registry["eval_mce_neo4j_batch"] = EvalMceNeo4jBatchStep
    except ImportError:
        pass

    # Custom registered types always take precedence
    registry.update(_CUSTOM_STEP_TYPES)

    return registry


def get_step_registry() -> Dict[str, type]:
    """Return a dict mapping step-type strings to their PipelineStep subclasses.

    Includes core steps and optional extensions (graph, services) when installed.
    This is the single canonical registry used by both ``benchmark run``
    (inline pipeline) and ``benchmark pipeline run`` (standalone pipeline).
    Used by ``mas-lab benchmark step-info`` and related tooling.
    """
    return _builtin_step_registry()


# ---------------------------------------------------------------------------
# Custom step type registry (extensible at runtime)
# ---------------------------------------------------------------------------

_CUSTOM_STEP_TYPES: Dict[str, type] = {}
"""Custom step types registered by labs/libraries via :func:`register_step_type`."""


def register_step_type(step_type: str, step_class: type) -> None:
    """Register a custom pipeline step type.

    Called by labs to wire in lab-local steps (declared in ``lab.yaml``
    via ``plugins:``)::

        from mas.lab.benchmark.pipeline.pipeline import register_step_type
        from my_lab.steps import MyStep

        register_step_type("my_step", MyStep)
    """
    _CUSTOM_STEP_TYPES[step_type] = step_class


def _import_class(spec: str, base_dir: Optional[Path] = None) -> type:
    """Import a class from a ``module.path:ClassName`` or ``file.py:ClassName`` spec.

    Supported formats:
      - ``my_package.module:MyClass``   — standard Python import
      - ``my_package.module.MyClass``   — dotted path (last segment is class)
      - ``./steps/custom.py:MyClass``   — file path + class name
      - ``steps/custom.py:MyClass``     — relative file path + class name

    File paths are resolved relative to *base_dir* (or CWD if not given).
    """
    # File-path form: contains ".py:"
    if ".py:" in spec:
        file_part, class_name = spec.rsplit(":", 1)
        file_path = Path(file_part)
        if not file_path.is_absolute():
            root = base_dir or Path.cwd()
            file_path = root / file_path
        file_path = file_path.resolve()
        if not file_path.exists():
            raise FileNotFoundError(f"Step file not found: {file_path}")
        module_name = f"_user_steps.{file_path.stem}"
        spec_obj = importlib.util.spec_from_file_location(module_name, file_path)
        if spec_obj is None or spec_obj.loader is None:
            raise ImportError(f"Cannot load module from {file_path}")
        module = importlib.util.module_from_spec(spec_obj)
        sys.modules[module_name] = module
        spec_obj.loader.exec_module(module)
        return getattr(module, class_name)

    # Module:Class form
    if ":" in spec:
        module_path, class_name = spec.rsplit(":", 1)
    elif "." in spec:
        # Dotted form — last segment is class name
        module_path, class_name = spec.rsplit(".", 1)
    else:
        raise ValueError(
            f"Cannot resolve step type {spec!r}. "
            f"Use a built-in name, 'module.path:ClassName', or './file.py:ClassName'."
        )

    module = importlib.import_module(module_path)
    return getattr(module, class_name)


def _resolve_step_class(step_type: str, base_dir: Optional[Path] = None) -> type:
    """Resolve a step type string to a PipelineStep subclass.

    1. Check built-in registry (short names).
    2. Try dynamic import (dotted path or file path).
    """
    # 1. Built-in registry
    registry = _builtin_step_registry()
    step_class = registry.get(step_type)
    if step_class is not None:
        return step_class

    # 1b. Custom registered types (labs / plugins)
    custom = _CUSTOM_STEP_TYPES.get(step_type)
    if custom is not None:
        return custom

    # 2. Dynamic import
    try:
        cls = _import_class(step_type, base_dir=base_dir)
    except Exception as exc:
        known = ", ".join(sorted(registry.keys()))
        raise ValueError(
            f"Unknown step type: {step_type!r}. "
            f"Built-in types: {known}. "
            f"For custom steps, use 'module.path:ClassName' or './file.py:ClassName'. "
            f"Import error: {exc}"
        ) from exc

    if not (isinstance(cls, type) and issubclass(cls, PipelineStep)):
        raise TypeError(
            f"Step type {step_type!r} resolved to {cls!r}, "
            f"which is not a PipelineStep subclass."
        )
    return cls


# ---------------------------------------------------------------------------
# Artifact / manifest descriptors
# ---------------------------------------------------------------------------

@dataclass
class ArtifactSpec:
    """Describes a single input or output artifact of a pipeline step."""

    name: str
    """Logical name used to reference this artifact in config or step data."""

    kind: str
    """file | data | optional_file | optional_data"""

    description: str = ""
    """Human-readable description shown in docs and dry-run output."""

    file_pattern: str = ""
    """Glob pattern or fixed filename for file artifacts (e.g. 'kg.json')."""

    from_dependency: bool = False
    """True when the artifact is injected from an upstream step's output."""

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ArtifactSpec":
        return cls(
            name=d["name"],
            kind=d.get("kind", d.get("type", "data")),
            description=d.get("description", ""),
            file_pattern=d.get("file_pattern", d.get("file", "")),
            from_dependency=bool(d.get("from_dependency", False)),
        )


@dataclass
class StepManifest:
    """Declarative description of a pipeline step — its inputs, outputs, and config."""

    step_type: str
    description: str
    inputs: List[ArtifactSpec] = field(default_factory=list)
    outputs: List[ArtifactSpec] = field(default_factory=list)
    config_schema: Dict[str, Any] = field(default_factory=dict)
    """Optional JSON-schema-lite dict describing config keys."""

    @classmethod
    def from_yaml(cls, path: Path) -> "StepManifest":
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        step = data.get("step", data)
        return cls(
            step_type=step["type"],
            description=step.get("description", ""),
            inputs=[ArtifactSpec.from_dict(a) for a in step.get("inputs", [])],
            outputs=[ArtifactSpec.from_dict(a) for a in step.get("outputs", [])],
            config_schema=step.get("config", {}),
        )

    def describe(self) -> str:
        """Return a human-readable summary of this step."""
        lines = [f"Step: {self.step_type}", f"  {self.description}", ""]
        if self.inputs:
            lines.append("  Inputs:")
            for a in self.inputs:
                req = "optional" if "optional" in a.kind else "required"
                lines.append(f"    {a.name} ({a.kind}, {req}): {a.description}")
        if self.outputs:
            lines.append("  Outputs:")
            for a in self.outputs:
                suffix = f"  [{a.file_pattern}]" if a.file_pattern else ""
                lines.append(f"    {a.name} ({a.kind}){suffix}: {a.description}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# BatchPipelineStep — parallel / batched processing base
# ---------------------------------------------------------------------------

class BatchPipelineStep(PipelineStep, ABC):
    """Base class for steps that process a collection of items independently.

    Subclasses implement :meth:`process_one` for a single item; this class
    handles fan-out with optional concurrency control.

    Config keys
    -----------
    items : list
        Explicit list of items to process.  May be overridden via
        :meth:`_get_items` to derive items from dependencies or filesystem.
    concurrency : int
        Max simultaneous coroutines.  Default 1 (sequential).  Set > 1 to
        enable parallel execution.

    Example
    -------
    .. code-block:: yaml

        - name: normalize-all
          type: normalize_events_batch
          config:
            concurrency: 4
            items:
              - log_path: runs/baseline/traces/events.jsonl
                run_id: baseline
              - log_path: runs/full/traces/events.jsonl
                run_id: full
    """

    @abstractmethod
    async def process_one(
        self,
        item: Any,
        ctx: "ExecutionContext",  # type: ignore[name-defined]
    ) -> StepOutput:
        """Process a single item.  Must be implemented by subclasses."""

    def _get_items(self, ctx: "ExecutionContext") -> List[Any]:  # type: ignore[name-defined]
        """Return the list of items to process.

        Default: ``config["items"]``.  Override to derive from dependencies,
        filesystem glob, or any other source.
        """
        items = self.config.get("items", [])
        if not items:
            raise ValueError(
                f"Step '{self.name}': no 'items' in config.  "
                "Override _get_items() or provide config.items."
            )
        return items

    def _merge_results(
        self,
        items: List[Any],
        results: List[StepOutput],
        ctx: "ExecutionContext",  # type: ignore[name-defined]
    ) -> StepOutput:
        """Merge per-item StepOutputs into one aggregate StepOutput.

        Default: concatenates files and accumulates data lists.  Override for
        domain-specific merge logic.
        """
        all_files: List[Path] = []
        all_data: List[Dict[str, Any]] = []
        all_meta: List[Dict[str, Any]] = []
        for so in results:
            all_files.extend(so.files)
            all_data.append(so.data)
            all_meta.append(so.metadata)
        return StepOutput(
            data={"results": all_data, "items": items},
            files=all_files,
            metadata={"item_count": len(items), "results": all_meta},
        )

    async def execute(
        self,
        ctx: "ExecutionContext",  # type: ignore[name-defined]
    ) -> StepOutput:
        items = self._get_items(ctx)
        concurrency = int(self.config.get("concurrency", 1))

        if concurrency > 1:
            sem = asyncio.Semaphore(concurrency)

            async def _bounded(item: Any) -> StepOutput:
                async with sem:
                    return await self.process_one(item, ctx)

            results = await asyncio.gather(*[_bounded(item) for item in items])
        else:
            results = []
            for item in items:
                results.append(await self.process_one(item, ctx))

        return self._merge_results(items, list(results), ctx)


class YAMLIncludeLoader(yaml.SafeLoader):
    """Custom YAML loader with !include support."""
    
    def __init__(self, stream):
        self._root = Path(stream.name).parent if hasattr(stream, "name") else Path.cwd()
        super().__init__(stream)


def include_constructor(loader: YAMLIncludeLoader, node: yaml.Node) -> Any:
    """Construct !include directive."""
    path = loader.construct_scalar(node)
    include_path = loader._root / path
    
    with open(include_path, "r") as f:
        return yaml.load(f, YAMLIncludeLoader)


YAMLIncludeLoader.add_constructor("!include", include_constructor)


class Pipeline:
    """Declarative pipeline with dependency tracking."""
    
    def __init__(
        self,
        config: PipelineConfig,
        steps: List[PipelineStep],
        config_path: Optional[Path] = None,
    ):
        self.config = config
        self.steps = steps
        self.config_path = config_path
        
        # Build step lookup
        self._step_map = {step.name: step for step in steps}
        
        # Validate
        self._validate()
    
    def _validate(self):
        """Validate pipeline structure."""
        # Check for duplicate step names
        names = [step.name for step in self.steps]
        if len(names) != len(set(names)):
            duplicates = [n for n in names if names.count(n) > 1]
            raise ValueError(f"Duplicate step names: {duplicates}")
        
        # Check dependencies exist
        for step in self.steps:
            for dep in step.depends_on:
                if dep not in self._step_map:
                    raise ValueError(
                        f"Step '{step.name}' depends on unknown step '{dep}'"
                    )
        
        # Check for cycles (will be caught by resolver, but good to check early)
        from mas.lab.benchmark.pipeline.resolver import DependencyResolver
        resolver = DependencyResolver(self)
        try:
            resolver.resolve()
        except ValueError as e:
            raise ValueError(f"Pipeline validation failed: {e}")

    def get_step(self, name: str) -> Optional[PipelineStep]:
        """Get step by name."""
        return self._step_map.get(name)
    
    def get_dependencies(self, step_name: str) -> List[PipelineStep]:
        """Get dependency steps for a given step."""
        step = self.get_step(step_name)
        if not step:
            return []
        
        return [self._step_map[dep] for dep in step.depends_on if dep in self._step_map]
    
    @classmethod
    def from_yaml(cls, path: Union[str, Path]) -> Pipeline:
        """Load pipeline from YAML file.
        
        Supports !include directive for composability:
        
            steps:
              - name: "dataset"
                config: !include datasets/math.yaml
        """
        path = Path(path)
        
        with open(path, "r") as f:
            raw = yaml.load(f, YAMLIncludeLoader)

        from mas.lab.manifests import apply_manifest_shim
        data, _manifest_version = apply_manifest_shim(raw, "pipeline", path)

        pipeline_data = data.get("pipeline", data)  # Support both root and nested
        
        # Parse config
        config = PipelineConfig.from_dict(pipeline_data)
        
        # Parse steps
        steps = [
            PipelineStep.from_dict(step_data)
            for step_data in pipeline_data.get("steps", [])
        ]
        
        return cls(config=config, steps=steps, config_path=path)
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert pipeline to dictionary (for serialization)."""
        return {
            "pipeline": {
                "name": self.config.name,
                "version": self.config.version,
                "description": self.config.description,
                "output": self.config.output,
                "steps": [
                    {
                        "name": step.name,
                        "type": step.type,
                        "depends_on": step.depends_on,
                        "config": step.config,
                    }
                    for step in self.steps
                ],
            }
        }
