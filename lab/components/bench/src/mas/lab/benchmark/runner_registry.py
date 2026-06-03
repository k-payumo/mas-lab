"""Runner registry for the mas-lab benchmark engine.

:class:`RunnerRegistry` is the single source of truth for available runners.
Runners are registered either programmatically (built-in ``mas`` runner) or
via Python entry-points so that third-party packages can contribute runners
without modifying mas-lab source.

Entry-point group: ``mas.lab.runners``

Example (in a third-party ``pyproject.toml``)::

    [project.entry-points."mas.lab.runners"]
    langgraph = "mas_lab_langgraph:LangGraphRunner"

Built-in default runner: ``mas`` → :class:`~.runners.mas_runtime.MasRuntimeRunner`.
"""
from __future__ import annotations

import logging
from typing import Dict, Type

from mas.lab.benchmark.runner_protocol import RunnerProtocol

logger = logging.getLogger(__name__)

_ENTRY_POINT_GROUP = "mas.lab.runners"


class RunnerRegistry:
    """Class-level registry of :class:`RunnerProtocol` implementations.

    Usage::

        # Get a runner by id (raises ValueError if not found)
        runner = RunnerRegistry.get("mas")

        # Register a custom runner at runtime
        RunnerRegistry.register("my_runner", MyRunner)

        # List available runners
        print(RunnerRegistry.available())
    """

    _runners: Dict[str, Type[RunnerProtocol]] = {}
    _initialized: bool = False

    @classmethod
    def _ensure_initialized(cls) -> None:
        """Lazy init: register built-in runner + discover entry-points once."""
        if cls._initialized:
            return
        cls._initialized = True

        # 1. Built-in "mas" runner
        try:
            from mas.lab.benchmark.runners.mas_runtime import MasRuntimeRunner
            cls._runners.setdefault("mas", MasRuntimeRunner)
        except ImportError as e:
            logger.warning("Could not register built-in 'mas' runner: %s", e)

        # 2. Entry-point discovery
        try:
            from importlib.metadata import entry_points
            eps = entry_points(group=_ENTRY_POINT_GROUP)
            for ep in eps:
                try:
                    runner_cls = ep.load()
                    cls._runners[ep.name] = runner_cls
                    logger.debug(
                        "Registered runner %r from entry-point %s", ep.name, ep.value
                    )
                except Exception as exc:
                    logger.warning(
                        "Failed to load runner entry-point %r: %s", ep.name, exc
                    )
        except Exception as exc:
            logger.debug("Entry-point discovery failed (non-fatal): %s", exc)

    @classmethod
    def register(cls, runner_id: str, runner_cls: Type[RunnerProtocol]) -> None:
        """Register *runner_cls* under *runner_id* (overrides existing)."""
        cls._runners[runner_id] = runner_cls
        logger.debug("Registered runner %r = %s", runner_id, runner_cls.__name__)

    @classmethod
    def get(cls, runner_id: str) -> RunnerProtocol:
        """Return an instance of the runner registered as *runner_id*.

        Raises
        ------
        ValueError
            When *runner_id* is not registered.
        """
        cls._ensure_initialized()
        runner_cls = cls._runners.get(runner_id)
        if runner_cls is None:
            available = cls.available()
            raise ValueError(
                f"Runner {runner_id!r} is not registered.  "
                f"Available: {available}. "
                f"Install the corresponding package or add an entry-point "
                f"to the '{_ENTRY_POINT_GROUP}' group."
            )
        return runner_cls()

    @classmethod
    def available(cls) -> list:
        """Return the list of registered runner ids."""
        cls._ensure_initialized()
        return sorted(cls._runners.keys())

    @classmethod
    def reset(cls) -> None:
        """Clear registry and reset initialization flag (for testing)."""
        cls._runners.clear()
        cls._initialized = False
