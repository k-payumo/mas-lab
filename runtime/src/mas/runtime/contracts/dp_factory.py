"""
Factory for creating Design Pattern instances.

All design patterns are implemented as plugins. This factory provides
a simple way to instantiate them by name from manifests and configs.

MIGRATION NOTE: This factory now delegates to the centralized plugin
registry at mas.runtime.registry instead of maintaining its own _REGISTRY.
"""
import logging
import threading
from typing import Dict, Optional, Type

from .dp_contract import DPContract

_log = logging.getLogger(__name__)


class DPFactory:
    """Factory for instantiating Design Patterns from configuration.
    
    This factory now uses the centralized plugin registry instead of
    maintaining a separate _REGISTRY. All resolution goes through
    mas.runtime.registry.get_registry().resolve().
    """
    
    _lock = threading.Lock()
    _initialized = False

    @classmethod
    def _ensure_initialized(cls) -> None:
        """Ensure the central registry is initialized."""
        if not cls._initialized:
            with cls._lock:
                if not cls._initialized:
                    # The central registry auto-loads from plugin_registry.yaml
                    from mas.runtime.registry import get_registry
                    get_registry()
                    cls._initialized = True

    @classmethod
    def register(cls, name: str, dp_cls: Type[DPContract]) -> None:
        """Register a new design pattern under *name*.
        
        Delegates to the central registry with URN mas.dp.<name>.
        Runs a static liveness analysis on the DP's declared phase machine.
        """
        cls._ensure_initialized()
        
        # Register in central registry
        from mas.runtime.registry import register_plugin
        urn = f"mas.dp.{name}" if not name.startswith("mas.") else name
        register_plugin(urn, dp_cls, shortcuts=[name])
        
        cls._check_phase_liveness(name, dp_cls)

    @classmethod
    def _check_phase_liveness(cls, name: str, dp_cls: Type[DPContract]) -> None:
        """Static liveness check: verify FINALIZE is reachable from all live phases."""
        from .dp_phase_machine import check_dp_liveness, get_builtin_phase_machine

        # Try to get a disposable instance for get_phase_machine()
        instance = None
        try:
            instance = dp_cls()  # type: ignore[call-arg]
        except Exception:
            # Constructor needs arguments — try built-in catalogue by class dp_id
            dp_id = getattr(dp_cls, "dp_id", None)
            if dp_id:
                pm = get_builtin_phase_machine(str(dp_id))
                if pm is not None:
                    ok, report = pm.check_liveness(), pm.liveness_report()
                    if not ok:
                        _log.warning(
                            "DPFactory.register(%r): LIVENESS FAIL\n%s", name, report
                        )
            return

        if instance is not None:
            ok, report = check_dp_liveness(instance)
            if not ok:
                _log.warning(
                    "DPFactory.register(%r): LIVENESS FAIL\n%s", name, report
                )

    @classmethod
    def discover(cls) -> None:
        """Auto-register design patterns declared via ``entry_points``.

        Third-party packages advertise themselves by adding an entry to the
        ``mas.runtime.design_patterns`` group in their ``pyproject.toml``::

            [project.entry-points."mas.runtime.design_patterns"]
            react_llamaindex = "mas.runtime.plugins.dp_react_llamaindex:ReActLlamaIndexDP"

        Call this once at startup (e.g. inside ``MasRuntime.__init__``) to pick
        up all installed plugins without modifying this file.
        """
        from importlib.metadata import entry_points
        for ep in entry_points(group="mas.runtime.design_patterns"):
            try:
                cls.register(ep.name, ep.load())
                _log.debug("DPFactory: registered '%s' from entry_point", ep.name)
            except Exception as exc:
                _log.warning("DPFactory: failed to load entry_point '%s': %s", ep.name, exc)

    @classmethod
    def register_from_path(cls, plugin_path, name: str) -> None:
        """Load a DPContract subclass from an external Python file and register it.

        This enables user-developed plugins to be loaded at runtime without modifying
        agent-runtime's built-in registry. The file must define exactly one non-abstract
        subclass of DPContract.

        WARNING: External plugins are not production-tested by agent-runtime.
        Use at your own risk.

        Args:
            plugin_path: Path to the .py file containing the plugin class.
            name: Registry key to use (must match design_pattern.type in agent.yaml).

        Raises:
            FileNotFoundError: If plugin_path does not exist.
            ValueError: If no DPContract subclass is found in the file.
        """
        import importlib.util
        import sys
        from pathlib import Path

        path = Path(plugin_path).resolve()
        if not path.exists():
            raise FileNotFoundError(f"External DP plugin not found: {path}")

        module_key = f"_external_dp_{name}"
        spec = importlib.util.spec_from_file_location(module_key, path)
        if spec is None or spec.loader is None:
            raise ImportError(f"Cannot create module spec from {path}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_key] = module
        spec.loader.exec_module(module)  # type: ignore[union-attr]

        found = None
        for attr_name in dir(module):
            obj = getattr(module, attr_name)
            if (
                isinstance(obj, type)
                and issubclass(obj, DPContract)
                and obj is not DPContract
            ):
                found = obj
                break

        if found is None:
            raise ValueError(
                f"No DPContract subclass found in {path}. "
                f"Ensure the file defines a class that inherits from DPContract."
            )

        # Register in central registry
        cls.register(name, found)

    @classmethod
    def create(cls, name: str, **kwargs) -> DPContract:
        """Create a DP instance by name, URN, or shortcut.

        Resolution uses the centralized registry with type-based lookup.
        Automatically maps manifest schema to registry:
            spec.design_pattern.type="react" → resolve_by_type("dp", "react")

        Args:
            name: The pattern identifier — URN (``mas.dp.react``), shortcut
                (``react``), or role alias (``analyst``).
            **kwargs: Configuration arguments for the DP constructor.

        Returns:
            An instantiated DPContract.

        Raises:
            ValueError: If the pattern name is unknown.
        """
        cls._ensure_initialized()
        
        from mas.runtime.registry import get_registry
        registry = get_registry()
        
        # Try type-based resolution first (matches manifest structure)
        variant_info = registry.resolve_by_type("dp", name)
        
        # Fallback to generic resolution (handles URNs, shortcuts, role aliases)
        if variant_info is None:
            variant_info = registry.resolve(name)
        
        if variant_info is None:
            # Get available DPs for error message
            dp_plugins = registry.get_by_category("dp")
            available = [entry.urn for entry in dp_plugins]
            shortcuts = list(registry.all_shortcuts().keys())
            raise ValueError(
                f"Unknown design pattern '{name}'. "
                f"Available URNs: {available[:5]}... "
                f"Shortcuts: {shortcuts[:10]}..."
            )
        
        try:
            dp_cls = variant_info.load_class()
            return dp_cls(**kwargs)
        except Exception as exc:
            _log.error("Failed to instantiate DP '%s': %s", name, exc)
            raise

    @classmethod
    def get_default(cls) -> DPContract:
        """Return the default safe pattern (React)."""
        return cls.create("react", max_steps=10)


# -----------------------------------------------------------------------
# Optional built-in registration of the LlamaIndex variant.
# Third-party DPs are registered by calling DPFactory.discover() at startup
# (MasRuntime.__init__ does this automatically).
# -----------------------------------------------------------------------
try:
    from ..plugins.dp_react_llamaindex import ReActLlamaIndexDP as _ReActLlamaIndexDP  # noqa: E402
    DPFactory.register("react_llamaindex", _ReActLlamaIndexDP)
except ImportError:
    pass  # optional dependency not installed
