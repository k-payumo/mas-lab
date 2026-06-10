"""Backward-compatible shim — use :mod:`mas.lab.controller.lab_registry` instead."""
from __future__ import annotations

from mas.lab.controller.lab_registry import (
    LabRegistry,
    get_lab_registry,
    CANONICAL_DEFAULT_DP,
    CANONICAL_DEFAULT_MODEL,
)

# Legacy function names used by tests and fastapi imports.
discover_registry_libraries = lambda: get_lab_registry().library_paths()
iter_experiment_files = lambda lib_dir: get_lab_registry()._iter_experiment_files(lib_dir)
iter_pipeline_files = lambda lib_dir: get_lab_registry()._iter_pipeline_files(lib_dir)
iter_dataset_files = lambda lib_dir: get_lab_registry()._iter_dataset_files(lib_dir)
collect_mas_resources = lambda lib_dir: get_lab_registry()._collect_mas_resources(lib_dir)
parse_experiment_metadata = LabRegistry._parse_experiment_metadata
parse_pipeline_metadata = LabRegistry._parse_pipeline_metadata
list_registry_objects = lambda: get_lab_registry().list_runtime_object_names()

__all__ = [
    "discover_registry_libraries",
    "iter_experiment_files",
    "iter_pipeline_files",
    "iter_dataset_files",
    "collect_mas_resources",
    "parse_experiment_metadata",
    "parse_pipeline_metadata",
    "list_registry_objects",
    "get_lab_registry",
    "LabRegistry",
    "CANONICAL_DEFAULT_MODEL",
    "CANONICAL_DEFAULT_DP",
]
