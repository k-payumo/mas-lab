"""ApplicationRunner — pluggable lab execution façade.

The default ``mas`` backend wraps :mod:`mas.runtime` and :mod:`mas.ctl`.
Alternative backends (langgraph, langchain, autogen, ADK, …) register via
``mas.lab.runners`` entry points.
"""
from __future__ import annotations

from mas.lab.runners.protocol import (
    ApplicationRunnerProtocol,
    RunResult,
    RunnerProtocol,
)
from mas.lab.runners.registry import ApplicationRunnerRegistry, RunnerRegistry

__all__ = [
    "ApplicationRunnerProtocol",
    "ApplicationRunnerRegistry",
    "RunResult",
    "RunnerProtocol",
    "RunnerRegistry",
]
