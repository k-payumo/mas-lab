"""mas.apps — reusable MAS sample applications.

The R-data equivalent for MAS: reference apps and datasets by name in any
experiment.yaml, regardless of where the lab lives.

Usage in Python::

    from mas.apps import get_app, list_apps

    # Get the root Path of an installed app
    path = get_app("trip-planner")
    mas_yaml = get_app("trip-planner") / "mas.yaml"
    from mas.registry import get as registry_get
    dataset  = registry_get("dataset", "trip-planner-benchmark")

Usage in experiment.yaml::

    mas:
      app: trip-planner        # resolved via AppRegistry
      configs_dir: "overlays"  # lab-local overlays on top of the app

    dataset:
      name: trip-planner-benchmark   # library-samples/datasets/trip-planner/
      # or: name: trip-planner-benchmark-100  (Dataset A, 100 items)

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
