"""PluginFactory - global plugin resolver by URN/alias.

Runtime code must not import concrete plugin implementations directly.
It resolves plugin classes via the registry and instantiates them here.
"""

from __future__ import annotations

from typing import Any, Type

from mas.runtime.registry import get_registry


class PluginFactory:
    """Factory for runtime plugins resolved from registry URNs or aliases."""

    @classmethod
    def resolve_class(cls, name_or_urn: str, variant: str = "") -> Type[Any]:
        reg = get_registry()
        info = reg.resolve(name_or_urn, variant=variant)
        if info is None:
            raise ValueError(f"Unknown plugin '{name_or_urn}'. Add it to plugin_registry.yaml")
        return info.load_class()

    @classmethod
    def create(cls, name_or_urn: str, variant: str = "", **kwargs: Any) -> Any:
        plugin_cls = cls.resolve_class(name_or_urn, variant=variant)
        return plugin_cls(**kwargs)
