"""Parallel-trajectory shim — re-exports the canonical implementation.

The parallel-rendering code was merged into
:mod:`mas.lab.plots.multilevel_trajectory` (``_build_dag`` now detects
parallel agent groups and annotates ``parallelGroupId/Rank/Size`` on
``TransNode`` items; the JS renderer in ``assets/multilevel.html`` draws
them side-by-side via ``agentParallelSlot()``).

This module exists for backwards-compatibility: callers that import
``plot_multilevel_trajectory_parallel`` continue to work without changes.
"""
from mas.lab.plots.multilevel_trajectory import plot_multilevel_trajectory

# Public alias — identical to the main entry point; parallel rendering is
# built-in and always active when the trace contains concurrent agents.
plot_multilevel_trajectory_parallel = plot_multilevel_trajectory

__all__ = ["plot_multilevel_trajectory_parallel"]
