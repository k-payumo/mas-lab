"""Plugin URN registry — resolves semantic names to implementations.

The registry is the single source of truth for mapping shortcut names
(``react``, ``cot``) and URNs (``mas.dp.react``) to concrete Python
classes.  It is loaded from ``plugin_registry.yaml`` at import time
and populates :class:`DPFactory` automatically.

URN format
----------
``mas.<category>.<name>`` — purely semantic, never encodes a code path.

Resolution order for a given name:
    1. Exact URN match (``mas.dp.react``)
    2. Shortcut match (``react`` → ``mas.dp.react``)
    3. Role alias (``analyst`` → ``mas.dp.react``)
    4. Fall through to DPFactory legacy registry (backward compat)
"""
from __future__ import annotations

import importlib
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Type

logger = logging.getLogger(__name__)

_REGISTRY_PATH = Path(__file__).parent / "plugin_registry.yaml"


@dataclass
class VariantInfo:
    """One implementation variant of a plugin URN."""
    module: str
    class_name: str
    version: str = ""
    description: str = ""

    def load_class(self) -> Type:
        """Import and return the concrete class."""
        mod = importlib.import_module(self.module)
        return getattr(mod, self.class_name)


@dataclass
class PluginEntry:
    """A single URN entry in the registry."""
    urn: str
    description: str = ""
    default_variant: str = "builtin"
    shortcuts: List[str] = field(default_factory=list)
    variants: Dict[str, VariantInfo] = field(default_factory=dict)

    @property
    def default(self) -> Optional[VariantInfo]:
        return self.variants.get(self.default_variant)

    def resolve(self, variant: str = "") -> VariantInfo:
        """Resolve to a specific variant, falling back to default."""
        key = variant or self.default_variant
        if key not in self.variants:
            raise ValueError(
                f"Unknown variant '{key}' for {self.urn}. "
                f"Available: {list(self.variants)}"
            )
        return self.variants[key]


class PluginRegistry:
    """In-memory registry loaded from ``plugin_registry.yaml``.

    Singleton — use :func:`get_registry` to access.
    """

    def __init__(self) -> None:
        self._entries: Dict[str, PluginEntry] = {}       # urn → entry
        self._shortcuts: Dict[str, str] = {}             # shortcut → urn
        self._role_aliases: Dict[str, str] = {}           # role → urn

    def register(self, entry: PluginEntry) -> None:
        self._entries[entry.urn] = entry
        for sc in entry.shortcuts:
            self._shortcuts[sc.lower()] = entry.urn

    def register_role_alias(self, role: str, urn: str) -> None:
        self._role_aliases[role.lower()] = urn

    def resolve(self, name: str, variant: str = "") -> Optional[VariantInfo]:
        """Resolve a name (URN, shortcut, or role alias) to a VariantInfo.

        Returns ``None`` when the name is not in the registry (caller should
        fall back to legacy DPFactory lookup).
        """
        key = name.lower()
        # 1. Exact URN
        if key in self._entries:
            return self._entries[key].resolve(variant)
        # 2. Shortcut
        urn = self._shortcuts.get(key) or self._role_aliases.get(key)
        if urn and urn in self._entries:
            return self._entries[urn].resolve(variant)
        return None

    def urn_for(self, name: str) -> Optional[str]:
        """Return the canonical URN for a name (shortcut → URN)."""
        key = name.lower()
        if key in self._entries:
            return key
        return self._shortcuts.get(key) or self._role_aliases.get(key)

    def all_shortcuts(self) -> Dict[str, str]:
        """Return all shortcut → URN mappings (for backward-compat registration)."""
        merged = dict(self._shortcuts)
        merged.update(self._role_aliases)
        return merged


# ── Singleton ───────────────────────────────────────────────────────

_instance: Optional[PluginRegistry] = None


def get_registry() -> PluginRegistry:
    """Return the singleton PluginRegistry, loading from YAML on first access."""
    global _instance
    if _instance is None:
        _instance = _load_registry()
    return _instance


def _load_registry() -> PluginRegistry:
    """Parse ``plugin_registry.yaml`` into a PluginRegistry."""
    reg = PluginRegistry()

    if not _REGISTRY_PATH.exists():
        logger.warning("Plugin registry not found: %s", _REGISTRY_PATH)
        return reg

    try:
        import yaml
        with open(_REGISTRY_PATH, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except Exception as exc:
        logger.warning("Failed to load plugin registry: %s", exc)
        return reg

    # Design patterns
    for urn, info in (data.get("design_patterns") or {}).items():
        if not isinstance(info, dict):
            continue
        variants = {}
        for vname, vdata in (info.get("variants") or {}).items():
            if isinstance(vdata, dict):
                variants[vname] = VariantInfo(
                    module=vdata.get("module", ""),
                    class_name=vdata.get("class", ""),
                    version=vdata.get("version", ""),
                )
        entry = PluginEntry(
            urn=urn,
            description=info.get("description", ""),
            default_variant=info.get("default", "builtin"),
            shortcuts=info.get("shortcuts", []),
            variants=variants,
        )
        reg.register(entry)

    # Context managers
    for urn, info in (data.get("context_managers") or {}).items():
        if not isinstance(info, dict):
            continue
        variants = {}
        for vname, vdata in (info.get("variants") or {}).items():
            if isinstance(vdata, dict):
                variants[vname] = VariantInfo(
                    module=vdata.get("module", ""),
                    class_name=vdata.get("class", ""),
                    version=vdata.get("version", ""),
                )
        entry = PluginEntry(
            urn=urn,
            description=info.get("description", ""),
            default_variant=info.get("default", "builtin"),
            shortcuts=info.get("shortcuts", []),
            variants=variants,
        )
        reg.register(entry)

    # Generic plugins (observability, transport, providers, etc.)
    for urn, info in (data.get("plugins") or {}).items():
        if not isinstance(info, dict):
            continue
        variants = {}
        for vname, vdata in (info.get("variants") or {}).items():
            if isinstance(vdata, dict):
                variants[vname] = VariantInfo(
                    module=vdata.get("module", ""),
                    class_name=vdata.get("class", ""),
                    version=vdata.get("version", ""),
                )
        entry = PluginEntry(
            urn=urn,
            description=info.get("description", ""),
            default_variant=info.get("default", "builtin"),
            shortcuts=info.get("shortcuts", []),
            variants=variants,
        )
        reg.register(entry)

    # Role aliases
    for role, target_urn in (data.get("role_aliases") or {}).items():
        reg.register_role_alias(role, target_urn)

    logger.debug(
        "Plugin registry loaded: %d entries, %d shortcuts, %d role aliases",
        len(reg._entries), len(reg._shortcuts), len(reg._role_aliases),
    )
    return reg
