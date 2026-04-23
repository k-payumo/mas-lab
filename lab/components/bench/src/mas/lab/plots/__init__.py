"""mas.lab.plots — trajectory and MAS visualisation helpers.

Public API::

    from mas.lab.plots.trajectory import load_trace, plot_trajectory
    from mas.lab.plots.multilevel_trajectory import plot_multilevel_trajectory
    from mas.lab.plots.multilevel_trajectory_parallel import plot_multilevel_trajectory_parallel
    from mas.lab.plots.multilevel_trajectory_processor import MultilevelTrajectoryPlotter
    from mas.lab.plots.communication_flow import plot_communication_flow
    from mas.lab.plots.communication_flow import CommunicationFlowPlotter
    from mas.lab.plots.palette import PALETTE, level_color, call_type_color

``plot_multilevel_trajectory`` — stable baseline (PR #11, no parallelism support).
``plot_multilevel_trajectory_parallel`` — parallel-aware version (dev branch).
"""
from mas.lab.plots.trajectory import load_trace, plot_trajectory
from mas.lab.plots.multilevel_trajectory import plot_multilevel_trajectory
from mas.lab.plots.multilevel_trajectory_parallel import plot_multilevel_trajectory_parallel
from mas.lab.plots.multilevel_trajectory_processor import MultilevelTrajectoryPlotter
from mas.lab.plots.communication_flow import plot_communication_flow, CommunicationFlowPlotter
from mas.lab.plots.palette import PALETTE, level_color, call_type_color
from mas.lab.plots.loaders import TrajectoryLoader  # noqa: F401 — registers trajectory-loader

__all__ = [
    "load_trace",
    "plot_trajectory",
    "plot_multilevel_trajectory",
    "plot_multilevel_trajectory_parallel",
    "MultilevelTrajectoryPlotter",
    "plot_communication_flow",
    "CommunicationFlowPlotter",
    "TrajectoryLoader",
    "PALETTE",
    "level_color",
    "call_type_color",
]
