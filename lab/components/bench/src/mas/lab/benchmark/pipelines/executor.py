"""
Re-export from the canonical pipeline package.

mas.lab.benchmark.pipeline (singular) is the modern package name;
mas.lab.benchmark.pipelines (plural) is the legacy name kept for
backward compatibility.  All symbols now live in pipeline/.
"""
from __future__ import annotations

from mas.lab.benchmark.pipeline.executor import (
    ExecutionPlan,
    ExecutionContext,
    ExecutionResult,
    PipelineExecutor,
)

__all__ = [
    "ExecutionPlan",
    "ExecutionContext",
    "ExecutionResult",
    "PipelineExecutor",
]
