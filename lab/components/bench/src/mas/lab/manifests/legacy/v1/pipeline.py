"""v1 pipeline manifest shim — upgrade(raw) -> dict.

v1 is the initial and current format. This function is a no-op.

V1 pipeline manifest schema
-----------------------------
See ``docs/manifests/legacy/v1/MANIFEST_REFERENCE.md`` for the full reference.

Quick summary::

    pipeline:
      name: str
      version: "v1"           # optional; "v1" assumed when absent
      description: str

      output:
        base_dir: str          # path relative to this file; default "./output"

      steps:
        - name: str            # unique step identifier
          type: str            # registered step type (see docs for list)
          scope: str           # optional; "benchmark"|"scenario"|"item"|"run"
          depends_on: [str]    # optional; list of upstream step names
          config:              # step-type-specific key/value pairs
            key: value
            …
"""
from __future__ import annotations

from typing import Any, Dict


def upgrade(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Return *raw* normalised to the current pipeline manifest format.

    v1 == current, so this is a no-op.  Future shims should chain::

        raw = upgrade(raw)   # bring to v1
        # … apply newer changes …
        return raw
    """
    return raw
