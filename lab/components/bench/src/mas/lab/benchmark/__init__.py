"""
Reusable benchmark infrastructure for MAS evaluations.

Provides composable primitives for:
- Dataset management
- Multi-run orchestration  
- Incremental results storage
- DataFrame consolidation
- Declarative evaluation configuration
"""

from mas.lab.benchmark.dataset import Dataset, DatasetItem
from mas.lab.benchmark.runner import MultiRunOrchestrator
from mas.lab.benchmark.storage import ResultStorage, RunMetadata
from mas.lab.benchmark.analysis import ResultAnalyzer
from mas.lab.benchmark.visualization import ResultVisualizer
from mas.lab.benchmark.metadata import (
    BenchmarkMetadata,
    BenchmarkState,
    BenchmarkStatus,
    ScenarioResult,
    ScenarioState,
)
from mas.lab.benchmark.state import EnhancedBenchmarkState
from mas.lab.benchmark.lock import BenchmarkLock, LockInfo
from mas.lab.benchmark.results import ExperimentResults, ScenarioView, ItemView, RunView

__all__ = [
    "Dataset",
    "DatasetItem",
    "MultiRunOrchestrator",
    "ResultStorage",
    "RunMetadata",
    "ResultAnalyzer",
    "ResultVisualizer",
    "BenchmarkMetadata",
    "BenchmarkState",
    "BenchmarkStatus",
    "ScenarioResult",
    "ScenarioState",
    "EnhancedBenchmarkState",
    "BenchmarkLock",
    "LockInfo",
    "ExperimentResults",
    "ScenarioView",
    "ItemView",
    "RunView",
]
