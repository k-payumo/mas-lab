"""Resolve manifest schema files from installed package dependencies."""
from __future__ import annotations

from pathlib import Path


def runtime_schema_dir() -> Path:
    """YAML schemas shipped with ``mas-runtime`` (authoritative for execution)."""
    import mas.runtime.manifest.validator as validator_mod

    return Path(validator_mod.__file__).resolve().parent / "schema"


def bench_schema_dir() -> Path:
    """YAML/JSON schemas shipped with ``mas-lab-bench`` (experiments, pipelines, datasets)."""
    import mas.lab.manifests.validator as validator_mod

    return Path(validator_mod.__file__).resolve().parent / "schema"


def editor_schema_dir() -> Path:
    """JSON editor schemas for mas-lab-ui form builders (subset of runtime fields)."""
    return Path(__file__).resolve().parent / "ui"
