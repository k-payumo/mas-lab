"""MAS Framework runner — default ``"mas"`` runner for mas-lab benchmark.

Wraps :class:`~mas.runtime.runtime.MasRuntime` and encapsulates the logic
that was previously scattered across the ``_do_mas_run()`` closure in
``cli_benchmark.py``.

Responsibilities
----------------
* Build and configure the :class:`MasRuntime` instance from (config, spec_path,
  flavour, output_dir).
* Register emulation plugins (resource emulation, fault injection) provided by
  the benchmark harness.
* Inject per-item memory seeds into agent memory backends.
* Execute single-turn or multi-turn conversations.
* Return a typed :class:`~mas.lab.benchmark.runner_protocol.RunResult` with
  the full list of :class:`~mas.runtime.run_artifact.RunArtifact` items
  produced by the run.

Artifacts produced
------------------
``events``
    ``output_dir/traces/events.jsonl`` — the live OTEL event stream.
    Always present (even if empty when ``MAS_NO_LOG=1``).
``sys_stats``
    ``output_dir/traces/stats-<agent_id>.json`` — per-agent stats snapshot.
    Written by :meth:`AgentRuntime.handle_task()` when stats are enabled.
    One artifact per entry agent; multi-agent systems may produce several.
"""
from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from mas.lab.runners.protocol import ApplicationRunnerProtocol, RunResult

RunnerProtocol = ApplicationRunnerProtocol
from mas.runtime.run_artifact import RunArtifact

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# MasRuntimeRunner
# ---------------------------------------------------------------------------

class MasRuntimeRunner(RunnerProtocol):
    """Default runner wrapping :class:`mas.runtime.runtime.MasRuntime`.

    This runner supports all MAS Framework contracts natively (budget,
    guardrail, circuit-breaker, session, memory, tool, stats).
    """

    runner_id: str = "mas"

    # -- RunnerProtocol interface ---------------------------------------------

    def run(
        self,
        prompt: str,
        *,
        config:           Dict[str, Any],
        spec_path:        Path,
        flavour:          Any,                               # FlavourManifest | None
        output_dir:       Path,
        turns:            Optional[List[Dict[str, Any]]] = None,
        session_id:       Optional[str]                  = None,
        memory_seeds:     Optional[List[Dict[str, Any]]] = None,
        run_seed:         int                            = 0,
        emulation_plugins: Optional[List]               = None,
        **kwargs:         Any,
    ) -> RunResult:
        """Execute one agent prompt via MasRuntime and return a RunResult.

        Parameters
        ----------
        emulation_plugins:
            List of ``(plugin_instance, name, priority)`` tuples, resolved
            from the experiment's EmulationSpec by the benchmark harness.
            Each plugin is registered on every agent before execution.
        run_seed:
            Integer seed for stochastic reproducibility (maps to
            ``MasRuntime.run_seed``).
        """
        from mas.runtime.runtime import MasRuntime

        # Write overlay params sidecar so tool modules that load scene fixtures
        # at import time can find the per-scenario params.
        self._write_params_sidecar(config, spec_path)

        rt = MasRuntime(
            config,
            str(spec_path),
            flavour=flavour,
            run_output_dir=str(output_dir),
            run_seed=run_seed,
        )

        # Register emulation plugins (resource emulation, fault injection)
        if emulation_plugins:
            for _ep, _ename, _epri in emulation_plugins:
                for _agent in rt.agents.values():
                    _agent.register_plugin(_ep, name=_ename, priority=_epri)
            self._reset_emulation_plugins(emulation_plugins)

        # Inject per-item memory seeds
        if memory_seeds:
            self._inject_memory_seeds(rt, memory_seeds)

        # Execute
        try:
            if turns:
                result_dict = self._run_multi_turn(rt, prompt, turns)
            elif session_id:
                result_dict = rt.run(prompt=prompt, session_id=session_id)
            else:
                result_dict = rt.run(prompt=prompt)
        except Exception as exc:
            return RunResult(
                content="",
                status="error",
                error=str(exc),
                artifacts=self._collect_artifacts(output_dir, rt),
                metadata={"run_seed": run_seed},
            )

        content = result_dict.get("content", str(result_dict))
        status: Literal["ok", "error"] = (
            "error" if result_dict.get("status") == "error" else "ok"
        )
        error = content if status == "error" else None

        return RunResult(
            content=content,
            status=status,
            error=error,
            artifacts=self._collect_artifacts(output_dir, rt),
            metadata={
                "usage":    result_dict.get("usage", {}),
                "run_seed": run_seed,
                "agent_id": result_dict.get("agent_id", ""),
            },
        )

    def supports_contract(self, contract_id: str) -> bool:
        """MAS Framework natively supports all standard contracts."""
        return contract_id in {
            "budget", "guardrail", "circuit_breaker",
            "session", "memory", "tool", "stats",
        }

    def get_supported_contracts(self) -> List[str]:
        return [
            "budget", "guardrail", "circuit_breaker",
            "session", "memory", "tool", "stats",
        ]

    # -- Helpers (private) ----------------------------------------------------

    @staticmethod
    def _write_params_sidecar(config: Dict[str, Any], spec_path: Path) -> None:
        """Write per-scenario params as a YAML sidecar for tool modules.

        Tool modules that load scene fixtures at import time (e.g. SRE-triage
        tools that read ``artifacts/scene.yaml``) need this sidecar to exist
        before the MasRuntime is instantiated.
        """
        params = config.get("params") or {}
        if not params:
            return
        try:
            import yaml as _yaml
            sidecar_dir = spec_path.parent / "artifacts"
            sidecar_dir.mkdir(parents=True, exist_ok=True)
            sidecar_path = sidecar_dir / "scene.yaml"
            with open(sidecar_path, "w", encoding="utf-8") as fh:
                _yaml.safe_dump(params, fh, default_flow_style=False, allow_unicode=True)
        except Exception as exc:
            logger.debug("Could not write params sidecar: %s", exc)

    @staticmethod
    def _reset_emulation_plugins(emulation_plugins: List) -> None:
        """Reset per-run ephemeral state (counters, in-memory stores)."""
        try:
            from mas.lab.emulation_resolver import reset_emulation_plugins
            reset_emulation_plugins(emulation_plugins)
        except ImportError:
            pass

    @staticmethod
    def _inject_memory_seeds(rt: Any, seeds: List[Dict[str, Any]]) -> None:
        """Inject per-item memory seeds into each targeted agent's backend."""
        for seed in seeds:
            content = seed.get("content", "")
            source = seed.get("source", "seed")
            metadata = seed.get("metadata")
            target_agent_id = seed.get("target_agent")
            if not content:
                continue

            agents_to_seed = (
                {target_agent_id: rt.agents[target_agent_id]}
                if target_agent_id and target_agent_id in rt.agents
                else rt.agents
            )
            for agent_id, agent in agents_to_seed.items():
                try:
                    backend = agent.memory_provider
                except RuntimeError:
                    continue
                if not hasattr(backend, "index_document"):
                    continue
                try:
                    backend.index_document(source=source, content=content, metadata=metadata)
                except Exception as exc:
                    logger.error(
                        "memory_seeds: agent=%s source=%s failed: %s", agent_id, source, exc
                    )

    @staticmethod
    def _run_multi_turn(rt: Any, initial_prompt: str, turns: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Execute a multi-turn conversation, returning the last turn's result."""
        session = str(uuid.uuid4())
        last_result = rt.run(prompt=initial_prompt, session_id=session)
        for turn in turns:
            content = turn.get("content", "")
            if content:
                last_result = rt.run(prompt=content, session_id=session)
        return last_result

    @staticmethod
    def _collect_artifacts(output_dir: Path, rt: Any) -> List[RunArtifact]:
        """Enumerate artifacts written to *output_dir* during this run.

        Two kinds are always attempted:
        * ``events``    — ``traces/events.jsonl``
        * ``sys_stats`` — ``traces/stats-<agent_id>.json`` (one per entry agent)
        """
        from mas.runtime.run_artifact import make_events_artifact, make_stats_artifact

        artifacts: List[RunArtifact] = []

        # events.jsonl — always present (even if empty)
        events_path = output_dir / "traces" / "events.jsonl"
        artifacts.append(RunArtifact(
            kind="events",
            path=events_path if events_path.exists() else None,
            stream=True,
            meta={"output_dir": str(output_dir)},
        ))

        # stats-<agent_id>.json — one per entry agent (written by handle_task)
        traces_dir = output_dir / "traces"
        if traces_dir.exists():
            for stats_file in sorted(traces_dir.glob("stats-*.json")):
                agent_id = stats_file.stem[len("stats-"):]
                artifacts.append(RunArtifact(
                    kind="sys_stats",
                    path=stats_file,
                    stream=True,  # also emitted as sys_stats event in events.jsonl
                    meta={"agent_id": agent_id},
                ))

        return artifacts
