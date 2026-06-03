"""
Pipeline data structures and configuration.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import warnings as _warnings_module
import yaml
from pathlib import Path
from typing import Any, ClassVar, Dict, Iterable, List, Optional, Union
from dataclasses import dataclass, field
from abc import ABC, abstractmethod

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Schema constants
# ---------------------------------------------------------------------------

#: Keys accepted at the step level in a pipelines/ YAML file.
#: Any other key triggers a warning at parse time.
_STEP_KNOWN_KEYS: frozenset[str] = frozenset({
    "name", "type", "config", "depends_on", "description", "persist",
})

#: Keys accepted at the pipeline-config level.
_CONFIG_KNOWN_KEYS: frozenset[str] = frozenset({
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
                ConfigParam("batch_size", int, default=200,
                            description="Number of items per batch."),
            ]

    These descriptors are used by ``mas-lab benchmark step-info`` to generate
    human-readable documentation and by future validation logic.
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
    """Output from a pipeline step execution.

    Stream / artifact duality
    -------------------------
    Every step that produces data should expose it **both** ways:

    * ``data[key]`` — in-memory value (avoids I/O when the next step is in the
      same process).  Use stable key names documented in each step's reference.
    * ``files`` — artifact files on disk (serialised form of the same data).
      Downstream steps that prefer file I/O read from ``data["<key>_path"]``
      (the path of the corresponding file) rather than the value directly.

    Sink steps (Neo4j, OTel collector) produce **no output artifacts** — they
    only appear in ``files`` if they write a receipt / log file.

    Warnings vs errors
    ------------------
    * Non-fatal issues (schema gaps, recommended-attribute violations) go in
      ``warnings``.  The pipeline continues; warnings are surfaced in the run
      report and printed at the end.
    * Fatal issues raise a Python exception (``RuntimeError``, ``ValueError``,
      etc.) and halt the pipeline at that step.
    """

    data: Dict[str, Any] = field(default_factory=dict)
    """In-memory data to pass to dependent steps.

    Keys follow the convention ``<noun>`` for objects and ``<noun>_path`` for
    the corresponding artifact file path (e.g. ``"kg"`` / ``"kg_path"``).
    """

    files: List[Path] = field(default_factory=list)
    """Artifact files written by this step (serialised form of ``data``)."""

    metadata: Dict[str, Any] = field(default_factory=dict)
    """Execution metadata: timing, counts, config snapshot, etc."""

    warnings: List[str] = field(default_factory=list)
    """Non-fatal issues raised during execution.

    The pipeline continues; warnings are collected into the run report and
    surfaced to the user at the end of the run.  A step that only has warnings
    is considered **passing**.  Use a plain ``raise`` to abort the pipeline.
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
        unknown = set(data) - _CONFIG_KNOWN_KEYS
        if unknown:
            _warnings_module.warn(
                f"Pipeline config has unknown keys: {sorted(unknown)}. "
                "These will be ignored. Check for typos or wrong system "
                "(experiment.yaml pipeline: uses the benchmark runner, "
                "not the standalone pipeline executor).",
                stacklevel=3,
            )
        return cls(
            name=data["name"],
            version=data.get("version", "v1"),
            description=data.get("description", ""),
            output=data.get("output", {"base_dir": "./output"}),
        )


# ---------------------------------------------------------------------------
# Step Type Registry (extensible via register_step_type)
# ---------------------------------------------------------------------------

_CUSTOM_STEP_TYPES: Dict[str, type] = {}
"""Custom step types registered by labs/libraries via register_step_type()."""


def register_step_type(step_type: str, step_class: type) -> None:
    """Register a custom step type for use in pipelines.
    
    Called by labs to register their own steps that aren't in the core
    mas-lab library. Example::
    
        from mas.lab.benchmark.pipelines.pipeline import register_step_type
        from my_lab.steps import MyCustomStep
        
        register_step_type("my_custom_step", MyCustomStep)
    
    Args:
        step_type: The ``type:`` string used in pipeline YAML
        step_class: The PipelineStep subclass to instantiate
    """
    _CUSTOM_STEP_TYPES[step_type] = step_class


class PipelineStep(ABC):
    """Base class for pipeline steps."""
    
    type: str = "base"  # Override in subclasses

    persistent: bool = False
    """Whether to persist the in-memory StepOutput to disk after execution.

    When ``True``, the executor serialises ``data`` / ``files`` to
    ``.cache/<step>/output.json`` so that on the next run, a cached step
    whose downstream needs to re-run can restore its output from disk
    instead of being re-executed.

    Subclasses that are expensive (LLM calls, large ETL) should set this
    to ``True``.  Individual instances can also opt in via the YAML config
    key ``persist: true``.
    """

    PARAMS: ClassVar[list[ConfigParam]] = []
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

    def is_persistent(self) -> bool:
        """Return True if this step's output should be persisted to disk.

        Checks the YAML config key ``persist`` first; falls back to the
        class-level ``persistent`` attribute.
        """
        cfg_val = self.config.get("persist")
        if cfg_val is not None:
            return bool(cfg_val)
        return self.__class__.persistent
        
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
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> PipelineStep:
        """Create step from config dictionary."""
        # Import step types here to avoid circular imports
        from mas.lab.benchmark.pipelines.steps import (
            DatasetStep,
            ExperimentStep,
            AnalysisStep,
            PlotStep,
            PlotTrajectoryStep,
            MetricStep,
            EvalIoCStep,
            ExtractTrajectoriesStep,
            AnnotateMetricsStep,
            ExportOtelStep,
            GenerateDatasetStep,
            EmbedStep,
        )
        from mas.lab.benchmark.pipelines.steps.compute_drift import ComputeDriftStep
        from mas.lab.benchmark.pipelines.steps.embed_states import EmbedStatesStep
        from mas.lab.benchmark.pipelines.steps.plot_ggplot import PlotPipelineStep
        from mas.lab.benchmark.pipelines.steps.to_impact_dataframe import ToImpactDataFrameStep
        from mas.lab.benchmark.pipelines.steps.plot_trajectory_batch import PlotTrajectoryBatchStep
        from mas.lab.benchmark.pipelines.steps.plot_multilevel_trajectory import PlotMultilevelTrajectoryStep
        from mas.lab.benchmark.pipelines.steps.plot_multilevel_trajectory_batch import PlotMultilevelTrajectoryBatchStep
        from mas.lab.benchmark.pipelines.steps.plot_communication_flow import PlotCommunicationFlowStep
        from mas.lab.benchmark.pipelines.steps.eval_mce import EvalMceStep

        # visualize_kg is optional — shipped separately
        try:
            from mas.lab.benchmark.pipelines.steps.visualize_kg import VisualizeKGStep as _VisualizeKGStep
            _visualize_kg_steps: dict = {"visualize-kg": _VisualizeKGStep, "visualize_kg": _VisualizeKGStep}
        except ImportError:
            _visualize_kg_steps: dict = {}
        from mas.lab.benchmark.pipelines.steps.list_clickhouse_sessions import ListClickhouseSessionsStep
        from mas.lab.benchmark.pipeline.steps.eval_batch import EvalBatchStep
        from mas.lab.benchmark.pipeline.steps.collect_metrics import CollectMetricsStep
        from mas.lab.benchmark.pipelines.steps.serialize import SerializeStep
        from mas.lab.benchmark.pipelines.steps.deserialize import DeserializeStep

        # Neo4j-specific steps are optional — requires mas-lab-neo4j
        try:
            from mas.lab.benchmark.pipelines.steps.list_neo4j_sessions import ListNeo4jSessionsStep
            from mas.lab.benchmark.pipelines.steps.eval_mce_neo4j_batch import EvalMceNeo4jBatchStep
            _neo4j_steps: dict = {
                "list_neo4j_sessions":  ListNeo4jSessionsStep,
                "eval_mce_neo4j_batch": EvalMceNeo4jBatchStep,
            }
        except ImportError:
            _neo4j_steps: dict = {}

        # Graph steps are optional — requires mas-lab-graph (rdflib, neo4j)
        try:
            from mas.lab.graph.steps import NormalizeEventsStep, NormalizeEventsBatchStep, Neo4jPushStep, Neo4jDumpStep, ValidateKGStep, Neo4jAnnotateMetricsStep, NormalizeOtelStep, NormalizeObserveStep, CompareKGStep, ClickhouseDumpStep, VerifyOtelStep
            _graph_steps: dict = {
                "normalize_events":          NormalizeEventsStep,
                "normalize_events_batch":    NormalizeEventsBatchStep,
                "normalize_otel":            NormalizeOtelStep,
                "normalize_observe":         NormalizeObserveStep,
                "neo4j_push":                Neo4jPushStep,
                "neo4j_dump":                Neo4jDumpStep,
                "validate_kg":               ValidateKGStep,
                "neo4j_annotate_metrics":    Neo4jAnnotateMetricsStep,
                "compare_kg":               CompareKGStep,
                "clickhouse_dump":           ClickhouseDumpStep,
                "verify_otel":               VerifyOtelStep,
            }
        except ImportError:
            _graph_steps = {}

        # Service lifecycle steps are optional — requires mas-lab-services
        try:
            from mas.lab.services.steps import ServiceStartStep, ServiceStopStep
            _service_steps: dict = {
                "service_start": ServiceStartStep,
                "service_stop":  ServiceStopStep,
            }
        except ImportError:
            _service_steps = {}

        step_type = data["type"]
        
        # First check custom registered types (labs can register their own steps)
        if step_type in _CUSTOM_STEP_TYPES:
            step_class = _CUSTOM_STEP_TYPES[step_type]
        else:
            # Fall back to core step classes
            step_classes = {
                "dataset": DatasetStep,
                "experiment": ExperimentStep,
                "analysis": AnalysisStep,
                "plot": PlotStep,
                "ggplot": PlotPipelineStep,
                "plot_trajectory": PlotTrajectoryStep,
                "plot_trajectory_batch": PlotTrajectoryBatchStep,
                "plot_multilevel_trajectory": PlotMultilevelTrajectoryStep,
                "plot_multilevel_trajectory_batch": PlotMultilevelTrajectoryBatchStep,
                "plot_communication_flow": PlotCommunicationFlowStep,
                **_visualize_kg_steps,
                "metric": MetricStep,
                "eval_ioc": EvalIoCStep,
                "eval_mce": EvalMceStep,
                "list_clickhouse_sessions": ListClickhouseSessionsStep,
                "extract_trajectories": ExtractTrajectoriesStep,
                "annotate_metrics": AnnotateMetricsStep,
                "export_otel": ExportOtelStep,
                "generate_dataset": GenerateDatasetStep,
                "embed_trajectories": EmbedStep,
                "compute_drift": ComputeDriftStep,
                "embed_states": EmbedStatesStep,
                "to_impact_dataframe": ToImpactDataFrameStep,
                "eval_batch": EvalBatchStep,
                "collect_metrics": CollectMetricsStep,
                "serialize": SerializeStep,
                "deserialize": DeserializeStep,
                **_visualize_kg_steps,
                **_neo4j_steps,
                **_graph_steps,
                **_service_steps,
            }
            step_class = step_classes.get(step_type)
        
        if not step_class:
            raise ValueError(f"Unknown step type: {step_type} (did you forget to register it?)")
        
        unknown = set(data) - _STEP_KNOWN_KEYS
        if unknown:
            _warnings_module.warn(
                f"Step '{data.get('name', '?')}' (type '{step_type}') has "
                f"unknown keys: {sorted(unknown)}. These will be ignored. "
                "Hint: 'phase' belongs to the benchmark runner pipeline "
                "(experiment.yaml), not the standalone pipeline executor.",
                stacklevel=3,
            )
        return step_class(
            name=data["name"],
            config=data.get("config", {}),
            depends_on=data.get("depends_on", []),
        )

    @classmethod
    def manifest(cls) -> Optional["StepManifest"]:
        """Return the step's manifest, loaded from a sibling YAML file if present."""
        src_file = inspect.getfile(cls)
        manifest_file = Path(src_file).with_suffix(".yaml")
        if manifest_file.exists():
            return StepManifest.from_yaml(manifest_file)
        return None


def get_step_registry() -> dict[str, type]:
    """Return a dict mapping step-type strings to their PipelineStep subclasses.

    Includes core steps and optional extensions (graph, services) when installed.
    Used by ``mas-lab benchmark step-info`` and related tooling.
    """
    from mas.lab.benchmark.pipelines.steps.dataset import DatasetStep
    from mas.lab.benchmark.pipelines.steps.experiment import ExperimentStep
    from mas.lab.benchmark.pipelines.steps.analysis import AnalysisStep
    from mas.lab.benchmark.pipelines.steps.plot import PlotStep
    from mas.lab.benchmark.pipelines.steps.metric import MetricStep
    from mas.lab.benchmark.pipelines.steps.eval_ioc import EvalIoCStep
    from mas.lab.benchmark.pipelines.steps.eval_mce import EvalMceStep
    from mas.lab.benchmark.pipelines.steps.extract_trajectories import ExtractTrajectoriesStep
    from mas.lab.benchmark.pipelines.steps.annotate_metrics import AnnotateMetricsStep
    from mas.lab.benchmark.pipelines.steps.export_otel import ExportOtelStep
    from mas.lab.benchmark.pipelines.steps.generate_dataset import GenerateDatasetStep
    from mas.lab.benchmark.pipelines.steps.embed import EmbedStep
    from mas.lab.benchmark.pipelines.steps.plot_trajectory import PlotTrajectoryStep
    from mas.lab.benchmark.pipelines.steps.plot_trajectory_batch import PlotTrajectoryBatchStep
    from mas.lab.benchmark.pipelines.steps.plot_multilevel_trajectory import PlotMultilevelTrajectoryStep
    from mas.lab.benchmark.pipelines.steps.plot_multilevel_trajectory_batch import PlotMultilevelTrajectoryBatchStep
    from mas.lab.benchmark.pipelines.steps.plot_communication_flow import PlotCommunicationFlowStep
    from mas.lab.benchmark.pipelines.steps.plot_message_graph import PlotMessageGraphStep
    from mas.lab.benchmark.pipelines.steps.plot_ggplot import PlotPipelineStep
    from mas.lab.benchmark.pipelines.steps.visualize_kg import VisualizeKGStep
    from mas.lab.benchmark.pipelines.steps.compute_drift import ComputeDriftStep
    from mas.lab.benchmark.pipelines.steps.embed_states import EmbedStatesStep
    from mas.lab.benchmark.pipelines.steps.to_impact_dataframe import ToImpactDataFrameStep
    from mas.lab.benchmark.pipelines.steps.list_neo4j_sessions import ListNeo4jSessionsStep
    from mas.lab.benchmark.pipelines.steps.list_clickhouse_sessions import ListClickhouseSessionsStep
    from mas.lab.benchmark.pipelines.steps.eval_mce_neo4j_batch import EvalMceNeo4jBatchStep

    registry: dict[str, type] = {
        "dataset":                          DatasetStep,
        "experiment":                       ExperimentStep,
        "analysis":                         AnalysisStep,
        "plot":                             PlotStep,
        "ggplot":                           PlotPipelineStep,
        "plot_trajectory":                  PlotTrajectoryStep,
        "plot_trajectory_batch":            PlotTrajectoryBatchStep,
        "plot_multilevel_trajectory":       PlotMultilevelTrajectoryStep,
        "plot_multilevel_trajectory_batch": PlotMultilevelTrajectoryBatchStep,
        "plot_communication_flow":          PlotCommunicationFlowStep,
        "plot_message_graph":               PlotMessageGraphStep,
        "visualize-kg":                     VisualizeKGStep,
        "visualize_kg":                     VisualizeKGStep,
        "metric":                           MetricStep,
        "eval_ioc":                         EvalIoCStep,
        "eval_mce":                         EvalMceStep,
        "eval_mce_neo4j_batch":             EvalMceNeo4jBatchStep,
        "list_neo4j_sessions":              ListNeo4jSessionsStep,
        "list_clickhouse_sessions":         ListClickhouseSessionsStep,
        "extract_trajectories":             ExtractTrajectoriesStep,
        "annotate_metrics":                 AnnotateMetricsStep,
        "export_otel":                      ExportOtelStep,
        "generate_dataset":                 GenerateDatasetStep,
        "embed_trajectories":               EmbedStep,
        "compute_drift":                    ComputeDriftStep,
        "embed_states":                     EmbedStatesStep,
        "to_impact_dataframe":              ToImpactDataFrameStep,
    }

    try:
        from mas.lab.benchmark.pipeline.steps.eval_batch import EvalBatchStep
        from mas.lab.benchmark.pipeline.steps.collect_metrics import CollectMetricsStep
        registry["eval_batch"] = EvalBatchStep
        registry["collect_metrics"] = CollectMetricsStep
    except ImportError:
        pass

    try:
        from mas.lab.graph.steps import (
            NormalizeEventsStep, NormalizeEventsBatchStep,
            Neo4jPushStep, Neo4jDumpStep, ValidateKGStep,
            Neo4jAnnotateMetricsStep, NormalizeOtelStep,
            NormalizeObserveStep, CompareKGStep,
            ClickhouseDumpStep, VerifyOtelStep,
        )
        registry.update({
            "normalize_events":       NormalizeEventsStep,
            "normalize_events_batch": NormalizeEventsBatchStep,
            "normalize_otel":         NormalizeOtelStep,
            "normalize_observe":      NormalizeObserveStep,
            "neo4j_push":             Neo4jPushStep,
            "neo4j_dump":             Neo4jDumpStep,
            "validate_kg":            ValidateKGStep,
            "neo4j_annotate_metrics": Neo4jAnnotateMetricsStep,
            "compare_kg":             CompareKGStep,
            "clickhouse_dump":        ClickhouseDumpStep,
            "verify_otel":            VerifyOtelStep,
        })
    except ImportError:
        pass

    try:
        from mas.lab.services.steps import ServiceStartStep, ServiceStopStep
        registry["service_start"] = ServiceStartStep
        registry["service_stop"] = ServiceStopStep
    except ImportError:
        pass

    registry.update(_CUSTOM_STEP_TYPES)
    return registry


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
        from mas.lab.benchmark.pipelines.resolver import DependencyResolver
        resolver = DependencyResolver(self)
        try:
            resolver.resolve()
        except ValueError as e:
            raise ValueError(f"Pipeline validation failed: {e}")

        # Warn about steps that declare 'persist' inside their config dict
        # (correct) vs as a top-level step key (now caught by from_dict above).
        # This guard is a belt-and-suspenders check for subclasses that call
        # super().__init__() directly.
        for step in self.steps:
            if hasattr(step, "phase"):
                logger.warning(
                    "Step '%s' has a 'phase' attribute. 'phase' is only "
                    "meaningful in the benchmark runner pipeline "
                    "(experiment.yaml / pipeline.pipeline). It is ignored here "
                    "in the standalone pipelines executor. Remove it.",
                    step.name,
                )
    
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

        Supports two formats:

        1. Pipeline manifest format (preferred, same design as agents/MAS):

            api_version: "pipeline/v1"
            kind: Pipeline
            metadata:
              name: my-pipeline
              version: v1
              description: ...
            spec:
              output:
                base_dir: ./output
              steps:
                - name: step1
                  type: plot_trajectory_batch
                  config: ...

        2. Legacy flat format (backward-compatible):

            pipeline:
              name: my-pipeline
              steps: [...]

        Supports !include directive for composability:

            steps:
              - name: "dataset"
                config: !include datasets/math.yaml
        """
        path = Path(path)

        with open(path, "r") as f:
            data = yaml.load(f, YAMLIncludeLoader)

        # Manifest format: api_version / kind / metadata / spec
        if data.get("kind") == "Pipeline" and "spec" in data:
            meta = data.get("metadata", {})
            spec = data["spec"]
            pipeline_data = {
                "name": meta.get("name", path.stem),
                "version": meta.get("version", "v1"),
                "description": meta.get("description", ""),
                "output": spec.get("output", {"base_dir": "./output"}),
                "steps": spec.get("steps", []),
            }
        else:
            # Legacy: pipeline: {...} wrapper or bare dict
            pipeline_data = data.get("pipeline", data)

        # Parse config
        config = PipelineConfig.from_dict(pipeline_data)

        # Parse steps
        steps = [
            PipelineStep.from_dict(step_data)
            for step_data in pipeline_data.get("steps", [])
        ]

        return cls(config=config, steps=steps, config_path=path)
    
    def to_dict(self) -> Dict[str, Any]:
        """Serialize pipeline to manifest format."""
        return {
            "api_version": "pipeline/v1",
            "kind": "Pipeline",
            "metadata": {
                "name": self.config.name,
                "version": self.config.version,
                "description": self.config.description,
            },
            "spec": {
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
            },
        }
