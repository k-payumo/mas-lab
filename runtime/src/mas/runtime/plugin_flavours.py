"""Plugin Flavours - Environment-based capability selection.

Allows apps to request abstract capabilities, then system selects
implementation variant based on deployment flavour (dev/staging/prod).

Flavours:
- dev: Local/mock implementations (fast, no network)
- staging: Mix of local + network (hybrid testing)
- prod: Full network implementations (real services)
"""

import os
from enum import Enum
from typing import Any, Dict, Optional, Type


class Flavour(Enum):
    """Deployment flavours."""
    DEV = "dev"
    STAGING = "staging"
    PROD = "prod"
    TEST = "test"


class PluginFlavourRegistry:
    """Registry mapping capabilities to plugin implementations by flavour.
    
    Similar to mixin hierarchy (LocalToolsMixin vs MCPToolsMixin),
    but selected dynamically based on environment.
    """
    
    def __init__(self):
        """Initialize flavour registry."""
        self._registry: Dict[str, Dict[Flavour, Type]] = {}
        self._default_flavour = Flavour.DEV
    
    def register(
        self,
        capability: str,
        plugin_class: Type,
        flavour: Flavour,
    ) -> None:
        """Register plugin implementation for capability + flavour.
        
        Args:
            capability: Abstract capability name (e.g., "tools")
            plugin_class: Plugin class to instantiate
            flavour: Deployment flavour
        """
        if capability not in self._registry:
            self._registry[capability] = {}
        
        self._registry[capability][flavour] = plugin_class
    
    def get(
        self,
        capability: str,
        flavour: Optional[Flavour] = None,
        **kwargs,
    ) -> Any:
        """Get plugin instance for capability.
        
        Args:
            capability: Capability name
            flavour: Deployment flavour (auto-detect if None)
            **kwargs: Arguments for plugin constructor
        
        Returns:
            Plugin instance
        
        Raises:
            KeyError: If capability not registered
            ValueError: If no plugin for flavour
        """
        if capability not in self._registry:
            raise KeyError(f"No plugins registered for capability: {capability}")
        
        # Auto-detect flavour
        if flavour is None:
            flavour = self._detect_flavour()
        
        # Get plugin class for flavour
        capability_plugins = self._registry[capability]
        
        if flavour not in capability_plugins:
            # Fallback: try dev flavour
            if Flavour.DEV in capability_plugins:
                flavour = Flavour.DEV
            else:
                raise ValueError(
                    f"No plugin for capability '{capability}' "
                    f"with flavour '{flavour}'"
                )
        
        plugin_class = capability_plugins[flavour]
        return plugin_class(**kwargs)
    
    def _detect_flavour(self) -> Flavour:
        """Detect flavour from environment.
        
        Checks:
        1. DEPLOYMENT_FLAVOUR env var
        2. NODE_ENV (for Node.js compatibility)
        3. Default to dev
        
        Returns:
            Detected flavour
        """
        # Check explicit flavour
        flavour_str = os.getenv("DEPLOYMENT_FLAVOUR")
        if flavour_str:
            try:
                return Flavour(flavour_str.lower())
            except ValueError:
                pass
        
        # Check NODE_ENV (common in JS/TS)
        node_env = os.getenv("NODE_ENV", "").lower()
        if node_env == "production":
            return Flavour.PROD
        elif node_env == "staging":
            return Flavour.STAGING
        elif node_env == "test":
            return Flavour.TEST
        
        # Default
        return self._default_flavour
    
    def set_default_flavour(self, flavour: Flavour) -> None:
        """Set default flavour.
        
        Args:
            flavour: Default flavour
        """
        self._default_flavour = flavour
    
    def list_capabilities(self) -> list:
        """List registered capabilities.
        
        Returns:
            List of capability names
        """
        return list(self._registry.keys())
    
    def list_flavours(self, capability: str) -> list:
        """List available flavours for capability.
        
        Args:
            capability: Capability name
        
        Returns:
            List of flavours
        """
        if capability not in self._registry:
            return []
        
        return list(self._registry[capability].keys())


# Global registry
_global_flavour_registry = PluginFlavourRegistry()


def register_plugin(
    capability: str,
    plugin_class: Type,
    flavour: Flavour,
) -> None:
    """Register plugin globally.
    
    Args:
        capability: Capability name
        plugin_class: Plugin class
        flavour: Flavour
    """
    _global_flavour_registry.register(capability, plugin_class, flavour)


def get_plugin(
    capability: str,
    flavour: Optional[Flavour] = None,
    **kwargs,
) -> Any:
    """Get plugin from global registry.
    
    Args:
        capability: Capability name
        flavour: Flavour (auto-detect if None)
        **kwargs: Plugin constructor args
    
    Returns:
        Plugin instance
    """
    return _global_flavour_registry.get(capability, flavour, **kwargs)


def set_default_flavour(flavour: Flavour) -> None:
    """Set default flavour globally.
    
    Args:
        flavour: Default flavour
    """
    _global_flavour_registry.set_default_flavour(flavour)
