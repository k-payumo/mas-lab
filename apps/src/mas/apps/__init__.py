"""mas.apps — reusable MAS sample applications.

The R-data equivalent for MAS: reference apps and datasets by name in any
experiment.yaml, regardless of where the lab lives.

Usage in Python::

    from mas.apps import get_app, list_apps

    # Get the root Path of an installed app
    path = get_app("trip-planner")
    mas_yaml = get_app("trip-planner") / "mas.yaml"
    dataset  = get_app("trip-planner") / "datasets" / "benchmark.json"

Usage in experiment.yaml::

    mas:
      app: trip-planner        # resolved via AppRegistry
      configs_dir: "overlays"  # lab-local overlays on top of the app

    dataset:
      app: trip-planner        # apps/trip-planner/datasets/benchmark.json
      name: benchmark          # optional, defaults to "benchmark"

Extensibility
-------------
Any Python package can ship additional apps by registering entry points under
the ``mas.apps`` group::

    [project.entry-points."mas.apps"]
    my-app = "my_package.apps:my_app_path"

where ``my_app_path`` is a callable that returns a ``pathlib.Path``.
"""
from __future__ import annotations

from ._registry import AppNotFoundError, get_app, list_apps

__all__ = ["get_app", "list_apps", "AppNotFoundError"]
