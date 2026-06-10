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
    
    Central plugin resolution by (type, id) to match manifest schema structure.
    
    Manifest Schema → Registry Mapping:
        spec.design_pattern.type="react"    → resolve_by_type("dp", "react")
        spec.context_manager.type="stack"   → resolve_by_type("cm", "stack")
        spec.coordination.type="sequential" → resolve_by_type("coordination", "sequential")
    
    Singleton — use :func:`get_registry` to access.
    """

    def __init__(self) -> None:
        self._entries: Dict[str, PluginEntry] = {}       # urn → entry
        self._shortcuts: Dict[str, str] = {}             # shortcut → urn
        self._role_aliases: Dict[str, str] = {}           # role → urn
        self._categories: Dict[str, List[str]] = {}      # category → [urn, ...]
        self._type_to_category: Dict[str, str] = {        # Manifest type → category
            "design_pattern": "dp",
            "dp": "dp",
            "context_manager": "cm",
            "cm": "cm",
            "coordination": "coordination",
            "workflow": "coordination",
        }
        self._scan_paths: List[Path] = []                 # Additional paths to scan

    def register(self, entry: PluginEntry) -> None:
        """Register a plugin entry (from YAML or dynamic registration)."""
        self._entries[entry.urn] = entry
        for sc in entry.shortcuts:
            self._shortcuts[sc.lower()] = entry.urn
        
        # Track by category (mas.dp.react → category = 'dp')
        if "." in entry.urn:
            parts = entry.urn.split(".")
            if len(parts) >= 2:
                category = parts[1]  # mas.dp.react → dp
                if category not in self._categories:
                    self._categories[category] = []
                if entry.urn not in self._categories[category]:
                    self._categories[category].append(entry.urn)

    def register_plugin(
        self,
        urn: str,
        plugin_class: Type,
        *,
        shortcuts: List[str] = None,
        variant: str = "builtin",
        description: str = "",
        **metadata: Any
    ) -> None:
        """Dynamically register a plugin class at runtime.

        Args:
            urn: Plugin URN (e.g., "mas.dp.custom")
            plugin_class: The plugin class to register
            shortcuts: Shortcut aliases (e.g., ["custom"])
            variant: Variant name (default: "builtin")
            description: Plugin description
            **metadata: Additional metadata
        """
        variant_info = VariantInfo(
            module=plugin_class.__module__,
            class_name=plugin_class.__name__,
            version=metadata.pop("version", "1.0.0"),
            description=description,
        )
        
        if urn in self._entries:
            # Add variant to existing entry
            self._entries[urn].variants[variant] = variant_info
        else:
            # Create new entry
            entry = PluginEntry(
                urn=urn,
                description=description,
                default_variant=variant,
                shortcuts=shortcuts or [],
                variants={variant: variant_info},
            )
            self.register(entry)

    def register_role_alias(self, role: str, urn: str) -> None:
        """Register a role alias (e.g., 'analyst' → 'mas.dp.react')."""
        self._role_aliases[role.lower()] = urn

    def resolve(self, name: str, variant: str = "") -> Optional[VariantInfo]:
        """Resolve a plugin by name (URN, shortcut, or role alias).

        Returns ``None`` when the name is not in the registry.
        
        Examples:
            resolve("react")           # shortcut → mas.dp.react
            resolve("mas.dp.react")    # URN (exact)
            resolve("analyst")         # role alias → mas.dp.react
        """
        key = name.lower()
        # 1. Exact URN
        if key in self._entries:
            return self._entries[key].resolve(variant)
        # 2. Shortcut or role alias
        urn = self._shortcuts.get(key) or self._role_aliases.get(key)
        if urn and urn in self._entries:
            return self._entries[urn].resolve(variant)
        return None
    
    def resolve_by_type(self, plugin_type: str, plugin_id: str, variant: str = "") -> Optional[VariantInfo]:
        """Resolve a plugin by (type, id) — matches manifest schema structure.
        
        This is the preferred resolution method for manifest-driven instantiation.
        Maps manifest schema fields directly to registry lookups:
        
            spec.design_pattern.type="react"    → resolve_by_type("dp", "react")
            spec.context_manager.type="stack"   → resolve_by_type("cm", "stack")
            spec.coordination.type="sequential" → resolve_by_type("coordination", "sequential")
        
        Args:
            plugin_type: Plugin category ("dp", "cm", "coordination", etc.) or
                        manifest field name ("design_pattern", "context_manager")
            plugin_id: Plugin identifier within that type
            variant: Specific variant (default: use default_variant)
        
        Returns:
            VariantInfo if found, None otherwise
        
        Examples:
            >>> registry.resolve_by_type("dp", "react")
            >>> registry.resolve_by_type("design_pattern", "react")  # Same
            >>> registry.resolve_by_type("cm", "stack")
        """
        # Normalize manifest field names to category names
        category = self._type_to_category.get(plugin_type.lower(), plugin_type.lower())
        
        # Try URN construction: mas.<category>.<id>
        urn = f"mas.{category}.{plugin_id.lower()}"
        if urn in self._entries:
            return self._entries[urn].resolve(variant)
        
        # Fallback: try plugin_id as shortcut
        return self.resolve(plugin_id, variant)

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

    def get_by_category(self, category: str) -> List[PluginEntry]:
        """Get all plugins in a category (e.g., 'dp', 'cm', 'coordination')."""
        urns = self._categories.get(category, [])
        return [self._entries[urn] for urn in urns if urn in self._entries]

    def add_scan_path(self, path: str | Path) -> None:
        """
        Add a directory to scan for additional plugins.

        Instead of mutating sys.path, libraries register paths here.
        The runtime can then scan these paths for plugin modules.
        """
        scan_path = Path(path).resolve()
        if scan_path not in self._scan_paths:
            self._scan_paths.append(scan_path)
            logger.debug("Added plugin scan path: %s", scan_path)

    def list_all(self) -> List[str]:
        """List all registered plugin URNs."""
        return list(self._entries.keys())

    def list_categories(self) -> List[str]:
        """List all plugin categories."""
        return list(self._categories.keys())
    
    def all_shortcuts(self) -> Dict[str, str]:
        """Return all registered shortcuts → URN mapping."""
        return self._shortcuts.copy()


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


# ── Convenience functions ────────────────────────────────────────────

def register_plugin(
    urn: str,
    plugin_class: Type,
    **kwargs: Any
) -> None:
    """Convenience function to register a plugin dynamically."""
    registry = get_registry()
    registry.register_plugin(urn, plugin_class, **kwargs)


def add_plugin_path(path: str | Path) -> None:
    """Convenience function to add a plugin scan path."""
    registry = get_registry()
    registry.add_scan_path(path)


__all__ = [
    "PluginEntry",
    "VariantInfo",
    "PluginRegistry",
    "get_registry",
    "register_plugin",
    "add_plugin_path",
]
