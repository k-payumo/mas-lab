"""Runner protocol for the mas-lab benchmark engine.

A *runner* executes one agent prompt and returns a :class:`RunResult` that
captures the agent's output, execution status, and all file/stream artifacts
produced during the run.

The default runner (``"mas"``) wraps :class:`MasRuntime` — the full MAS
Framework stack.  Alternative runners (``"langgraph"``, ``"crewai"``, …) are
registered via Python entry-points and discovered by :class:`RunnerRegistry`.

Quick usage::

    from mas.lab.benchmark.runner_protocol import RunResult, RunnerProtocol
    from mas.lab.benchmark.runner_registry import RunnerRegistry

    runner = RunnerRegistry.get("mas")
    result = runner.run(
        prompt,
        config=config,
        spec_path=spec_path,
        flavour=flavour_manifest,
        output_dir=run_output_dir,
    )
    print(result.content)
    for a in result.artifacts:
        print(a.kind, a.path)
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from mas.runtime.run_artifact import RunArtifact


# ---------------------------------------------------------------------------
# RunResult
# ---------------------------------------------------------------------------

@dataclass
class RunResult:
    """Typed return value from :meth:`RunnerProtocol.run`.

    Parameters
    ----------
    content:
        Final text output from the agent (or last assistant message for
        multi-turn scenarios).
    status:
        ``"ok"`` on success, ``"error"`` on any failure.
    error:
        Error message when ``status == "error"``; ``None`` otherwise.
    artifacts:
        All file and stream artifacts produced during the run.  Two
        artifacts are always present for the ``mas`` runner:

        * ``kind="events"``    — ``traces/events.jsonl`` (stream + file)
        * ``kind="sys_stats"`` — ``traces/stats-<agent_id>.json`` (file)
          + embedded ``sys_stats`` event in the events stream.

        Third-party runners may add framework-specific artifact kinds.
    metadata:
        Arbitrary key/value pairs — token usage, model name, timing, …
    """

    content:   str
    status:    Literal["ok", "error"] = "ok"
    error:     Optional[str]          = None
    artifacts: List[RunArtifact]      = field(default_factory=list)
    metadata:  Dict[str, Any]         = field(default_factory=dict)

    # -- Convenience accessors ------------------------------------------------

    @property
    def events_path(self) -> Optional[Path]:
        """Shortcut: path to ``events.jsonl``, or None if not produced."""
        for a in self.artifacts:
            if a.kind == "events" and a.path:
                return a.path
        return None

    @property
    def stats_paths(self) -> List[Path]:
        """Paths to all ``sys_stats`` JSON files produced (one per agent)."""
        return [a.path for a in self.artifacts if a.kind == "sys_stats" and a.path]

    def artifact(self, kind: str) -> Optional[RunArtifact]:
        """Return the first artifact of *kind*, or None."""
        for a in self.artifacts:
            if a.kind == kind:
                return a
        return None


# ---------------------------------------------------------------------------
# RunnerProtocol (ABC)
# ---------------------------------------------------------------------------

class RunnerProtocol(ABC):
    """Abstract interface every runner must implement.

    Runners are thin adapters — each one converts (prompt, config, output_dir)
    into a :class:`RunResult`.  All complexity (caching, multi-turn, emulation)
    lives in the benchmark harness or in the runner implementation, not in this
    protocol.

    Runner registration
    -------------------
    Runners are discovered at import time via Python entry-points::

        # pyproject.toml
        [project.entry-points."mas.lab.runners"]
        langgraph = "mas_lab_langgraph:LangGraphRunner"

    The built-in ``mas`` runner is registered directly by
    :mod:`mas.lab.benchmark.runner_registry`.
    """

    #: Short identifier used in experiment YAML (``execution.runner: mas``).
    runner_id: str

    # -- Abstract API ----------------------------------------------------------

    @abstractmethod
    def run(
        self,
        prompt: str,
        *,
        config:         Dict[str, Any],
        spec_path:      Path,
        flavour:        Any,            # FlavourManifest | None
        output_dir:     Path,
        turns:          Optional[List[Dict[str, Any]]] = None,
        session_id:     Optional[str]   = None,
        memory_seeds:   Optional[List[Dict[str, Any]]] = None,
        **kwargs:       Any,            # runner-specific parameters
    ) -> RunResult:
        """Execute one agent prompt and return a :class:`RunResult`.

        The runner MUST write ``output_dir/traces/events.jsonl`` (or leave it
        absent if the framework produces no OTEL-compatible trace).  It SHOULD
        write ``output_dir/traces/stats-<agent_id>.json`` when statistics are
        available.

        Parameters
        ----------
        prompt:
            The user prompt to send to the agent.
        config:
            Loaded agent/MAS configuration dict (from manifest YAML).
        spec_path:
            Path to the manifest YAML file — used to resolve relative paths
            inside the config.
        flavour:
            :class:`~mas.runtime.manifest.FlavourManifest` instance (or None).
            Carries model endpoint, API key, plugin overrides, …
        output_dir:
            Directory where the runner MUST write its artifacts.
            ``output_dir/traces/events.jsonl`` is the canonical trace path.
        turns:
            Multi-turn conversation history for continuation scenarios.
        session_id:
            Persistent session identifier (for session-aware memory plugins).
        memory_seeds:
            Per-item memory seeds to pre-load before execution.
        **kwargs:
            Runner-specific parameters (e.g. ``emulation_plugins``,
            ``run_seed`` for :class:`MasRuntimeRunner`).
        """
        ...

    @abstractmethod
    def supports_contract(self, contract_id: str) -> bool:
        """Return True if this runner natively supports *contract_id*.

        Standard contract IDs: ``"budget"``, ``"guardrail"``,
        ``"circuit_breaker"``, ``"session"``, ``"memory"``, ``"tool"``,
        ``"stats"``.
        """
        ...

    def get_supported_contracts(self) -> List[str]:
        """Return all contract IDs this runner can enforce."""
        return []
