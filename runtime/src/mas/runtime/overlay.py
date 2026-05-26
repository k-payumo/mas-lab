"""
OASF Overlay System - Merge partial manifests into base agent configuration.

Overlays allow pattern variants to override specific sections of a base agent
without duplicating the entire manifest. This enables:
- Design pattern injection (spec.design_pattern)
- Tool additions/overrides (spec.tools)
- Configuration changes (spec.llm, spec.execution)

Usage:
    base = load_manifest("agent.yaml")
    overlay = load_manifest("patterns/cot.yaml")
    merged = merge_overlay(base, overlay)
"""

from pathlib import Path
from typing import Any, Dict

import yaml
from mas.runtime.manifest.composition import merge_agent_overlay
from mas.runtime.manifest.validator import AgentSeparationValidator, OverlayManifestValidator


def load_manifest(
    path: Path | str,
    *,
    validate: bool = True,
) -> Dict[str, Any]:
    """Load a YAML manifest (base agent or overlay).

    Args:
        path: Path to the YAML file.
        validate: When ``True`` (default), enforce model/access separation
            rules (no model names or access config in overlay files).
    """
    with open(path, "r") as f:
        data = yaml.safe_load(f)
    if isinstance(data, dict):
        # Detect kind: overlays may not declare a top-level kind
        kind = str(data.get("kind", "")).lower()
        if kind == "agent":
            # Base agent manifest — only forbid access/infra leakage (api_base,
            # api_key_env, provider), not model names which are valid here.
            AgentSeparationValidator.validate(data, source=str(path), strict=validate)
        elif kind in ("overlay", ""):
            # Partial overlay — forbid model names and access config so they
            # don't bleed from overlays into agent specs.
            OverlayManifestValidator.validate(data, source=str(path), strict=validate)
    return data


def merge_overlay(base: Dict[str, Any], overlay: Dict[str, Any]) -> Dict[str, Any]:
    """
    Merge an overlay into a base manifest.
    
    Merge Strategy:
    - spec.design_pattern: Override (replace completely)
    - All other fields: Ignored (overlays should ONLY contain design_pattern)
    
    **Critical Rule**: Overlays should ONLY define spec.design_pattern.
    Tools, LLM config, system_prompt belong to the base agent, not the pattern.
    
    Rationale:
    - Design patterns = reasoning strategy (universal across agents)
    - Tools = agent capabilities (domain-specific)
    - Mixing them creates confusion and non-reusable patterns
    
    Args:
        base: Base agent manifest (full OASF spec)
        overlay: Overlay manifest (should only contain spec.design_pattern)
    
    Returns:
        Merged manifest
    
    Example:
        >>> base = {"spec": {"llm": {"model": "gpt-4"}, "tools": []}}
        >>> overlay = {"spec": {"design_pattern": {"type": "cot", "params": {"max_steps": 3}}}}
        >>> merged = merge_overlay(base, overlay)
        >>> merged["spec"]["design_pattern"]
        {'type': 'cot', 'params': {'max_steps': 3}}
    """
    return merge_agent_overlay(base, overlay)


def apply_overlay_path(base_path: Path | str, overlay_path: Path | str) -> Dict[str, Any]:
    """
    Load and merge base + overlay manifests from file paths.
    
    Args:
        base_path: Path to base agent manifest
        overlay_path: Path to overlay manifest
    
    Returns:
        Merged manifest
    """
    base = load_manifest(base_path)
    overlay = load_manifest(overlay_path)
    return merge_overlay(base, overlay)
