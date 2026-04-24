"""
Factory for creating Design Pattern instances.

All design patterns are implemented as plugins. This factory provides
a simple way to instantiate them by name from manifests and configs.
"""
import logging
import threading
from typing import Dict, Type

from .dp_contract import DesignPatternContract

_log = logging.getLogger(__name__)


def _build_default_registry() -> Dict[str, Type[DesignPatternContract]]:
    """Lazily import DP classes from the standard library to avoid circular imports."""
    from mas.library.standard.plugins.design_patterns.dp_cot import ChainOfThoughtDP
    from mas.library.standard.plugins.design_patterns.dp_cot_native import CoTNativeDP
    from mas.library.standard.plugins.design_patterns.dp_react import ReactDP
    from mas.library.standard.plugins.design_patterns.dp_plan_execute import PlanExecuteDP
    from mas.library.standard.plugins.design_patterns.dp_tree_of_thoughts import TreeOfThoughtsDP
    from mas.library.standard.plugins.design_patterns.dp_accumulator import AccumulatorDP
    from mas.library.standard.plugins.design_patterns.dp_verifier import VerifierDP
    from mas.library.standard.plugins.design_patterns.dp_society_of_thought import SocietyOfThoughtDP
    from mas.library.standard.plugins.design_patterns.dp_introspection import IntrospectionDP

    return {
        "cot": ChainOfThoughtDP,
        "chain_of_thought": ChainOfThoughtDP,
        "cot_native": CoTNativeDP,
        "react": ReactDP,
        "plan_execute": PlanExecuteDP,
        "tot": TreeOfThoughtsDP,
        "tree_of_thoughts": TreeOfThoughtsDP,
        "verifier": VerifierDP,
        "society_of_thought": SocietyOfThoughtDP,
        "sot": SocietyOfThoughtDP,
        "debate": SocietyOfThoughtDP,
        "planner": ReactDP,
        "reactor": ReactDP,
        "critic": ChainOfThoughtDP,
        "analyst": ReactDP,
        "specialist": ReactDP,
        "accumulator": AccumulatorDP,
        "accumulate": AccumulatorDP,
        "collector": AccumulatorDP,
        "introspection": IntrospectionDP,
        "introspect": IntrospectionDP,
        "self_diagnose": IntrospectionDP,
    }


class DPFactory:
    """Factory for instantiating Design Patterns from configuration."""
    
    _lock = threading.Lock()
    _REGISTRY: Dict[str, Type[DesignPatternContract]] = {}
    _initialized = False

    @classmethod
    def _ensure_initialized(cls) -> None:
        if not cls._initialized:
            with cls._lock:
                if not cls._initialized:
                    cls._REGISTRY.update(_build_default_registry())
                    cls._initialized = True

    @classmethod
    def register(cls, name: str, dp_cls: Type[DesignPatternContract]) -> None:
        """Register a new design pattern under *name*.

        Runs a static liveness analysis on the DP's declared phase machine
        (if any) and logs a WARNING when FINALIZE is not reachable from some
        live phase — indicating a potential non-terminating loop.
        """
        cls._ensure_initialized()
        with cls._lock:
            cls._REGISTRY[name] = dp_cls
        cls._check_phase_liveness(name, dp_cls)

    @classmethod
    def _check_phase_liveness(cls, name: str, dp_cls: Type[DesignPatternContract]) -> None:
        """Static liveness check: verify FINALIZE is reachable from all live phases.

        Attempts to instantiate the DP with no constructor arguments (best-effort).
        Falls back to the built-in catalogue by dp_id class attribute.
        Silently skips if the DP has no declared phase machine.
        """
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
        import logging
        _log = logging.getLogger(__name__)
        for ep in entry_points(group="mas.runtime.design_patterns"):
            try:
                cls.register(ep.name, ep.load())
                _log.debug("DPFactory: registered '%s' from entry_point", ep.name)
            except Exception as exc:
                _log.warning("DPFactory: failed to load entry_point '%s': %s", ep.name, exc)

    @classmethod
    def register_from_path(cls, plugin_path, name: str) -> None:
        """Load a DesignPatternContract subclass from an external Python file and register it.

        This enables user-developed plugins to be loaded at runtime without modifying
        agent-runtime's built-in registry. The file must define exactly one non-abstract
        subclass of DesignPatternContract.

        WARNING: External plugins are not production-tested by agent-runtime.
        Use at your own risk.

        Args:
            plugin_path: Path to the .py file containing the plugin class.
            name: Registry key to use (must match design_pattern.type in agent.yaml).

        Raises:
            FileNotFoundError: If plugin_path does not exist.
            ValueError: If no DesignPatternContract subclass is found in the file.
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
                and issubclass(obj, DesignPatternContract)
                and obj is not DesignPatternContract
            ):
                found = obj
                break

        if found is None:
            raise ValueError(
                f"No DesignPatternContract subclass found in {path}. "
                f"Ensure the file defines a class that inherits from DesignPatternContract."
            )

        cls._REGISTRY[name] = found

    @classmethod
    def create(cls, name: str, **kwargs) -> DesignPatternContract:
        """Create a DP instance by name, URN, or shortcut.

        Resolution order:
            1. Plugin URN registry (``mas.dp.react``, shortcut ``react``, role alias ``analyst``)
            2. Legacy ``_REGISTRY`` dict (hard-coded backward-compat mappings)

        Args:
            name: The pattern identifier — URN (``mas.dp.react``), shortcut
                (``react``), or role alias (``analyst``).
            **kwargs: Configuration arguments for the DP constructor.

        Returns:
            An instantiated DesignPatternContract.

        Raises:
            ValueError: If the pattern name is unknown in both registries.
        """
        # 1. Try the URN registry first
        try:
            from mas.runtime.registry import get_registry
            variant_info = get_registry().resolve(name)
            if variant_info is not None:
                dp_cls = variant_info.load_class()
                return dp_cls(**kwargs)
        except Exception as exc:
            _log.debug("URN registry lookup for '%s' failed: %s", name, exc)

        # 2. Fall back to legacy registry
        cls._ensure_initialized()
        key = name.lower()
        if key not in cls._REGISTRY:
            valid = list(cls._REGISTRY.keys())
            raise ValueError(f"Unknown design pattern '{name}'. Valid patterns: {valid}")

        dp_cls = cls._REGISTRY[key]
        return dp_cls(**kwargs)

    @classmethod
    def get_default(cls) -> DesignPatternContract:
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
