"""
Pipeline system for declarative evaluation workflows.

Provides:
- Declarative YAML configuration
- Automatic dependency resolution (explicit + implicit)
- Change detection and selective rerun
- Composable step types (dataset, experiment, analysis, plot)
- Home Assistant-style config splitting

Example:
    ```python
    from mas.lab.benchmark.pipelines import Pipeline, PipelineExecutor
    
    # Load pipeline
    pipeline = Pipeline.from_yaml("evaluation.yaml")
    
    # Execute with automatic dependency tracking
    executor = PipelineExecutor(pipeline)
    results = await executor.run()
    
    # Selective rerun (when dataset changes)
    results = await executor.run(force_rerun=["dataset"])
    ```
"""

from mas.lab.benchmark.pipelines.pipeline import (
    Pipeline,
    PipelineStep,
    StepOutput,
    PipelineConfig,
    BatchPipelineStep,
    StepManifest,
    ArtifactSpec,
)
from mas.lab.benchmark.pipelines.resolver import DependencyResolver
from mas.lab.benchmark.pipelines.cache import CacheManager

# ExecutionContext / ExecutionPlan / PipelineExecutor are imported lazily to
# avoid a circular-import chain:
#   pipeline.executor → pipeline.cache (shim) → pipelines.cache
#   → pipelines/__init__.py → pipelines.executor (shim) → pipeline.executor
# Using __getattr__ lets Python finish loading pipeline.executor first.
_executor_exports = ("PipelineExecutor", "ExecutionContext", "ExecutionPlan")

# Step implementations
from mas.lab.benchmark.pipelines.steps import (
    DatasetStep,
    ExperimentStep,
    AnalysisStep,
    PlotStep,
    MetricStep,
)

# Graph steps (optional — available when mas-lab-graph is installed)
try:
    from mas.lab.graph.steps import NormalizeEventsStep, Neo4jPushStep, ValidateKGStep
    _graph_exports = ["NormalizeEventsStep", "Neo4jPushStep", "ValidateKGStep"]
except ImportError:
    _graph_exports = []

__all__ = [
    # Core
    "Pipeline",
    "PipelineStep",
    "BatchPipelineStep",
    "StepManifest",
    "ArtifactSpec",
    "StepOutput",
    "PipelineConfig",
    "PipelineExecutor",
    "ExecutionContext",
    "ExecutionPlan",
    "DependencyResolver",
    "CacheManager",
    # Steps
    "DatasetStep",
    "ExperimentStep",
    "AnalysisStep",
    "PlotStep",
    "MetricStep",
    *_graph_exports,
]


def __getattr__(name: str):
    """Lazy import of executor classes to break circular-import chain."""
    if name in _executor_exports:
        from mas.lab.benchmark.pipelines.executor import (  # noqa: PLC0415
            PipelineExecutor, ExecutionContext, ExecutionPlan,
        )
        # Populate the module namespace so next access is direct
        import sys
        _mod = sys.modules[__name__]
        _mod.PipelineExecutor = PipelineExecutor
        _mod.ExecutionContext = ExecutionContext
        _mod.ExecutionPlan = ExecutionPlan
        return locals()[name]
    raise AttributeError(f"module 'mas.lab.benchmark.pipelines' has no attribute {name!r}")
