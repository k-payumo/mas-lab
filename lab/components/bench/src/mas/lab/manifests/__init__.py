"""Versioned manifest loading for experiment and pipeline YAML files.

Public API
----------
load_experiment_data(path)  →  (raw_dict, version_str)
load_pipeline_data(path)    →  (raw_dict, version_str)
apply_manifest_shim(raw, manifest_type, path)  →  (raw_dict, version_str)
is_rc(version)   →  bool      # True for 'v2-rc0', False for 'v1'
strip_rc(version) →  str      # 'v2-rc0' → 'v2'

Versioning model
----------------
* **RC** (``vN-rcM``): dev snapshots, can break freely, no legacy shim.
  Only the *current* RC is supported; older RCs are rejected.
* **Released** (``vN``): stable. When a breaking change is needed the
  current released version gets a shim in ``legacy/vN/`` and
  ``CURRENT_VERSION`` bumps to ``vN+1-rc0``.

Adding support for a future version
------------------------------------
Follow the RC workflow in ``docs/manifests/CHANGELOG.md``:
introduce a breaking change on a released version by creating a
``legacy/vN/`` shim, then bump ``CURRENT_VERSION`` to ``vN+1-rc0``.
"""

from mas.lab.manifests.loader import (
    load_experiment_data,
    load_pipeline_data,
    apply_manifest_shim,
)
from mas.lab.manifests.versions import is_rc, strip_rc
from mas.lab.manifests.validator import (
    validate_manifest,
    ManifestValidationError,
    detect_kind,
)

__all__ = [
    "load_experiment_data",
    "load_pipeline_data",
    "apply_manifest_shim",
    "is_rc",
    "strip_rc",
    "validate_manifest",
    "ManifestValidationError",
    "detect_kind",
]
