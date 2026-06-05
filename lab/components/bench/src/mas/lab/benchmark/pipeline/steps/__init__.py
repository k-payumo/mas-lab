"""
Concrete step implementations for the singular pipeline system (mas.lab.benchmark.pipeline).

Steps are sourced from three locations:
  - mas.lab.benchmark.pipelines.steps   (plural, bench)  — most steps
  - mas.lab.graph.steps                  (mas-lab-graph)  — graph steps (optional)
  - mas.lab.benchmark.pipeline.steps.*  (this package)   — ProcessorStep
"""

from mas.lab.benchmark.pipelines.steps.dataset             import DatasetStep
from mas.lab.benchmark.pipelines.steps.experiment          import ExperimentStep
from mas.lab.benchmark.pipelines.steps.analysis            import AnalysisStep
from mas.lab.benchmark.pipelines.steps.plot                import PlotStep
from mas.lab.benchmark.pipelines.steps.metric              import MetricStep
from mas.lab.benchmark.pipelines.steps.eval_ioc            import EvalIoCStep
from mas.lab.benchmark.pipelines.steps.extract_trajectories import ExtractTrajectoriesStep
from mas.lab.benchmark.pipelines.steps.annotate_metrics    import AnnotateMetricsStep
from mas.lab.benchmark.pipelines.steps.eval_mce      import EvalMceStep
from mas.lab.benchmark.pipelines.steps.generate_dataset    import GenerateDatasetStep
from mas.lab.benchmark.pipelines.steps.embed               import EmbedStep
from mas.lab.benchmark.pipelines.steps.compute_drift       import ComputeDriftStep
from mas.lab.benchmark.pipelines.steps.embed_states        import EmbedStatesStep
from mas.lab.benchmark.pipelines.steps.to_impact_dataframe import ToImpactDataFrameStep
from mas.lab.benchmark.pipelines.steps.plot_trajectory     import PlotTrajectoryStep
from mas.lab.benchmark.pipelines.steps.plot_trajectory_batch import PlotTrajectoryBatchStep
from mas.lab.benchmark.pipeline.steps.process_step         import ProcessorStep
from mas.lab.benchmark.pipeline.steps.metrics_comparison_plot import MetricsComparisonPlotStep
from mas.lab.benchmark.pipeline.steps.collect_metrics        import CollectMetricsStep
from mas.lab.benchmark.pipeline.steps.plotnine_step          import PlotNineStep
from mas.lab.benchmark.pipeline.steps.eval_batch             import EvalBatchStep
from mas.lab.benchmark.pipeline.steps.eval_adversarial       import EvalAdversarialStep
from mas.lab.benchmark.pipeline.steps.eval_adversarial_kg    import EvalAdversarialKGStep
from mas.lab.benchmark.pipeline.steps.eval_trip_planner_gt   import EvalTripPlannerGTStep
from mas.lab.benchmark.pipeline.steps.to_dataframe           import ToDataFrameStep
from mas.lab.benchmark.pipeline.steps.join_dataframe         import JoinDataFrameStep
from mas.lab.benchmark.pipeline.steps.locomo                 import LoCoMoCsvEvalStep, LoCoMoIngestStep, LoCoMoMemoryBuildStep
from mas.lab.benchmark.pipeline.steps.collect_dataframe      import CollectDataFrameStep
from mas.lab.benchmark.pipeline.steps.gather_level           import GatherLevelStep
from mas.lab.benchmark.pipeline.steps.ci_plot                import CIPlotStep
from mas.lab.benchmark.pipeline.steps.compute_ci             import ComputeCIStep
from mas.lab.benchmark.pipeline.steps.pipeline_diagram_step  import PipelineDiagramStep
from mas.lab.benchmark.pipeline.steps.extract_trace_stats    import ExtractTraceStatsStep
from mas.lab.benchmark.pipeline.steps.extract_sys_stats      import ExtractSysStatsStep
from mas.lab.benchmark.pipeline.steps.extract_mealy_stats    import ExtractMealyStatsStep
from mas.lab.benchmark.pipelines.steps.plot_ggplot           import PlotPipelineStep

try:
    from mas.lab.graph.steps.normalize_events import NormalizeEventsStep
    from mas.lab.graph.steps.normalize_otel   import NormalizeOtelStep
    from mas.lab.graph.steps.normalize_observe import NormalizeObserveStep
    from mas.lab.graph.steps.neo4j_push       import Neo4jPushStep
    _graph_available = True
except ImportError:
    NormalizeEventsStep = None  # type: ignore[assignment,misc]
    NormalizeOtelStep = None  # type: ignore[assignment,misc]
    NormalizeObserveStep = None  # type: ignore[assignment,misc]
    Neo4jPushStep = None  # type: ignore[assignment,misc]
    _graph_available = False

__all__ = [
    "DatasetStep",
    "ExperimentStep",
    "AnalysisStep",
    "PlotStep",
    "PlotTrajectoryStep",
    "PlotTrajectoryBatchStep",
    "MetricStep",
    "EvalIoCStep",
    "ExtractTrajectoriesStep",
    "AnnotateMetricsStep",
    "EvalMceStep",
    "GenerateDatasetStep",
    "EmbedStep",
    "ComputeDriftStep",
    "EmbedStatesStep",
    "ToImpactDataFrameStep",
    "ProcessorStep",
    "MetricsComparisonPlotStep",
    "CollectMetricsStep",
    "PlotNineStep",
    "EvalBatchStep",
    "EvalAdversarialStep",
    "EvalAdversarialKGStep",
    "EvalTripPlannerGTStep",
    "ToDataFrameStep",
    "JoinDataFrameStep",
    "NormalizeEventsStep",
    "NormalizeOtelStep",
    "NormalizeObserveStep",
    "Neo4jPushStep",
    "LoCoMoCsvEvalStep",
    "LoCoMoIngestStep",
    "LoCoMoMemoryBuildStep",
    "CIPlotStep",
    "ComputeCIStep",
    "ExtractTraceStatsStep",
    "ExtractSysStatsStep",
    "ExtractMealyStatsStep",
]
