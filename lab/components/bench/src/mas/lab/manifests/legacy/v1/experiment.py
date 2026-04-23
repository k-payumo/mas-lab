"""v1 experiment manifest shim — upgrade(raw) -> dict.

v1 is the initial and current format. This function is a no-op.

V1 experiment manifest schema
-------------------------------
See ``docs/manifests/legacy/v1/MANIFEST_REFERENCE.md`` for the full reference.

Quick summary::

    experiment:
      name: str
      version: "v1"           # optional; "v1" assumed when absent
      description: str

      mas:
        # Form A — overlay directory (trip-planner style)
        configs_dir: str       # path (relative to this file) to overlays dir
        base_scenario: str     # default overlay id
        # Form B — explicit MAS manifest (sre-triage style)
        manifest: str          # path to mas.yaml
        base_scenario: str

      dataset:
        path: str              # path to benchmark JSON

      scenarios:               # list
        - id: str
          overlay: str         # single overlay name  (Form A)
          overlays: [str]      # overlay stack        (Form B; stacked in order)
          description: str
          tags: [str]

      output_dir: str          # default: "./output"

      execution:
        n_runs: int            # default: 1
        parallel_scenarios: int
        timeout: int           # seconds
        pause_between_runs: float

      flavours:
        <name>:
          mode: str            # "single_process" | "multi_process"
          instrumentation: str # "otel_file" | "otel_otlp" | …
"""
from __future__ import annotations

from typing import Any, Dict


def upgrade(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Return *raw* normalised to the current experiment manifest format.

    v1 == current, so this is a no-op.  Future shims should chain::

        raw = upgrade(raw)   # bring to v1
        # … apply newer changes …
        return raw
    """
    return raw
