"""Versioned manifest loader — dispatches to the right legacy shim.

Usage
-----
::

    from mas.lab.manifests.loader import load_experiment_data, load_pipeline_data

    raw, version = load_experiment_data(path)   # normalised dict + version tag
    raw, version = load_pipeline_data(path)

Both functions return a ``(dict, str)`` tuple.  The dict is the raw YAML
content normalised to the *current* format by the appropriate legacy shim.
The string is the detected version (e.g. ``"v1"``).

Shim contract
-------------
Each ``legacy/<version>/experiment.py`` and ``legacy/<version>/pipeline.py``
module **must** export::

    def upgrade(raw: dict) -> dict:
        \"\"\"Return *raw* normalised to the current format.\"\"\"
        ...

For the first version the upgrade is a no-op (v1 == current).  For future
versions the function applies incremental field renames / additions.

A shim for version N may import the shim for version N-1 to chain upgrades::

    # legacy/v2/experiment.py
    from mas.lab.manifests.legacy.v1 import experiment as _v1

    def upgrade(raw: dict) -> dict:
        raw = _v1.upgrade(raw)   # first bring to v1→current
        ...apply v2-specific changes...
        return raw
"""
from __future__ import annotations

import importlib
import yaml
from pathlib import Path
from typing import Any, Dict, Tuple

from mas.lab.manifests.versions import (
    SUPPORTED_VERSIONS,
    detect_version,
    warn_if_legacy,
    assert_supported,
)


# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------

def load_experiment_data(path: Path) -> Tuple[Dict[str, Any], str]:
    """Parse an experiment YAML file and normalise it to the current format.

    Parameters
    ----------
    path:
        Path to the ``experiment.yaml`` file.

    Returns
    -------
    tuple[dict, str]
        ``(normalised_data, version)`` — *normalised_data* is the raw YAML dict
        after the legacy shim has been applied; *version* is the detected
        format version (e.g. ``"v1"``).

    Raises
    ------
    ValueError
        If the manifest version is no longer supported.
    """
    raw = _read_yaml(path)
    version = detect_version(raw)
    assert_supported(version, path)
    warn_if_legacy(version, "experiment", path)
    shim = _import_shim(version, "experiment")
    return shim.upgrade(raw), version


def load_pipeline_data(path: Path) -> Tuple[Dict[str, Any], str]:
    """Parse a pipeline YAML file and normalise it to the current format.

    Parameters
    ----------
    path:
        Path to the ``pipeline.yaml`` file.

    Returns
    -------
    tuple[dict, str]
        ``(normalised_data, version)`` — same semantics as
        :func:`load_experiment_data`.

    Raises
    ------
    ValueError
        If the manifest version is no longer supported.
    """
    raw = _read_yaml(path)
    version = detect_version(raw)
    assert_supported(version, path)
    warn_if_legacy(version, "pipeline", path)
    shim = _import_shim(version, "pipeline")
    return shim.upgrade(raw), version


def apply_manifest_shim(
    raw: Dict[str, Any],
    manifest_type: str,
    path: Path,
) -> Tuple[Dict[str, Any], str]:
    """Apply version detection and the appropriate shim to pre-loaded data.

    Use this variant when the caller has **already** parsed the YAML (e.g.
    with a custom loader such as ``YAMLIncludeLoader`` for ``!include``
    support).  Performs the same version check, warning, and normalisation as
    :func:`load_pipeline_data` / :func:`load_experiment_data` but skips the
    file-read step.

    Parameters
    ----------
    raw:
        Pre-loaded YAML dict (as returned by ``yaml.safe_load`` or similar).
    manifest_type:
        ``"experiment"`` or ``"pipeline"`` — used for warning messages and
        shim dispatch.
    path:
        Original file path (used only for warning/error messages).

    Returns
    -------
    tuple[dict, str]
        ``(normalised_data, version)``.
    """
    version = detect_version(raw)
    assert_supported(version, path)
    warn_if_legacy(version, manifest_type, path)
    shim = _import_shim(version, manifest_type)
    return shim.upgrade(raw), version


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _read_yaml(path: Path) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def _import_shim(version: str, manifest_type: str):
    """Dynamically import the shim module for *version* and *manifest_type*.

    Parameters
    ----------
    version:
        Version string, e.g. ``"v1"``.
    manifest_type:
        ``"experiment"`` or ``"pipeline"``.

    Returns
    -------
    module
        The shim module, which must expose an ``upgrade(raw: dict) -> dict``
        callable.
    """
    module_name = f"mas.lab.manifests.legacy.{version}.{manifest_type}"
    try:
        return importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        raise ValueError(
            f"No compatibility shim found for {manifest_type} manifest "
            f"version '{version}'.  "
            f"Expected module: {module_name}.  "
            f"Supported versions: {SUPPORTED_VERSIONS}."
        ) from exc
