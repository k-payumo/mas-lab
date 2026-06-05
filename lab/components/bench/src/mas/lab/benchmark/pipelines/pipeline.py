"""
Re-export from the canonical pipeline package.

mas.lab.benchmark.pipeline (singular) is the modern package name;
mas.lab.benchmark.pipelines (plural) is the legacy name kept for
backward compatibility.  All symbols now live in pipeline/.
"""
from __future__ import annotations

from mas.lab.benchmark.pipeline.pipeline import (
    _MISSING,
    _STEP_KNOWN_KEYS,
    _CONFIG_KNOWN_KEYS,
    ConfigParam,
    StepOutput,
    PipelineConfig,
    _CUSTOM_STEP_TYPES,
    register_step_type,
    PipelineStep,
    BatchPipelineStep,
    ArtifactSpec,
    StepManifest,
    YAMLIncludeLoader,
    include_constructor,
    Pipeline,
    get_step_registry,
)

__all__ = [
    "_MISSING",
    "_STEP_KNOWN_KEYS",
    "_CONFIG_KNOWN_KEYS",
    "ConfigParam",
    "StepOutput",
    "PipelineConfig",
    "_CUSTOM_STEP_TYPES",
    "register_step_type",
    "PipelineStep",
    "BatchPipelineStep",
    "ArtifactSpec",
    "StepManifest",
    "YAMLIncludeLoader",
    "include_constructor",
    "Pipeline",
    "get_step_registry",
]
