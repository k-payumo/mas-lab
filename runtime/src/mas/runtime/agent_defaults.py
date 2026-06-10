"""Logical agent defaults — workspace overrides, not infra.

Model name and design pattern are application logic (like defaulting to ReAct).
Infrastructure manifests only provide proxy endpoints and model *mappings*
(canonical name → provider-prefixed name).
"""

from __future__ import annotations

from typing import Any, Dict

CANONICAL_DEFAULT_MODEL = "gpt-4o-mini"
CANONICAL_DEFAULT_DP = "react"
CANONICAL_DEFAULT_DP_PARAMS: Dict[str, Any] = {"max_steps": 10}


def _workspace_data(workspace: Any = None) -> dict:
    if workspace is None:
        from mas.runtime.workspace_config import WorkspaceConfig

        ws = WorkspaceConfig.load()
        return getattr(ws, "_data", None) or {}
    if hasattr(workspace, "_data"):
        return workspace._data or {}
    if isinstance(workspace, dict):
        return workspace
    return {}


def resolve_default_model(workspace: Any = None) -> str:
    """Return the workspace default model, or the canonical fallback."""
    defaults = _workspace_data(workspace).get("defaults") or {}
    model = defaults.get("model")
    if model:
        return str(model)
    return CANONICAL_DEFAULT_MODEL


def resolve_default_design_pattern(workspace: Any = None) -> str:
    """Return the workspace default design pattern, or ``react``."""
    defaults = _workspace_data(workspace).get("defaults") or {}
    dp = defaults.get("design_pattern")
    if dp:
        return str(dp)
    return CANONICAL_DEFAULT_DP


def agent_defaults(workspace: Any = None) -> Dict[str, Any]:
    """Agent defaults dict for APIs and manifest builders."""
    return {
        "design_pattern": {
            "type": resolve_default_design_pattern(workspace),
            "params": dict(CANONICAL_DEFAULT_DP_PARAMS),
        },
        "models": [{"id": "default", "model": resolve_default_model(workspace)}],
    }
