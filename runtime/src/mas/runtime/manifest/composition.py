"""Composable manifest operations shared by runtime and orchestration layers.

This module is the library-centric home for declarative manifest composition:

- JSON Merge Patch application for generic manifest patching
- agent overlay merge for partial agent overlays

CLI layers should resolve *which* manifests to compose. The merge semantics
themselves live here so they remain reusable, testable, and framework-agnostic.
"""

from __future__ import annotations

import logging
from copy import deepcopy
from typing import Any, Dict

logger = logging.getLogger(__name__)


def apply_merge_patch(target: Any, patch: Any) -> Any:
    """Apply *patch* onto *target* using JSON Merge Patch semantics.

    Rules follow RFC 7396:
    - non-dict patch values replace the target entirely
    - dict values recurse
    - ``None`` deletes a key from the target mapping
    """
    if not isinstance(patch, dict):
        return patch
    if not isinstance(target, dict):
        target = {}
    for key, value in patch.items():
        if value is None:
            target.pop(key, None)
        elif isinstance(value, dict):
            target[key] = apply_merge_patch(target.get(key, {}), value)
        else:
            target[key] = value
    return target


def merge_agent_overlay(base: Dict[str, Any], overlay: Dict[str, Any]) -> Dict[str, Any]:
    """Merge an agent overlay into a base manifest.

    Supports two overlay formats:
    - Standard agent overlay: ``spec.<key>`` at the top level of spec.
    - MAS patch format (``kind: Patch``): overlay payload lives under
      ``spec.patch`` instead of directly in ``spec``.  In this case
      ``spec.patch`` is promoted to be the effective overlay spec before
      merging, so all the usual merge rules (plugins append, capabilities
      deep-merge, etc.) still apply.

    This keeps the overlay semantics in one reusable library function rather than
    scattering them across CLI-oriented orchestration code.
    """
    merged = deepcopy(base)
    if "spec" not in overlay:
        return merged

    overlay_spec = overlay["spec"]
    # MAS patch format (kind: Patch): payload is under spec.patch, not spec directly.
    # Promote spec.patch to be the effective overlay spec so all merge rules apply.
    if "patch" in overlay_spec and isinstance(overlay_spec["patch"], dict):
        overlay_spec = overlay_spec["patch"]
    base_spec = merged.setdefault("spec", {})

    if "design_pattern" in overlay_spec:
        base_spec["design_pattern"] = overlay_spec["design_pattern"]

    # spec.context — dict: merge keys; list: append entries
    if "context" in overlay_spec:
        ov_ctx = overlay_spec["context"]
        base_ctx = base_spec.get("context")
        if isinstance(ov_ctx, dict) and isinstance(base_ctx, dict):
            # Dict merge — overlay keys win
            base_ctx.update(ov_ctx)
        elif isinstance(ov_ctx, dict) and base_ctx is None:
            base_spec["context"] = dict(ov_ctx)
        elif isinstance(ov_ctx, list):
            existing = list(base_ctx or []) if isinstance(base_ctx, list) else []
            existing.extend(ov_ctx)
            base_spec["context"] = existing
        else:
            base_spec["context"] = ov_ctx

    # spec.tools — append new entries, deduplicate strings
    if "tools" in overlay_spec:
        existing_tools = list(base_spec.get("tools") or [])
        overlay_tools = list(overlay_spec["tools"] or [])
        # Deduplicate string tool names (semantic names)
        existing_names = {t for t in existing_tools if isinstance(t, str)}
        for t in overlay_tools:
            if isinstance(t, str) and t in existing_names:
                continue
            existing_tools.append(t)
            if isinstance(t, str):
                existing_names.add(t)
        base_spec["tools"] = existing_tools

    if "capabilities" in overlay_spec:
        base_caps = base_spec.setdefault("capabilities", {})
        base_caps.update(overlay_spec["capabilities"])

    if "skills_dir" in overlay_spec:
        base_spec["skills_dir"] = overlay_spec["skills_dir"]
    if "skills" in overlay_spec:
        existing_skills = list(base_spec.get("skills") or [])
        existing_set = set(existing_skills)
        for sk in (overlay_spec["skills"] or []):
            if sk not in existing_set:
                existing_skills.append(sk)
                existing_set.add(sk)
        base_spec["skills"] = existing_skills
    if "skills_include" in overlay_spec:
        base_spec["skills_include"] = overlay_spec["skills_include"]
    if "skills_exclude" in overlay_spec:
        base_spec["skills_exclude"] = overlay_spec["skills_exclude"]

    if "spec_tools" in overlay_spec:
        base_spec["spec_tools"] = overlay_spec["spec_tools"]

    if "tools_remove" in overlay_spec:
        existing = list(base_spec.get("tools_remove") or [])
        added = list(overlay_spec["tools_remove"] or [])
        seen: set[str] = set()
        merged_remove: list[str] = []
        for item in existing + added:
            if item not in seen:
                seen.add(item)
                merged_remove.append(item)
        base_spec["tools_remove"] = merged_remove

    if "plugins" in overlay_spec:
        existing_plugins = list(base_spec.get("plugins") or [])
        overlay_plugins = list(overlay_spec["plugins"] or [])
        name_to_idx: dict[str, int] = {}
        result_plugins = list(existing_plugins)
        for idx, existing_plugin in enumerate(result_plugins):
            key = existing_plugin.get("name") or existing_plugin.get("class_name", "")
            if key:
                name_to_idx[key] = idx
        for overlay_plugin in overlay_plugins:
            key = overlay_plugin.get("name") or overlay_plugin.get("class_name", "")
            if key and key in name_to_idx:
                result_plugins[name_to_idx[key]] = overlay_plugin
            else:
                result_plugins.append(overlay_plugin)
        base_spec["plugins"] = result_plugins

    if "memory" in overlay_spec:
        base_spec["memory"] = overlay_spec["memory"]

    if "memory_params" in overlay_spec:
        # Deep-merge so overlays can override individual keys (e.g. blocks)
        # without replacing unrelated memory params.
        base_mp = base_spec.get("memory_params") or {}
        ov_mp = overlay_spec["memory_params"] or {}
        if isinstance(ov_mp, dict) and isinstance(base_mp, dict):
            base_mp.update(ov_mp)
            base_spec["memory_params"] = base_mp
        else:
            base_spec["memory_params"] = ov_mp

    if "memory_seed" in overlay_spec:
        existing_seed = list(base_spec.get("memory_seed") or [])
        existing_seed.extend(overlay_spec["memory_seed"] or [])
        base_spec["memory_seed"] = existing_seed

    # llm: deep-merge so individual keys (model, api_base, …) can be changed
    # without replacing the entire llm block.
    if "llm" in overlay_spec:
        base_llm = base_spec.get("llm") or {}
        if isinstance(overlay_spec["llm"], dict) and isinstance(base_llm, dict):
            base_llm.update(overlay_spec["llm"])
            base_spec["llm"] = base_llm
        else:
            base_spec["llm"] = overlay_spec["llm"]

    # execution: replace (typically small scalar / flag overrides)
    if "execution" in overlay_spec:
        base_spec["execution"] = overlay_spec["execution"]

    # control: deep-merge plugin configs; null disables a plugin
    if "control" in overlay_spec:
        base_ctrl = base_spec.get("control") or {}
        ov_ctrl = overlay_spec["control"] or {}
        if isinstance(ov_ctrl, dict):
            for k, v in ov_ctrl.items():
                if v is None:
                    base_ctrl.pop(k, None)
                elif isinstance(v, dict) and isinstance(base_ctrl.get(k), dict):
                    base_ctrl[k].update(v)
                else:
                    base_ctrl[k] = v
            base_spec["control"] = base_ctrl
        else:
            base_spec["control"] = ov_ctrl

    # governance: deep-merge plugin configs; null disables a plugin
    if "governance" in overlay_spec:
        base_gov = base_spec.get("governance") or {}
        ov_gov = overlay_spec["governance"] or {}
        if isinstance(ov_gov, dict):
            for k, v in ov_gov.items():
                if v is None:
                    base_gov.pop(k, None)
                elif isinstance(v, dict) and isinstance(base_gov.get(k), dict):
                    base_gov[k].update(v)
                else:
                    base_gov[k] = v
            base_spec["governance"] = base_gov
        else:
            base_spec["governance"] = ov_gov

    # observability: deep-merge plugin configs; null disables a plugin
    if "observability" in overlay_spec:
        base_obs = base_spec.get("observability") or {}
        ov_obs = overlay_spec["observability"] or {}
        if isinstance(ov_obs, dict):
            for k, v in ov_obs.items():
                if v is None:
                    base_obs.pop(k, None)
                elif isinstance(v, dict) and isinstance(base_obs.get(k), dict):
                    base_obs[k].update(v)
                else:
                    base_obs[k] = v
            base_spec["observability"] = base_obs
        else:
            base_spec["observability"] = ov_obs

    # context_manager: deep-merge (overlay sources extend/override base sources)
    if "context_manager" in overlay_spec:
        base_cm = base_spec.get("context_manager") or {}
        overlay_cm = overlay_spec["context_manager"]
        # Each key in context_manager (skills, memory, ...) is merged independently
        for cm_key, cm_val in overlay_cm.items():
            if isinstance(cm_val, list) and isinstance(base_cm.get(cm_key), list):
                # Union of lists (like skills merge)
                seen = set(base_cm[cm_key])
                base_cm[cm_key] = list(base_cm[cm_key]) + [v for v in cm_val if v not in seen]
            else:
                base_cm[cm_key] = cm_val
        base_spec["context_manager"] = base_cm

    handled = {
        "design_pattern",
        "context",
        "context_manager",
        "tools",
        "capabilities",
        "skills",
        "skills_dir",
        "skills_include",
        "skills_exclude",
        "spec_tools",
        "tools_remove",
        "plugins",
        "memory",
        "memory_seed",
        "llm",
        "execution",
        "control",
        "governance",
        "observability",
    }
    unexpected = set(overlay_spec.keys()) - handled
    if unexpected:
        logger.warning(
            "Overlay contains unrecognised spec fields (will be ignored): %s",
            unexpected,
        )

    if "metadata" in overlay and "metadata" in merged:
        merged["metadata"]["overlay_applied"] = (
            overlay.get("metadata", {}).get("name", "unknown")
        )

    return merged


__all__ = ["apply_merge_patch", "merge_agent_overlay"]