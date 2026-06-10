#!/usr/bin/env python3
"""
Benchmark CLI - Run agent evaluations from declarative configs.

Usage:
    mas-lab benchmark run <experiment.yaml>              # New run
    mas-lab benchmark run <experiment.yaml> --resume     # Resume last interrupted
    mas-lab benchmark run <experiment.yaml> --benchmark-id XXX --resume
    mas-lab benchmark list                               # List all runs
    mas-lab benchmark show <benchmark_id>                # Show run details (info)
    mas-lab benchmark show last                          # Show last run
    mas-lab benchmark show last plots                    # Last run's plot paths
    mas-lab benchmark show <benchmark_id> plots          # List plot file paths
    mas-lab benchmark show <benchmark_id> events-trace # List event trace paths
    mas-lab benchmark show <benchmark_id> otel-traces    # List OTel trace paths
    
Example:
    mas-lab benchmark run evaluations/design-patterns-eval/experiment.yaml
"""

import os
import sys
import asyncio
import logging
import time
from pathlib import Path
from typing import Callable, Dict, Any, List, Optional

from dotenv import load_dotenv, find_dotenv

from mas.lab.benchmark import ResultStorage
from mas.lab.benchmark.experiment import ExperimentConfig
from mas.lab.benchmark.scheduler import BenchmarkScheduler
from mas.lab.benchmark.run_manager import BenchmarkRunManager, count_cached_runs
from mas.lab.benchmark.metadata import BenchmarkMetadata, BenchmarkState, BenchmarkStatus, ScenarioResult, ScenarioState
from mas.lab.benchmark.state import EnhancedBenchmarkState
from mas.lab.benchmark.lock import BenchmarkLock
from mas.lab.benchmark.progress import ProgressTracker
from mas.lab.utils.output_formatter import format_table


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def _resolve_run_manager_dir(explicit: Optional[Path]) -> Optional[Path]:
    """Resolve the benchmark runs root directory.

    Priority:

    1. Explicit ``--output-dir`` argument — use as-is.
    2. ``lab.output_dir`` from the nearest ``lab-config.yaml`` found by
       walking up from the current working directory.
    3. ``None`` → ``BenchmarkRunManager`` falls back to its own default
       (``~/.mas-lab/benchmarks``).
    """
    if explicit is not None:
        return explicit
    for _d in [Path.cwd().resolve(), *Path.cwd().resolve().parents]:
        _cfg = _d / "lab-config.yaml"
        if _cfg.exists():
            try:
                import yaml as _yaml
                _raw = _yaml.safe_load(_cfg.read_text())
                _out = _raw.get("lab", {}).get("output_dir", "output")
                return (_d / _out).resolve()
            except Exception:
                pass
            break
    return None


async def execute_scenario(scenario: Dict[str, Any]) -> Dict[str, Any]:
    """Execute a single scenario.
    
    Args:
        scenario: Scenario specification with scenario name, flavour, dataset item
        
    Returns:
        Scenario result
    """
    from mas.runtime.assembly.builder import AgentBuilder
    import time
    
    scenario_key = scenario["scenario"]
    flavour = scenario["flavour"]
    item = scenario["dataset_item"]  # DatasetItem object
    run_id = scenario["run_id"]
    base_manifest = scenario["base_manifest"]
    overlay_manifest = scenario["overlay_manifest"]
    
    logger.info(f"Executing scenario: {scenario_key}/{flavour}/{item.id}/run{run_id}")
    
    try:
        # Build agent with base + overlay
        from mas.runtime.overlay import apply_overlay_path
        import yaml
        import tempfile
        
        if overlay_manifest:
            # Merge base + overlay
            merged = apply_overlay_path(base_manifest, overlay_manifest)

            # Save to temp file and clean up even on error
            with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as tmp:
                yaml.dump(merged, tmp)
                tmp_path = tmp.name

            try:
                builder = AgentBuilder.from_manifest(tmp_path)
            finally:
                os.unlink(tmp_path)
        else:
            builder = AgentBuilder.from_manifest(base_manifest)

        agent = builder.build()

        # Execute task
        start_time = time.time()
        # Pass session_id if available in item metadata (e.g. LoCoMo conversation_id)
        # so that session-aware plugins (FileSessionStore) load the right context.
        _task_session_id = item.metadata.get("session_id") or item.metadata.get("conversation_id")
        _task = {
            "prompt": item.prompt,  # Use attribute, not subscript
            "task_id": f"{scenario_key}_{item.id}_run{run_id}",
        }
        if _task_session_id:
            _task["session_id"] = _task_session_id
        result = agent.handle_task(_task)
        latency_ms = (time.time() - start_time) * 1000
        
        # Extract response — prefer "content" (AgentRuntime key), fall back to "response"
        agent_status = result.get("status", "ok")
        response = result.get("content", result.get("response", ""))
        success = (agent_status == "ok") and bool(response and response.strip())
        
        # Extract token usage (separate input/output if available)
        usage = result.get("usage", {})
        tokens_total = usage.get("total_tokens", 0)
        tokens_input = usage.get("prompt_tokens", 0)
        tokens_output = usage.get("completion_tokens", 0)
        
        return {
            "scenario_id": f"{scenario_key}_{flavour}_{item.id}_run{run_id}",
            "scenario": scenario_key,
            "flavour": flavour, 
            "item_id": item.id,
            "run_id": run_id,
            "success": success,
            "latency_ms": latency_ms,
            "response": response[:500],  # Truncate for storage
            "tokens": tokens_total,
            "tokens_input": tokens_input,
            "tokens_output": tokens_output
        }
    except Exception as e:
        logger.error(f"Scenario failed: {scenario_key}/{item.id}/run{run_id}: {e}")
        return {
            "scenario_id": f"{scenario_key}_{flavour}_{item.id}_run{run_id}",
            "scenario": scenario_key,
            "flavour": flavour,
            "item_id": item.id,
            "run_id": run_id,
            "success": False,
            "latency_ms": 0,
            "error": str(e)
        }


async def process_results(experiment: ExperimentConfig) -> Dict[str, Any]:
    """Process and consolidate results.
    
    Args:
        experiment: Experiment configuration
        
    Returns:
        Processing result
    """
    logger.info("Processing results...")
    
    # TODO: Consolidate to DataFrame, compute statistics
    
    await asyncio.sleep(0.1)
    
    return {"status": "completed", "rows": 100}


async def generate_plot(plot_spec: Any, experiment: ExperimentConfig) -> Path:
    """Generate a plot.
    
    Args:
        plot_spec: Plot specification
        experiment: Experiment configuration
        
    Returns:
        Path to generated plot
    """
    logger.info(f"Generating plot: {plot_spec.name}")
    
    # TODO: Generate actual plot
    
    await asyncio.sleep(0.1)
    
    plot_path = experiment.output_dir / "plots" / f"{plot_spec.name}.svg"
    return plot_path

def _build_scenario_executor(
    state: "EnhancedBenchmarkState",
    metadata: "BenchmarkMetadata",
    run_dir: Path,
    run_manager: "BenchmarkRunManager",
    progress_tracker: "ProgressTracker",
    current_pid: int,
) -> Callable:
    """Build the async scenario executor closure capturing shared benchmark run state.

    Extracts the duplicated inline closure that was copy-pasted verbatim in both
    ``run_benchmark`` and ``resume_benchmark``.
    """
    async def scenario_executor(scenario: Dict[str, Any]) -> Dict[str, Any]:
        scenario_id = scenario.get("scenario_id", "unknown")

        # Mark scenario as started with PID
        state.mark_started(scenario_id, current_pid)

        result = await execute_scenario(scenario)

        # Update progress tracker
        tokens = {
            "input": result.get("tokens_input", 0),
            "output": result.get("tokens_output", 0),
            "total": result.get("tokens", 0),
        }
        progress_tracker.complete_scenario(
            scenario_id=result.get("scenario_id", "unknown"),
            success=result.get("success", False),
            tokens=tokens,
        )

        # Update state
        success = result.get("success", False)
        scenario_result = ScenarioResult(
            scenario_id=result.get("scenario_id", "unknown"),
            state=ScenarioState.COMPLETED if success else ScenarioState.FAILED,
            success=success,
            score=result.get("score"),
            tokens_input=result.get("tokens_input", 0),
            tokens_output=result.get("tokens_output", 0),
            tokens_total=result.get("tokens", 0),
            duration_seconds=result.get("latency_ms", 0) / 1000.0,
            error=result.get("error"),
            result=result,
        )
        state.mark_completed(result.get("scenario_id", "unknown"), scenario_result)

        # Update metadata
        metadata.update_progress(
            completed=state.completed_count,
            failed=state.failed_count,
            tokens_input=result.get("tokens_input", 0),
            tokens_output=result.get("tokens_output", 0),
        )

        # Persist state/metadata periodically
        if state.completed_count % 10 == 0:
            run_manager.save_state(run_dir, state)
            run_manager.save_metadata(run_dir, metadata)

        return result

    return scenario_executor


async def resume_benchmark(
    run_manager: BenchmarkRunManager,
    experiment_yaml: Path,
    benchmark_id: Optional[str],
    progress: bool,
    force_lock: bool = False,
) -> bool:
    """Resume an interrupted benchmark.
    
    Args:
        run_manager: Run manager instance
        experiment_yaml: Path to experiment YAML (for validation)
        benchmark_id: Specific benchmark ID to resume (None = last)
        progress: Whether to show progress bar
        force_lock: Force break existing lock
        
    Returns:
        True if successful
    """
    # Find run to resume
    if benchmark_id:
        result = run_manager.get_run(benchmark_id)
        if not result:
            logger.error(f"Benchmark run not found: {benchmark_id}")
            return False
        metadata, run_dir = result
    else:
        result = run_manager.find_resumable_run()
        if not result:
            logger.error("No resumable benchmark runs found")
            logger.info("Tip: Use 'mas-lab benchmark list' to see all runs")
            return False
        metadata, state, run_dir = result
    
    logger.info(f"Resuming benchmark: {metadata.short_id}")
    logger.info(f"  Experiment: {metadata.experiment_name}")
    logger.info(f"  Progress: {metadata.completed_scenarios}/{metadata.total_scenarios} scenarios")

    # Update last-run pointer so `show last` reflects the resumed run too
    run_manager.record_last_run(metadata, run_dir)
    
    # Load state (auto-detects stale scenarios)
    state = run_manager.load_state(run_dir)
    if not state:
        logger.error("Failed to load benchmark state")
        return False
    
    # Log stale detection results
    stale = state.stale_scenarios
    if stale:
        logger.info(f"  Detected {len(stale)} stale scenarios (dead processes) → will retry")
    
    if state.pending_count == 0:
        logger.info("All scenarios already completed")
        return True
    
    logger.info(f"Resuming {state.pending_count} pending scenarios (stale={len(stale)}, todo={len(state.todo_scenarios)})")
    
    # Load experiment config (use original path from metadata)
    original_yaml = Path(metadata.experiment_yaml_path)
    if not original_yaml.exists():
        logger.warning(f"Original experiment YAML not found: {original_yaml}")
        logger.info(f"Using provided YAML: {experiment_yaml}")
        original_yaml = experiment_yaml
    
    experiment = ExperimentConfig.from_yaml(original_yaml)
    
    # Generate all scenarios and filter pending
    all_scenarios = experiment.generate_scenarios()
    pending_scenarios = [s for s in all_scenarios if not state.is_completed(s.get("scenario_id", f"{s['scenario']}_{s['flavour']}_{s['dataset_item'].id}_run{s['run_id']}"))]
    
    logger.info(f"Executing {len(pending_scenarios)} pending scenarios")
    
    # Update status to running
    metadata.status = BenchmarkStatus.RUNNING
    run_manager.save_metadata(run_dir, metadata)
    
    # Acquire lock
    lock = BenchmarkLock(run_dir)
    try:
        lock.acquire(force=force_lock)
    except RuntimeError as e:
        logger.error(str(e))
        return False
    
    # Fast-forward progress tracker past already-completed scenarios
    progress_tracker = ProgressTracker(enabled=progress)
    progress_tracker.start(metadata.total_scenarios)
    for _ in range(state.completed_count):
        progress_tracker.complete_scenario(
            scenario_id="already_completed",
            success=True,
            tokens={"input": 0, "output": 0, "total": 0},
        )

    executor = BenchmarkExecutor(
        run_manager=run_manager,
        experiment=experiment,
        state=state,
        metadata=metadata,
        run_dir=run_dir,
        lock=lock,
        progress_tracker=progress_tracker,
    )
    await executor.run(pending_scenarios)
    
    # Mark as completed
    metadata.mark_completed()
    run_manager.save_metadata(run_dir, metadata)
    
    # Show summary
    progress_tracker.finish(
        output_dir=str(run_dir),
        logs_dir=None,
        jsonl_path=None
    )
    
    logger.info(f"Benchmark completed: {metadata.short_id}")
    logger.info(f"  Results: {run_dir / 'results.csv'}")
    logger.info(f"  Plots: {run_dir / 'plots'}")
    
    return True


def _print_benchmark_summary(df, n_scenarios: int, n_tests: int, n_runs_per_test: int):
    """Print 3-level benchmark statistics: scenario, test, run.
    
    Args:
        df: DataFrame with columns: scenario, item_id, run_id, success, latency_ms, tokens
        n_scenarios: Number of unique scenarios (scenario level)
        n_tests: Number of unique (scenario × item) pairs (test level)
        n_runs_per_test: Number of runs per test (run level)
    """
    import numpy as np
    
    total_runs = len(df)
    total_success = df["success"].sum()
    total_fail = total_runs - total_success
    
    print()
    print("=" * 80)
    print("  BENCHMARK RESULTS")
    print("=" * 80)
    print(f"  {n_scenarios} scenarios × {n_tests // max(n_scenarios, 1)} items × {n_runs_per_test} runs = {total_runs} executions")
    print(f"  Success: {total_success}/{total_runs} ({100*total_success/max(total_runs,1):.0f}%)   Failed: {total_fail}")
    print()
    
    # ── Level 1: Scenario (per variant) ─────────────────────────────────
    print("─" * 80)
    print("  SCENARIO LEVEL")
    print("─" * 80)
    
    scenario_stats = df.groupby("scenario").agg(
        runs=("success", "count"),
        successes=("success", "sum"),
        latency_mean=("latency_ms", "mean"),
        latency_std=("latency_ms", "std"),
        tokens_mean=("tokens", "mean"),
    ).reset_index()
    scenario_stats["success_rate"] = (100 * scenario_stats["successes"] / scenario_stats["runs"])
    scenario_stats = scenario_stats.sort_values("scenario")
    
    # Print header
    print(f"  {'Scenario':<28s} {'Runs':>5s} {'Pass':>5s} {'Rate':>6s} {'Latency (ms)':>14s} {'Tokens':>8s}")
    print(f"  {'─'*28} {'─'*5} {'─'*5} {'─'*6} {'─'*14} {'─'*8}")
    
    for _, row in scenario_stats.iterrows():
        std_str = f"±{row['latency_std']:.0f}" if not np.isnan(row['latency_std']) else ""
        print(
            f"  {row['scenario']:<28s} {int(row['runs']):>5d} {int(row['successes']):>5d}"
            f" {row['success_rate']:>5.0f}%"
            f" {row['latency_mean']:>7.0f} {std_str:>6s}"
            f" {row['tokens_mean']:>8.0f}"
        )
    print()
    
    # ── Level 2: Test (per variant × item) ──────────────────────────────
    print("─" * 80)
    print("  TEST LEVEL (per scenario × item)")
    print("─" * 80)
    
    test_stats = df.groupby(["scenario", "item_id"]).agg(
        runs=("success", "count"),
        successes=("success", "sum"),
        latency_mean=("latency_ms", "mean"),
        latency_std=("latency_ms", "std"),
    ).reset_index()
    test_stats["success_rate"] = (100 * test_stats["successes"] / test_stats["runs"])
    
    # Summary per scenario (how many tests passed vs failed)
    test_stats["all_passed"] = test_stats["successes"] == test_stats["runs"]
    
    test_summary = test_stats.groupby("scenario").agg(
        tests=("item_id", "count"),
        tests_all_pass=("all_passed", "sum"),
        latency_cv=("latency_std", "mean"),  # mean of per-test std = run consistency
    ).reset_index()
    test_summary = test_summary.sort_values("scenario")
    
    print(f"  {'Scenario':<28s} {'Tests':>6s} {'All-pass':>9s} {'Consistency':>12s}")
    print(f"  {'─'*28} {'─'*6} {'─'*9} {'─'*12}")
    
    for _, row in test_summary.iterrows():
        cv_str = f"±{row['latency_cv']:.0f}ms" if not np.isnan(row['latency_cv']) else "n/a"
        print(
            f"  {row['scenario']:<28s} {int(row['tests']):>6d}"
            f" {int(row['tests_all_pass']):>4d}/{int(row['tests']):>d}"
            f" {cv_str:>12s}"
        )
    print()
    
    # ── Level 3: Run (individual executions) ────────────────────────────
    print("─" * 80)
    print("  RUN LEVEL (individual executions)")
    print("─" * 80)
    
    run_stats = df.groupby("run_id").agg(
        count=("success", "count"),
        successes=("success", "sum"),
        latency_mean=("latency_ms", "mean"),
    ).reset_index()
    run_stats["success_rate"] = (100 * run_stats["successes"] / run_stats["count"])
    
    print(f"  {'Run':>5s} {'Executions':>11s} {'Pass':>5s} {'Rate':>6s} {'Avg latency':>12s}")
    print(f"  {'─'*5} {'─'*11} {'─'*5} {'─'*6} {'─'*12}")
    
    for _, row in run_stats.iterrows():
        print(
            f"  {int(row['run_id']):>5d} {int(row['count']):>11d}"
            f" {int(row['successes']):>5d} {row['success_rate']:>5.0f}%"
            f" {row['latency_mean']:>9.0f} ms"
        )
    
    print()
    print("=" * 80)
    print()


class BenchmarkExecutor:
    """Execution harness for a single benchmark run.

    Separates scenario scheduling, locking, and state persistence from the
    orchestration logic in ``run_benchmark`` and ``resume_benchmark``, which
    previously duplicated this ~80-line block verbatim.
    """

    def __init__(
        self,
        run_manager: BenchmarkRunManager,
        experiment: ExperimentConfig,
        state: EnhancedBenchmarkState,
        metadata: BenchmarkMetadata,
        run_dir: Path,
        lock: BenchmarkLock,
        progress_tracker: ProgressTracker,
    ) -> None:
        self.run_manager = run_manager
        self.experiment = experiment
        self.state = state
        self.metadata = metadata
        self.run_dir = run_dir
        self.lock = lock
        self.progress_tracker = progress_tracker

    async def run(self, scenarios: List[Dict[str, Any]]) -> Any:
        """Schedule and execute all scenarios.

        Releases the lock and persists final state in a ``finally`` block,
        regardless of success or failure.
        """
        max_parallel = self.experiment.execution.get("parallel_scenarios", 4)
        scheduler = BenchmarkScheduler(max_parallel_scenarios=max_parallel)
        logger.info(f"Starting execution (max_parallel={max_parallel})")

        async def processor() -> Dict[str, Any]:
            return await process_results(self.experiment)

        async def plot_gen(plot_spec: Any) -> Path:
            return await generate_plot(plot_spec, self.experiment)

        try:
            return await scheduler.run_experiment(
                experiment=self.experiment,
                scenario_executor=_build_scenario_executor(
                    state=self.state,
                    metadata=self.metadata,
                    run_dir=self.run_dir,
                    run_manager=self.run_manager,
                    progress_tracker=self.progress_tracker,
                    current_pid=os.getpid(),
                ),
                processor=processor,
                plot_generator=plot_gen,
                scenarios=scenarios,
            )
        finally:
            self.run_manager.save_state(self.run_dir, self.state)
            self.lock.release()


async def _post_process_results(
    results: Any,
    run_manager: BenchmarkRunManager,
    experiment: ExperimentConfig,
    run_dir: Path,
    metadata: BenchmarkMetadata,
    progress_tracker: ProgressTracker,
    n_scenarios: int,
    n_tests: int,
    n_runs_per_test: int,
) -> bool:
    """Extract scenario data from scheduler results, save CSV, generate plots, mark complete.

    Returns True iff at least one scenario succeeded and all data was written.
    """
    success_count = sum(1 for r in results.values() if r.success)
    total = len(results)

    logger.info("=" * 70)
    logger.info(f"Benchmark completed: {success_count}/{total} tasks successful")
    logger.info("=" * 70)

    failed = [task_id for task_id, r in results.items() if not r.success]
    if failed:
        logger.error(f"Failed tasks: {', '.join(failed)}")
        return False

    # Extract raw scenario outputs from scheduler result objects
    scenario_results = [
        result.output
        for task_id, result in results.items()
        if task_id.startswith("scenario_") and result.success and result.output
    ]

    if not scenario_results:
        logger.error("No successful scenarios — cannot generate statistics or plots")
        return False

    import pandas as pd

    df = pd.DataFrame(scenario_results)
    logger.info(f"Processing {len(df)} scenario results...")

    # Persist raw results
    csv_path = run_dir / "results.csv"
    df.to_csv(csv_path, index=False)
    logger.info(f"Saved results: {csv_path}")

    # Statistics
    _print_benchmark_summary(df, n_scenarios, n_tests, n_runs_per_test)

    # Plots
    plots_dir = run_dir / "plots"
    _generate_plots(df, experiment, plots_dir, logger)

    # Mark completed and show summary
    logs_dir = run_dir / "logs" if (run_dir / "logs").exists() else None
    jsonl_path = f"logs/benchmark_{int(time.time())}.jsonl"

    metadata.mark_completed()
    run_manager.save_metadata(run_dir, metadata)

    progress_tracker.finish(
        output_dir=str(run_dir),
        logs_dir=str(logs_dir) if logs_dir else None,
        jsonl_path=jsonl_path,
    )

    logger.info(f"Benchmark completed: {metadata.short_id}")
    logger.info(f"  Results: {csv_path}")
    logger.info(f"  Plots:   {plots_dir}")
    logger.info(f"  Run dir: {run_dir}")

    return True


# ---------------------------------------------------------------------------
# MAS experiment format support
# ---------------------------------------------------------------------------

def _register_mas_run(
    output_dir: Path,
    experiment_yaml: Path,
    exp,
) -> "BenchmarkMetadata":
    """Create or load a metadata.yaml in *output_dir* for MAS run tracking.

    For MAS experiments the output_dir is fixed per experiment YAML, so the
    same metadata.yaml is reused across all runs (stable benchmark_id).
    """
    import uuid as _uuid
    from datetime import datetime

    metadata_path = output_dir / "metadata.yaml"
    if metadata_path.exists():
        try:
            return BenchmarkMetadata.from_yaml(metadata_path)
        except Exception:
            pass
    metadata = BenchmarkMetadata(
        benchmark_id=str(_uuid.uuid4()),
        timestamp=datetime.now().isoformat(),
        experiment_name=exp.name,
        experiment_description=getattr(exp, "description", ""),
        experiment_yaml_path=str(experiment_yaml.resolve()),
        status=BenchmarkStatus.RUNNING,
        total_scenarios=0,
        started_at=datetime.now().isoformat(),
        run_dir=str(output_dir),
        results_file=str(output_dir / "results.csv"),
        plots_dir=str(output_dir / "plots"),
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    metadata.to_yaml(metadata_path)
    return metadata


# ---------------------------------------------------------------------------
# Execution plan builder
# ---------------------------------------------------------------------------

def _build_execution_plan(
    scenario_ids: list,
    dataset_items: list,
    n_runs: int,
    strategy: str = "coverage",
) -> list:
    """Return an ordered list of ``(scenario_id, item, run_idx)`` triples.

    Args:
        scenario_ids: Ordered list of scenario identifiers to execute.
        dataset_items: Ordered list of dataset item dicts.
        n_runs: Number of repetitions per (scenario × item) pair.
        strategy: Ordering strategy —

            ``coverage`` (default): breadth-first over *rounds*.
            Round *r* executes every (scenario × item) pair with
            ``run_idx == r`` before round *r+1* begins.  If the benchmark
            is interrupted early you still have at least one reading per
            condition, which is more informative than deep coverage of a
            few conditions.

            ``depth``: depth-first over scenarios.  All ``n_runs``
            repetitions for a (scenario × item) pair are completed before
            the next pair starts.  Useful when within-condition variance
            matters more than cross-condition coverage.

    Returns:
        Flat list of ``(scenario_id, item, run_idx)`` tuples in execution
        order.
    """
    if strategy == "depth":
        return [
            (scenario_id, item, run_idx)
            for scenario_id in scenario_ids
            for item in dataset_items
            for run_idx in range(n_runs)
        ]
    # "coverage" (default) — round-robin over run rounds
    return [
        (scenario_id, item, run_idx)
        for run_idx in range(n_runs)
        for scenario_id in scenario_ids
        for item in dataset_items
    ]


# ---------------------------------------------------------------------------
# Content-addressed trace store
# ---------------------------------------------------------------------------
# Traces are stored globally at {data_root}/trace-cache/{run_hash}/ so that
# the *same* MAS execution (same config + prompt + model + run-index) is never
# re-run regardless of which experiment or scenario triggered it.
#
# Design:
#   - The hash is computed from the deterministic inputs: resolved config dict,
#     prompt text, item-id, run-index, model name + api_base (from flavour).
#     Experiment name and scenario label are NOT part of the hash.
#   - MasRuntime writes directly to the global store (run_output_dir = cache entry).
#   - The experiment output dir gets a symlink:
#       {output_dir}/{scenario}/item{N}/r{N}/traces -> {cache}/{hash}/traces
#   - {cache}/{hash}/run.json   — immutable input fingerprint (hash, prompt, model).
#   - {cache}/{hash}/result.json — execution results (status, elapsed_ms, error).
#     Written once after the run completes; preserved on cache hits.
#   - {output_dir}/{scenario}/item{N}/r{N}/run_info.json — benchmark reference
#     context only (experiment, scenario, item position, referenced_at).
#   - {output_dir}/{scenario}/item{N}/r{N}/.run_ref — hash pointer to cache entry.
# ---------------------------------------------------------------------------

def _get_trace_cache_dir(explicit: Optional[Path] = None) -> Path:
    """Global content-addressed trace store.

    Priority: explicit (CLI / YAML) > ``MAS_TRACE_CACHE`` env > ``~/.mas-lab/data/trace-cache``.

    Pass *explicit* = ``cli_value or yaml_value`` to get the full
    ``CLI > YAML > env > default`` chain.
    """
    from mas.lab import paths as _paths
    return _paths.trace_cache(explicit=explicit)


def _extract_flavour_info(flavour: Optional[Any]) -> dict:
    """Return all deterministic (non-secret) FlavourManifest fields for cache keying.

    Captured sections and why each matters for the run outcome:
      llm           — model, api_base, temperature, max_tokens, provider
                      (temperature/max_tokens directly shape LLM output)
      skills        — embed_model, embed_api_base, backend
                      (different embed model → different RAG retrieval)
      tools         — mcp_enabled, allowed
                      (tool availability changes what agents can do)
      mocking       — enabled  (false ↔ real LLM, true ↔ mock → completely different output)
      providers     — multi-provider declarations (model + endpoints, excluding keys)
      plugins       — declarative plugin list from the flavour
      tool_providers— tool-binding configuration
      agent_comm    — protocol, mode, emulation
      prefer_local  — provider-selection hint (affects which model is used)
      config        — free-form deployment config (non-secret URLs, etc.)

    Deliberately excluded:
      api_key_env, embed_api_key_env  — secrets
      _available                      — ProviderSpec cached probe result (runtime state)
      _raw                            — FlavourManifest forward-compat store
      name, description               — organisational, not computational
      telemetry                       — logging backend doesn't affect LLM output
    """
    if flavour is None:
        return {}

    _SECRETS = frozenset({"api_key_env", "embed_api_key_env"})
    _SKIP = frozenset({"_available", "_raw", "name", "description", "telemetry"})

    def _scrub(obj: Any) -> Any:
        import dataclasses as _dc
        if _dc.is_dataclass(obj) and not isinstance(obj, type):
            return {
                f.name: _scrub(getattr(obj, f.name))
                for f in _dc.fields(obj)
                if f.name not in _SECRETS
                and f.name not in _SKIP
                and not f.name.startswith("_")
            }
        if isinstance(obj, dict):
            return {
                k: _scrub(v)
                for k, v in obj.items()
                if k not in _SECRETS
                and k not in _SKIP
                and not str(k).startswith("_")
            }
        if isinstance(obj, (list, tuple)):
            return [_scrub(v) for v in obj]
        return obj

    try:
        import dataclasses as _dc
        # FlavourManifest dataclass (most common path)
        if _dc.is_dataclass(flavour) and not isinstance(flavour, type):
            return _scrub(flavour)
        # Plain dict (used in some tests / legacy callers)
        if isinstance(flavour, dict):
            return _scrub(flavour)
        # Object with .spec attribute (e.g. FlavourSpec wrapper in experiment.py)
        spec = getattr(flavour, "spec", None)
        if spec is not None:
            if _dc.is_dataclass(spec) and not isinstance(spec, type):
                return _scrub(spec)
            if isinstance(spec, dict):
                return _scrub(spec)
        # Last resort: pull llm attributes directly
        llm = getattr(flavour, "llm", None)
        if llm is None:
            return {}
        if _dc.is_dataclass(llm) and not isinstance(llm, type):
            return _scrub(llm)
        if isinstance(llm, dict):
            return {k: v for k, v in llm.items() if k not in _SECRETS}
        return {
            "model": getattr(llm, "model", "") or "",
            "api_base": getattr(llm, "api_base", "") or "",
        }
    except Exception:
        return {}


def _materialize_config(config: dict, base_path: "Path | None") -> dict:
    """Return a fully-materialized copy of *config* with every external file
    reference replaced by its content — the MAS equivalent of a Kustomize /
    Helm rendered manifest.

    Hashing this object (rather than the raw config + a separate file-hash
    map) gives a single, self-contained fingerprint: if any referenced file
    changes, the hash changes automatically, without needing to enumerate
    reference types in advance.

    Transformations applied:
      - ``agents[*]._agent_dir``
            → stripped (machine-local absolute path, not part of behaviour).
      - ``agents[*].spec_tools[*]`` where entry has a ``ref`` key
            → ``{_ref: <original-ref>, _content: <parsed-YAML>}``.
      - ``agents[*].role_instructions_ref``
            → inlined as ``role_instructions`` (raw text); ref key removed.
      - ``agents[*].skills_dir``
            → inlined as ``_skills: {"rel/path.md": text, …}`` (sorted);
              ``skills_dir`` key removed.
      - ``params.incident_fixture``
            → inlined as ``params._incident_fixture`` (parsed YAML);
              ``incident_fixture`` key removed.

    All other fields pass through unchanged.  Missing files are silently
    skipped (they will produce a runtime warning during execution).
    """
    import copy
    try:
        import yaml as _yaml
        def _load_yaml(p: "Path") -> "Any | None":
            try:
                return _yaml.safe_load(p.read_text(encoding="utf-8"))
            except Exception:
                return None
    except ImportError:
        def _load_yaml(p: "Path") -> "Any | None":  # type: ignore[misc]
            return None

    def _read_text(p: "Path") -> "str | None":
        try:
            return p.read_text(encoding="utf-8")
        except (OSError, FileNotFoundError):
            return None

    def _resolve(ref: str, anchor: "Path") -> "Path":
        p = Path(ref)
        return p if p.is_absolute() else (anchor / p).resolve()

    base_dir: "Path" = (
        (base_path.parent if base_path.is_file() else base_path)
        if base_path is not None
        else Path(".")
    )

    mat = copy.deepcopy(config)

    for agent in mat.get("agents", []):
        # Strip machine-local path — not part of observable behaviour.
        agent_dir = Path(agent.pop("_agent_dir", str(base_dir)))

        # spec_tools: inline each {ref: …} entry with parsed content.
        if agent.get("spec_tools") is not None:
            inlined = []
            for entry in agent["spec_tools"]:
                if isinstance(entry, dict) and entry.get("ref"):
                    content = _load_yaml(_resolve(entry["ref"], agent_dir))
                    inlined.append(
                        {"_ref": entry["ref"], "_content": content}
                        if content is not None else entry
                    )
                else:
                    inlined.append(entry)
            agent["spec_tools"] = inlined

        # role_instructions_ref → inline as role_instructions text.
        instr_ref = agent.pop("role_instructions_ref", None)
        if instr_ref and "role_instructions" not in agent:
            text = _read_text(_resolve(instr_ref, agent_dir))
            if text is not None:
                agent["role_instructions"] = text

        # skills_dir → inline all .md files as a sorted content map.
        skills_dir_ref = agent.pop("skills_dir", None)
        if skills_dir_ref:
            sd = _resolve(skills_dir_ref, agent_dir)
            if sd.is_dir():
                agent["_skills"] = {
                    str(md.relative_to(sd)): md.read_text(encoding="utf-8", errors="replace")
                    for md in sorted(sd.rglob("*.md"))
                }

    # params.incident_fixture → inline parsed YAML.
    params = mat.get("params") or {}
    fixture_ref = params.pop("incident_fixture", None)
    if fixture_ref:
        content = _load_yaml(_resolve(str(fixture_ref), base_dir))
        if content is not None:
            params["_incident_fixture"] = content
        mat["params"] = params

    return mat


def _write_runtime_params_sidecar(config: dict, spec_path: Path) -> None:
    """Write overlay params for tool modules that resolve incident fixtures via sidecar.

    The SRE-triage tools currently resolve ``incident_fixture`` from
    ``<use-case>/artifacts/scene.yaml`` at import time. Benchmarks must write
    that sidecar before each run so scenario-specific fixtures are visible to
    tool implementations.
    """
    params = config.get("params") or {}
    if not params:
        return

    sidecar_dir = spec_path.parent / "artifacts"
    sidecar_dir.mkdir(parents=True, exist_ok=True)

    import yaml as _yaml

    sidecar_path = sidecar_dir / "scene.yaml"
    with open(sidecar_path, "w", encoding="utf-8") as fh:
        _yaml.safe_dump(params, fh, default_flow_style=False, allow_unicode=True)


def _compute_run_hash(
    config: dict,
    prompt: str,
    item_id: Any,
    run_idx: int,
    flavour_info: dict,
    base_path: "Path | None" = None,
    turns: "list[dict] | None" = None,
) -> str:
    """Compute a 20-character SHA-256 prefix that uniquely identifies a MAS run.

    The hash is computed over a *materialized* manifest — all external file
    references (tool YAMLs, instruction files, skill files, fixtures) are
    resolved and inlined before serialization, so any change to a referenced
    file automatically invalidates the cache without having to enumerate
    reference types here.

    Inputs:
      - ``config``:       resolved MAS config dict (topology + overlays applied)
      - ``prompt``:       dataset item prompt text
      - ``item_id``:      dataset item identifier
      - ``run_idx``:      0-based repetition index
      - ``flavour_info``: full non-secret FlavourManifest dict from _extract_flavour_info
      - ``base_path``:    config file / mas.yaml path for resolving relative refs
      - ``turns``:        optional multi-turn conversation list (included in hash)

    Excluded (organisational, not computational):
      - experiment name / scenario ID / benchmark ID
      - timestamps / API keys / random seeds
      - api_key_env, embed_api_key_env (secrets, stripped by _extract_flavour_info)

    Cache key semantics — effective model:
      The cache key injects the *effective* model name so the hash always
      reflects what is actually sent to the LLM.  Resolution order:
        1. flavour_info["llm"]["model"] (FlavourManifest.llm.model)
        2. flavour_info["model"]        (legacy flat-dict flavour_info)
        3. config["agents"][0]["llm_model"] (agent manifest fallback)
      This mirrors MasRuntime._build_agents / AgentBuilder resolution.
    """
    import hashlib
    import json

    manifest = _materialize_config(config, base_path)

    # Resolve the effective model across both the new nested structure
    # (flavour_info["llm"]["model"]) and legacy flat dict (flavour_info["model"]).
    _llm_section = flavour_info.get("llm") if isinstance(flavour_info.get("llm"), dict) else {}
    _flavour_model = (
        _llm_section.get("model")
        or flavour_info.get("model", "")
        or ""
    )
    if not _flavour_model:
        # Fall back to the primary agent's model from the agent manifest.
        _agents = config.get("agents", [])
        if _agents:
            _flavour_model = _agents[0].get("llm_model", "") or ""

    # Inject the resolved effective model alongside the full flavour spec so
    # the hash is unambiguous even when providers[] overrides spec.llm.model.
    _effective_flavour = {**flavour_info, "_effective_model": _flavour_model}

    payload = {
        "manifest": manifest,
        "prompt": prompt,
        "item_id": str(item_id),
        "run_idx": run_idx,
        "flavour": _effective_flavour,
    }
    if turns:
        payload["turns"] = turns
    serialized = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(serialized.encode()).hexdigest()[:20]


def _link_trace_to_cache_entry(
    run_output_dir: Path,
    global_run_dir: Path,
    run_hash: str,
) -> None:
    """Create a symlink ``run_output_dir/traces → global_run_dir/traces``.

    Falls back to a ``.run_ref`` file (containing the hash) on systems where
    cross-device symlinks are not supported.
    """
    global_traces = global_run_dir / "traces"
    global_traces.mkdir(parents=True, exist_ok=True)

    traces_link = run_output_dir / "traces"
    if traces_link.is_symlink():
        if traces_link.resolve() == global_traces.resolve():
            return  # already linked correctly
        traces_link.unlink()
    elif traces_link.exists() and not traces_link.is_symlink():
        # Real directory — already populated by a non-cached run; leave it.
        (run_output_dir / ".run_ref").write_text(run_hash + "\n")
        return

    try:
        traces_link.symlink_to(global_traces)
    except OSError:
        # Cross-device or unsupported: write a .run_ref pointer instead.
        pass
    (run_output_dir / ".run_ref").write_text(run_hash + "\n")


def _write_cache_inputs(
    global_run_dir: Path,
    run_hash: str,
    prompt: str,
    item_id: Any,
    run_idx: int,
    flavour_info: dict,
) -> None:
    """Write the input fingerprint once to the global cache entry.

    ``run.json`` is written **once** (immutable: if it already exists it is
    not overwritten).  It describes *what inputs* produced this hash so that
    the cache entry is self-describing.  It contains NO experiment-specific
    information — the cache stores only reusable computation results.
    """
    import json
    from datetime import datetime as _dt

    prov_path = global_run_dir / "run.json"
    if prov_path.exists():
        return  # immutable — inputs are fixed for a given hash
    prov = {
        "run_hash": run_hash,
        "created_at": _dt.utcnow().isoformat() + "Z",
        "prompt": prompt,
        "item_id": str(item_id),
        "run_idx": run_idx,
        "model": flavour_info.get("model", ""),
        "api_base": flavour_info.get("api_base", ""),
    }
    prov_path.write_text(json.dumps(prov, indent=2))


def _write_run_result(
    global_run_dir: Path,
    status: str,
    elapsed_ms: float,
    error: str,
) -> None:
    """Write execution results to the global cache entry.

    ``result.json`` records what the run *produced* — status, wall-clock
    timing, error message.  Unlike ``run.json`` (immutable inputs), this is
    written after execution completes.

    Written once: if a cache entry already has ``result.json`` it is left
    untouched, preserving the original execution result.
    """
    import json
    from datetime import datetime as _dt

    result_path = global_run_dir / "result.json"
    if result_path.exists():
        return  # preserve original execution result
    result = {
        "status": status,
        "elapsed_ms": round(elapsed_ms, 1),
        "error": error,
        "executed_at": _dt.utcnow().isoformat() + "Z",
    }
    result_path.write_text(json.dumps(result, indent=2))


def _write_run_info(
    global_run_dir: Path,
    run_output_dir: Path,
    run_hash: str,
    experiment_name: str,
    scenario_id: str,
    item_id: Any,
    run_idx: int,
    *,
    app: str = "",
    app_version: str = "",
    mas_ref: str = "",
    overlay_ref: str = "",
) -> None:
    """Write benchmark reference context to the trace-cache entry.

    ``run_info.json`` is written **once** (immutable — if it already exists it
    is left untouched) to the global cache entry
    ``{trace_cache}/{run_hash}/run_info.json``, alongside
    ``traces/events.jsonl``, ``run.json`` (inputs), and ``result.json``
    (execution results).  Storing it in the content-addressed cache ensures
    the file is identical for cache-hit re-runs and live runs — it cannot
    contain stale values such as ``elapsed_ms: 0`` produced by a cache hit.

    A symlink ``run_output_dir/run_info.json → global_run_dir/run_info.json``
    is created so downstream pipeline steps reading from the experiment-local
    directory continue to work unchanged.

    Execution results (status, elapsed_ms, error) live in the cache's
    ``result.json``, written once during execution.  Input parameters
    (model, api_base, prompt) live in the cache's ``run.json``.

    App provenance fields (all keyword-only, all optional for backward compat):
      app:          MAS application name (e.g. "trip-planner-v1")
      app_version:  Version string from the MAS manifest metadata
      mas_ref:      Path to the MAS manifest that was used (relative or absolute)
      overlay_ref:  Path to the overlay YAML applied on top of the base manifest
    """
    import json
    from datetime import datetime as _dt

    global_run_dir.mkdir(parents=True, exist_ok=True)
    cache_path = global_run_dir / "run_info.json"
    if not cache_path.exists():
        info = {
            "run_hash": run_hash,
            "experiment": experiment_name,
            "scenario": scenario_id,
            "item_id": str(item_id),
            "run_idx": run_idx,
            "referenced_at": _dt.utcnow().isoformat() + "Z",
        }
        if app or app_version or mas_ref or overlay_ref:
            info["mas"] = {
                k: v for k, v in {
                    "app": app,
                    "app_version": app_version,
                    "mas_ref": mas_ref,
                    "overlay": scenario_id,
                    "overlay_ref": overlay_ref,
                }.items() if v
            }
        cache_path.write_text(json.dumps(info, indent=2))

    # Symlink experiment-local dir → trace-cache (backward compat for readers).
    link = run_output_dir / "run_info.json"
    if link.is_symlink():
        if link.resolve() == cache_path.resolve():
            return  # already linked correctly
        link.unlink()
    elif link.exists():
        return  # real file already there (e.g. historical run) — leave it
    try:
        link.symlink_to(cache_path)
    except OSError:
        pass  # cross-device or unsupported; cache copy still exists


# ---------------------------------------------------------------------------
# Multi-turn conversation runner
# ---------------------------------------------------------------------------

def _run_multi_turn(
    rt: "MasRuntime",
    initial_prompt: str,
    turns: list[dict],
) -> dict:
    """Execute a multi-turn conversation on an existing MasRuntime instance.

    The initial prompt is sent first, then each turn in ``turns`` is sent
    sequentially, preserving session context between calls.

    Dataset turn schema::

        turns:
          - role: user
            content: "follow-up question"
          - role: hitl
            content: "operator correction"

    ``role: user`` turns are sent as regular prompts via ``rt.run()``.
    ``role: hitl`` turns are injected into the conversation context as
    user messages without triggering a full run — they simulate human
    operator input (approval, correction, etc.).

    Returns the result dict from the last turn.
    """
    import uuid as _uuid
    # Use a consistent session_id across all turns so the agent preserves
    # conversation history and plugin state (memory blocks, etc.).
    session_id = str(_uuid.uuid4())

    # First turn: use the item's main prompt.
    last_result = rt.run(prompt=initial_prompt, session_id=session_id)

    for turn in turns:
        role = turn.get("role", "user")
        content = turn.get("content", "")
        if not content:
            continue

        if role == "hitl":
            # HITL injection: feed the operator response into the runtime's
            # context as a user message, then let the agent respond to it.
            last_result = rt.run(prompt=content, session_id=session_id)
        else:
            # Regular user turn.
            last_result = rt.run(prompt=content, session_id=session_id)

    return last_result


def _parse_step_overrides(raw: Optional[list]) -> dict:
    """Parse ``--set STEP.KEY=VALUE`` strings into a nested dict.

    Returns ``{step_type: {key: coerced_value}}``.  Values are auto-coerced:
    'true'/'false' → bool, digit strings → int or float.
    """
    result: dict = {}
    for item in (raw or []):
        if "." not in item or "=" not in item:
            logger.warning("--set: ignoring malformed override %r (expected STEP.KEY=VALUE)", item)
            continue
        step_key, value_str = item.split("=", 1)
        parts = step_key.split(".", 1)
        if len(parts) != 2:
            logger.warning("--set: ignoring malformed override %r (expected STEP.KEY=VALUE)", item)
            continue
        step_type, key = parts
        # Coerce value
        low = value_str.lower()
        if low == "true":
            value: Any = True
        elif low == "false":
            value = False
        else:
            try:
                value = int(value_str)
            except ValueError:
                try:
                    value = float(value_str)
                except ValueError:
                    value = value_str
        result.setdefault(step_type, {})[key] = value
    return result


def _apply_step_overrides(step_config: dict, step_type: str, overrides: dict) -> dict:
    """Merge CLI overrides for *step_type* into a copy of *step_config*."""
    if not overrides or step_type not in overrides:
        return step_config
    merged = dict(step_config)
    merged.update(overrides[step_type])
    return merged


async def run_mas_benchmark(
    experiment_yaml: Path,
    progress: bool = True,
    dry_run: bool = False,
    max_runs: Optional[int] = None,
    limit_scenarios: Optional[int] = None,
    single_run: bool = False,
    flavour_name: Optional[str] = None,
    infra_name: Optional[str] = None,
    force: bool = False,
    trace_cache_dir: Optional[Path] = None,
    data_cache_dir: Optional[Path] = None,
    output_dir: Optional[Path] = None,
    strategy: Optional[str] = None,
    step_overrides: Optional[list] = None,
) -> bool:
    """Run a MAS batch benchmark from a *MASExperimentConfig* YAML.

    Makefile-like idempotency (when ``force=False``):
    - Runs that already have a non-empty ``traces/events.jsonl`` are **skipped**.
    - Re-running after an interruption continues only the missing runs.
    - A run is re-executed only if its trace file is absent or empty.

    Use ``force=True`` (``--force`` on the CLI) to wipe all prior outputs and
    start fresh.

    This path handles ``experiment.yaml`` files that reference a **multi-agent
    system** via ``experiment.mas.configs_dir`` (one JSON file per scenario)
    rather than a single ``experiment.agent`` spec.

    Execution model
    ---------------
    For each (scenario_id × dataset_item × run), the function:

    1. Resolves ``<configs_dir>/<scenario_id>.json``
    2. Instantiates ``MasRuntime(config, spec_path)``
    3. Calls ``runtime.run_once(prompt=item.prompt)``
    4. Appends the result row to a CSV in ``experiment.output_dir``

    Returns
    -------
    True on success (exit code 0).
    """
    import csv
    import json
    import yaml as _yaml
    import time as _time
    from datetime import datetime

    # ------------------------------------------------------------------
    # Load MASExperimentConfig
    # ------------------------------------------------------------------
    try:
        from mas.lab.lab.config import MASExperimentConfig
    except ImportError as exc:
        logger.error(f"Cannot import MASExperimentConfig: {exc}")
        return False

    logger.info(f"Loading MAS experiment: {experiment_yaml}")
    try:
        exp = MASExperimentConfig.from_yaml(experiment_yaml)
    except Exception as exc:
        logger.error(f"Failed to load MAS experiment YAML: {exc}")
        return False

    # Auto-prepend the lab directory to sys.path so that lab-local Python
    # modules (conventionally placed in a lib/ subfolder) are importable via
    # dotted module_path references in overlays — e.g. lib.memory.letta_wrapper.
    # This is internal; no user configuration is required or exposed.
    import sys as _sys
    _lab_dir = str(experiment_yaml.parent)
    if _lab_dir not in _sys.path:
        _sys.path.insert(0, _lab_dir)

    # Inject workspace-level library paths declared under 'libraries:' in
    # mas-workspace.yaml.  These paths make local (not-yet-packaged) libraries
    # importable by the same module_path convention as installed packages, and
    # are also scanned by _resolve_dataset_by_name when a locator is given.
    try:
        from mas.runtime.workspace_config import WorkspaceConfig as _WsCfg
        _ws_libs = _WsCfg.load(experiment_yaml.parent)
        if _ws_libs.found:
            for _lib_rel in (_ws_libs._data.get("libraries") or []):
                _lib_abs = str((_ws_libs._path / _lib_rel).resolve())
                if _lib_abs not in _sys.path:
                    _sys.path.append(_lib_abs)
                    logger.debug("Library path added to sys.path: %s", _lib_abs)
    except Exception:
        pass

    # Parse --set overrides into {step_type: {key: value}} dict
    _step_overrides_dict = _parse_step_overrides(step_overrides)
    if _step_overrides_dict:
        logger.info("CLI step overrides: %s", _step_overrides_dict)

    logger.info(f"MAS Experiment: {exp.name}")
    logger.info(f"  Description: {exp.description}")

    # Resolve trace-cache directory: CLI > YAML > env > default.
    # trace_cache_dir argument carries the CLI value; exp.trace_cache_dir carries
    # the YAML value.  paths.trace_cache() handles env > default as fallback.
    trace_cache_dir = trace_cache_dir or getattr(exp, "trace_cache_dir", None)

    # Load FlavourManifest when a flavour name is specified.  Resolution order:
    #   1. CLI --flavour argument
    #   2. experiment YAML default_flavour (first entry in flavours: dict)
    #   3. Auto-resolve "local" (same as mas-ctl run-mas)
    if not flavour_name and exp.default_flavour:
        flavour_name = exp.default_flavour
        logger.info(f"Using default flavour from experiment: {flavour_name}")
    if not flavour_name:
        flavour_name = "local"

    _flavour = None
    if flavour_name:
        try:
            from mas.runtime.manifest.flavour_manifest import FlavourManifest as _FM

            def _find_workspace_root(start: Path) -> Path:
                """Walk up from *start* until we find a directory that has a
                top-level ``flavours/`` sub-directory or a ``pyproject.toml``
                with a ``[tool.mas]`` section (workspace root marker)."""
                start = start.resolve()
                for parent in [start, *start.parents]:
                    if (parent / "flavours").is_dir() and (parent / "pyproject.toml").exists():
                        return parent
                return start  # fallback: treat experiment dir as root

            # Resolve flavour name.
            # Supported forms:
            #   "local"       → experiment-local first, then workspace-root fallback
            #   "lib:local"   → workspace-root flavours/ only (shared library)
            _lib_prefix = flavour_name.startswith("lib:")
            _bare_name = flavour_name[4:] if _lib_prefix else flavour_name
            _flavour_filename = f"{_bare_name}.yaml"

            _ws_root = _find_workspace_root(experiment_yaml.parent)
            _candidates = (
                [_ws_root / "flavours" / _flavour_filename]
                if _lib_prefix
                else [
                    experiment_yaml.parent / "flavours" / _flavour_filename,  # 1. project-local
                    _ws_root / "flavours" / _flavour_filename,                # 2. workspace-root
                ]
            )

            _fpath = next((p for p in _candidates if p.exists()), None)
            if not _fpath:
                # Bundled fallback: try mas.library.standard package
                try:
                    import contextlib
                    import importlib.resources
                    _res = importlib.resources.files("mas.library.standard").joinpath(
                        "flavours", _flavour_filename,
                    )
                    with contextlib.ExitStack() as _stk:
                        _bundled = _stk.enter_context(importlib.resources.as_file(_res))
                        if _bundled.exists():
                            _fpath = _bundled
                            logger.info("Flavour: %s (mas-library-standard bundled)", _bare_name)
                except Exception:
                    pass

            if _fpath:
                _flavour = _FM.load(_fpath)
                logger.info(f"Flavour: {_flavour.name} ({_fpath})")
            else:
                _searched = ", ".join(str(p) for p in _candidates)
                logger.warning(
                    f"Flavour '{flavour_name}' not found (searched: {_searched}) — running without flavour"
                )
        except Exception as _fe:
            logger.warning(f"Failed to load flavour '{flavour_name}': {_fe}")

    # ------------------------------------------------------------------
    # Merge workspace-level infra_refs into flavour
    # ------------------------------------------------------------------
    _mas_manifest_path = exp.mas.manifest if (exp.mas and exp.mas.manifest) else experiment_yaml
    try:
        from mas.ctl._runner import _merge_infra_refs_into_flavour
        from mas.runtime.workspace_config import WorkspaceConfig
        _ws = WorkspaceConfig.load()
        if _ws and _ws.found:
            _ws_infra = _ws._data.get("infra_refs") or []
            if isinstance(_ws_infra, str):
                _ws_infra = [_ws_infra]
            if _ws_infra:
                _flavour = _merge_infra_refs_into_flavour(
                    _flavour, _ws_infra, _mas_manifest_path,
                )
    except ImportError:
        logger.debug("mas.ctl._runner not available — skipping infra_ref merge")

    # Resolve infra bundle name.  Resolution order:
    #   1. CLI --infra argument
    #   2. experiment YAML default_infra
    # (no fallback default — infra bundles are opt-in)
    if not infra_name:
        infra_name = getattr(exp, "default_infra", None) or None
    if infra_name:
        logger.info("Using infra bundle: %s", infra_name)

    # Resolve configs directory (abs path from exp)
    # Priority: explicit configs_dir > derived from manifest.parent/overlays > fallback.
    # When both manifest and configs_dir are declared, configs_dir takes precedence
    # so that experiment-local overlays can override the shared ones in the manifest
    # directory (e.g., experiment 02-injection uses its own overlays/ subdir).
    # configs_dir is Optional: when scenarios are explicitly listed and carry no
    # overlay files, no configs directory is required.
    configs_dir: Optional[Path]
    if exp.mas and exp.mas.configs_dir:
        configs_dir = exp.mas.configs_dir       # explicit always wins
    elif exp.mas and exp.mas.manifest:
        configs_dir = exp.mas.manifest.parent / "overlays"  # derived default
    else:
        configs_dir = experiment_yaml.parent / "configs"

    # Determine scenario list — resolved before validating configs_dir so that
    # an explicit scenario list does not require an overlay directory to exist.
    scenario_ids = exp.scenario_ids()
    if not scenario_ids:
        # Discovery mode requires configs_dir.
        if not configs_dir.is_dir():
            logger.error(f"configs_dir not found: {configs_dir}")
            return False
        from mas.lab.lab.config import discover_scenario_stems
        scenario_ids = discover_scenario_stems(configs_dir)
        if not scenario_ids:
            logger.error(f"No scenarios found under {configs_dir}")
            return False
    elif not configs_dir.is_dir():
        # Scenarios declared explicitly; overlay directory is optional.
        logger.debug(f"configs_dir not found: {configs_dir} — no overlay files (scenarios explicitly declared)")
        configs_dir = None

    # ------------------------------------------------------------------
    # Load dataset
    # ------------------------------------------------------------------
    # exp.dataset is an Optional[Path] already resolved by MASExperimentConfig.from_yaml()
    dataset_items: list = []
    if exp.dataset and exp.dataset.exists():
        try:
            import yaml as _ds_yaml
            with open(exp.dataset) as _f:
                ds_data = _ds_yaml.safe_load(_f)
            # Handle both flat {items: [...]} / root-list and the declarative
            # Dataset manifest format (apiVersion: mas/v1, kind: Dataset,
            # spec.items: [...]).
            if isinstance(ds_data, dict):
                dataset_items = (
                    ds_data.get("spec", {}).get("items")
                    or ds_data.get("items")
                    or []
                )
            else:
                dataset_items = ds_data  # root-list format
            logger.info(f"Dataset: {exp.dataset} ({len(dataset_items)} items)")
        except Exception as exc:
            logger.warning(f"Failed to load dataset {exp.dataset}: {exc}")
    elif exp.dataset:
        logger.warning(f"Dataset not found: {exp.dataset}")

    if not dataset_items:
        # Use a single dummy prompt so the benchmark doesn't silently no-op
        dataset_items = [{"id": 0, "prompt": "Triage an SRE incident."}]
        logger.warning("No dataset items loaded; using default prompt")

    # Apply dataset filters (group, metadata) from experiment YAML
    if exp.dataset_filter:
        _before = len(dataset_items)
        dataset_items = [
            item for item in dataset_items
            if all(item.get(k) == v for k, v in exp.dataset_filter.items())
        ]
        logger.info(f"Dataset filter {exp.dataset_filter}: {_before} → {len(dataset_items)} items")

    # Apply dataset limit
    if exp.dataset_limit is not None and len(dataset_items) > exp.dataset_limit:
        dataset_items = dataset_items[:exp.dataset_limit]
        logger.info(f"Dataset limit: capped to {exp.dataset_limit} items")

    # Apply run / scenario limits
    n_runs = max_runs if max_runs is not None else exp.execution.n_runs if exp.execution else 1
    if single_run:
        limit_scenarios = 1
        n_runs = 1
        dataset_items = dataset_items[:1]  # 1 scenario × 1 item × 1 run = true single run
    if limit_scenarios is not None:
        scenario_ids = scenario_ids[:limit_scenarios]

    total = len(scenario_ids) * len(dataset_items) * n_runs
    logger.info(f"  Scenarios : {len(scenario_ids)}, items: {len(dataset_items)}, runs: {n_runs} = {total} total")

    # ------------------------------------------------------------------
    # Dry run
    # ------------------------------------------------------------------
    if dry_run:
        print()
        print("=" * 70)
        print("DRY RUN — MAS Benchmark Configuration")
        print("=" * 70)
        print(f"Experiment : {exp.name}")
        if exp.mas and exp.mas.manifest:
            print(f"Manifest   : {exp.mas.manifest}")
        print(f"configs_dir: {configs_dir}")
        print(f"Scenarios  : {scenario_ids}")
        print(f"Dataset    : {len(dataset_items)} items")
        print(f"Runs/test  : {n_runs}")
        print(f"Total      : {total} executions")
        if exp.is_v2:
            _all_steps = exp.all_pipeline_steps()
            _by_scope: dict = {}
            for s in _all_steps:
                _by_scope.setdefault(s.scope, []).append(s)
            _parts = []
            for scope in ("run", "test", "scenario", "experiment"):
                count = len(_by_scope.get(scope, []))
                if count:
                    _parts.append(f"{count} {scope}")
            print(f"Pipeline   : {len(_all_steps)} steps ({', '.join(_parts)})")
        elif exp.pipeline:
            _ps_count = sum(1 for s in exp.pipeline if s.per_scenario)
            _scalar_count = len(exp.pipeline) - _ps_count
            print(f"Pipeline   : {len(exp.pipeline)} steps "
                  f"({_ps_count} per-scenario × {len(scenario_ids)} = "
                  f"{_ps_count * len(scenario_ids)} + {_scalar_count} scalar)")
        print("=" * 70)
        print("\n✓ Configuration valid — ready to run")
        return True

    # ------------------------------------------------------------------
    # Output directory + metadata tracking
    # ------------------------------------------------------------------
    # exp.output_dir is already a resolved Path (MASRunBase always sets it).
    # If a CLI --output-dir was provided it takes precedence.
    if output_dir is not None:
        output_dir = output_dir.expanduser().resolve()
    else:
        output_dir = exp.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    csv_path = output_dir / "results.csv"

    # Register / update a metadata.yaml in output_dir so this run is
    # discoverable by `mas-lab benchmark show last` and `show <ID>`.
    _mas_meta = _register_mas_run(output_dir, experiment_yaml, exp)
    _mas_run_manager = BenchmarkRunManager()
    _mas_run_manager.record_last_run(_mas_meta, output_dir)
    logger.info("Benchmark ID: %s  (%s)", _mas_meta.short_id, output_dir)

    # --force: clean the experiment folder so every run is re-executed from
    # scratch.  Removes scenario dirs, pipeline outputs, and old CSVs.
    if force:
        import shutil as _shutil
        for _child in output_dir.iterdir():
            # Preserve metadata.yaml (written above) and .cache/ (fingerprints)
            if _child.name in ("metadata.yaml", ".cache"):
                continue
            if _child.is_dir():
                _shutil.rmtree(_child)
            else:
                _child.unlink()
        logger.info("--force: cleaned %s", output_dir)

    # ------------------------------------------------------------------
    # Execute
    # ------------------------------------------------------------------
    from mas.runtime.runtime import MasRuntime
    import contextlib
    from mas.lab.benchmark.service_manager import ServiceManager as _ServiceManager

    # Auto-start declared services (e.g. otel-collector) when the flavour
    # requires them.  Graceful no-op when Docker is unavailable or the
    # infra/services.yaml is absent.
    _svc_mgr = _ServiceManager.for_benchmark(
        flavour=_flavour,
        experiment_dir=experiment_yaml.parent,
        output_dir=output_dir,
    )
    _exit_stack = contextlib.ExitStack()
    _exit_stack.enter_context(_svc_mgr)

    results_rows: list = []
    total_ok = 0
    total_fail = 0

    # ------------------------------------------------------------------
    # Preload scenario configs (once per scenario, not per run)
    # ------------------------------------------------------------------
    from mas.lab.lab.config import load_stacked_config, load_scenario_config

    _scenario_configs: dict = {}  # scenario_id → (config, spec_path)
    for _sid in scenario_ids:
        try:
            _scenario_spec = exp.get_scenario(_sid)
            if (
                _scenario_spec
                and _scenario_spec.overlays
                and exp.mas
                and exp.mas.manifest
            ):
                # New unified format: stack declared overlays on mas.yaml
                # When the experiment declares its own configs_dir (e.g.
                # app-based labs with local overlays), use that directory
                # instead of the app's built-in overlays/.
                _cfg, _bp = load_stacked_config(
                    exp.mas.manifest, _scenario_spec.overlays,
                    overlays_dir=configs_dir,
                )
            elif configs_dir is None and exp.mas and exp.mas.manifest:
                # No configs_dir and no explicit overlays: load base manifest directly.
                from mas.runtime.manifest.loaders import YAMLMASLoader
                _mas_man = YAMLMASLoader().load_mas(exp.mas.manifest, validate=False)
                _cfg, _bp = dict(_mas_man._raw), exp.mas.manifest
            else:
                # Legacy/OASF: scenario_id is the overlay file stem.
                # Pass the explicit manifest path so overlays in a subdirectory
                # that is NOT adjacent to mas.yaml can still be loaded correctly
                # (e.g. experiments/02-injection/overlays/ with mas.yaml in
                #  examples/sre-triage/).
                _explicit_mas = exp.mas.manifest if (exp.mas and exp.mas.manifest) else None
                _cfg, _bp = load_scenario_config(
                    configs_dir, _sid, mas_yaml=_explicit_mas
                )
            _scenario_configs[_sid] = (_cfg, _bp)
        except FileNotFoundError:
            logger.warning(f"Scenario config not found, skipping: {_sid} in {configs_dir}")

    # Drop scenario_ids that failed to load
    _loaded_ids = [sid for sid in scenario_ids if sid in _scenario_configs]
    if len(_loaded_ids) < len(scenario_ids):
        _skipped = len(scenario_ids) - len(_loaded_ids)
        logger.warning(f"{_skipped} scenario(s) skipped (config not found)")

    # ------------------------------------------------------------------
    # Resolve per-scenario flavour overrides
    # ------------------------------------------------------------------
    _scenario_flavours: dict = {}  # scenario_id → FlavourManifest (or None)
    for _sid in _loaded_ids:
        _sc_spec_fl = exp.get_scenario(_sid)
        _sc_flavour_name = getattr(_sc_spec_fl, "flavour", None) if _sc_spec_fl else None
        if _sc_flavour_name and _sc_flavour_name != flavour_name:
            try:
                from mas.runtime.manifest.flavour_manifest import FlavourManifest as _FM
                _fl_filename = f"{_sc_flavour_name}.yaml"
                _fl_candidates = [
                    experiment_yaml.parent / "flavours" / _fl_filename,
                ]
                # Try workspace root if _find_workspace_root was resolved
                if "_find_workspace_root" in dir():
                    _fl_candidates.append(
                        _find_workspace_root(experiment_yaml.parent) / "flavours" / _fl_filename
                    )
                _fl_path = next((p for p in _fl_candidates if p.exists()), None)
                if _fl_path:
                    _scenario_flavours[_sid] = _FM.load(_fl_path)
                    logger.info(f"Scenario '{_sid}' using flavour: {_sc_flavour_name} ({_fl_path})")
                else:
                    logger.warning(f"Scenario '{_sid}' flavour '{_sc_flavour_name}' not found")
            except Exception as _fe:
                logger.warning(f"Failed to load scenario flavour '{_sc_flavour_name}': {_fe}")

    # ------------------------------------------------------------------
    # Extract MAS app provenance (once, before the run loop)
    # Used to populate run_info.json with app/version/overlay metadata.
    # ------------------------------------------------------------------
    _mas_app: str = ""
    _mas_app_version: str = ""
    _mas_ref: str = ""
    if exp.mas and exp.mas.manifest and Path(exp.mas.manifest).exists():
        try:
            import yaml as _yaml
            _mas_doc = _yaml.safe_load(Path(exp.mas.manifest).read_text())
            _mas_meta_doc = _mas_doc.get("metadata", {})
            _mas_app = str(_mas_meta_doc.get("name", ""))
            _mas_app_version = str(_mas_meta_doc.get("version", ""))
            _mas_ref = str(exp.mas.manifest)
        except Exception:
            pass

    # Build per-scenario overlay refs for run_info
    _scenario_overlay_refs: dict = {}  # scenario_id → overlay file path str
    for _sid in _loaded_ids:
        _sc_spec_ov = exp.get_scenario(_sid)
        _overlays = getattr(_sc_spec_ov, "overlays", None) if _sc_spec_ov else None
        if _overlays:
            # List of overlay names; resolve first one for the ref
            _ov_name = _overlays[0] if isinstance(_overlays, list) else str(_overlays)
            _ov_path = (configs_dir / f"{_ov_name}.yaml") if configs_dir else None
            _scenario_overlay_refs[_sid] = str(_ov_path) if _ov_path else _ov_name
        elif configs_dir:
            # Legacy: scenario_id == overlay stem
            _ov_path = configs_dir / f"{_sid}.yaml"
            _scenario_overlay_refs[_sid] = str(_ov_path) if _ov_path.exists() else ""

    # ------------------------------------------------------------------
    # Pre-phase pipeline (phase: pre)
    # Run before the benchmark loop so dataset-generating steps can produce
    # the dataset that the loop will consume.
    # ------------------------------------------------------------------
    _pipeline_yaml = experiment_yaml.parent / "pipeline.yaml"
    # Collect pre-phase steps from ALL levels (application.pre, run.pre, etc.)
    # and from the legacy flat pipeline: [...] with phase: pre annotation.
    _all_exp_steps = (
        exp.all_pipeline_steps()
        if hasattr(exp, "all_pipeline_steps")
        else getattr(exp, "pipeline", []) or []
    )
    _pre_steps_dicts: list = []

    if _all_exp_steps:
        for _spec in _all_exp_steps:
            if getattr(_spec, "phase", "post") == "pre":
                _step_cfg = dict(_spec.config or {})
                # Inject --infra into service/codec steps when not set in YAML
                if infra_name and "infra" not in _step_cfg:
                    if _spec.type in ("service_start", "service_stop", "serialize", "deserialize"):
                        _step_cfg["infra"] = infra_name
                _pre_steps_dicts.append({
                    "name": _spec.name or _spec.type,
                    "type": _spec.type,
                    "phase": "pre",
                    "config": _step_cfg,
                    "depends_on": _spec.depends_on,
                })
    elif _pipeline_yaml.exists():
        try:
            from mas.lab.benchmark.pipeline.pipeline import Pipeline as _PipelinePre
            _all_pre = [s for s in _PipelinePre.from_yaml(_pipeline_yaml).steps if getattr(s, "phase", "post") == "pre"]
            for _s in _all_pre:
                _pre_steps_dicts.append({
                    "name": _s.name,
                    "type": _s.type,
                    "phase": "pre",
                    "config": _s.config,
                    "depends_on": _s.depends_on,
                })
        except Exception as _pre_err:
            logger.warning("Pre-phase pipeline discovery failed: %s", _pre_err)

    if _pre_steps_dicts:
        try:
            from mas.lab.benchmark.pipeline.pipeline import Pipeline as _PipelinePre, PipelineConfig as _PreConfig, PipelineStep as _PreStep
            from mas.lab.benchmark.pipeline.executor import PipelineExecutor as _PreExec

            _pre_pipe = _PipelinePre(
                config=_PreConfig(name=f"{exp.name}-pre"),
                steps=[_PreStep.from_dict(s) for s in _pre_steps_dicts],
                config_path=experiment_yaml,
            )
            print()
            print("Running pre-phase pipeline steps:")
            for _ps in _pre_pipe.steps:
                print(f"  · {_ps.name} ({_ps.type})")
            _pre_result = await _PreExec(_pre_pipe, output_dir=output_dir, data_cache_dir=data_cache_dir).run()
            print(_pre_result.summary())
        except Exception as _pre_exc:
            logger.warning("Pre-phase pipeline failed: %s", _pre_exc)

        # Reload dataset_items if a generated_dataset.yaml was produced
        _gen_ds_path = output_dir / "generated_dataset.yaml"
        if _gen_ds_path.exists():
            try:
                import yaml as _gen_yaml
                with open(_gen_ds_path) as _gds_f:
                    _gds_data = _gen_yaml.safe_load(_gds_f)
                _gen_items = (
                    _gds_data.get("items", [])
                    if isinstance(_gds_data, dict)
                    else _gds_data
                )
                if _gen_items:
                    dataset_items = _gen_items
                    logger.info(
                        "Pre-phase: loaded %d generated dataset items from %s",
                        len(dataset_items), _gen_ds_path,
                    )
            except Exception as _gds_exc:
                logger.warning("Failed to load generated_dataset.yaml: %s", _gds_exc)

    # ------------------------------------------------------------------
    # Build flat execution plan according to strategy
    # ------------------------------------------------------------------
    _effective_strategy = (
        strategy
        or (getattr(exp.execution, "strategy", None) if exp.execution else None)
        or "coverage"
    )
    _execution_plan = _build_execution_plan(
        _loaded_ids, dataset_items, n_runs, _effective_strategy
    )

    # Parallelism + rate-limiting: read from execution config.
    # parallel_scenarios caps concurrent MAS runs; pause_between_runs staggers
    # dispatches to avoid burst spikes on the shared LLM proxy.
    _parallel = max(1, (getattr(exp.execution, "parallel_scenarios", 1) if exp.execution else 1) or 1)
    _pause    = max(0.0, (getattr(exp.execution, "pause_between_runs", 0.0) if exp.execution else 0.0) or 0.0)
    _sem      = asyncio.Semaphore(_parallel)
    _io_lock  = asyncio.Lock()  # serialise writes to results_rows / counters

    # Emulation: resolve cache policy from the experiment's emulation spec.
    # "content-addressed" (default) → standard cache behaviour;
    # "disabled" → always execute live (useful for latency measurement);
    # "forced" → fail if cache miss (fully offline replay).
    _emulation = getattr(exp.execution, "emulation", None)
    _cache_policy = getattr(getattr(_emulation, "runtime", None), "cache", "content-addressed") if _emulation else "content-addressed"

    if progress:
        print()
        print(f"Running MAS benchmark '{exp.name}'")
        print(f"  strategy   : {_effective_strategy}")
        print(f"  {len(_loaded_ids)} scenarios × {len(dataset_items)} items × {n_runs} run(s) = {len(_execution_plan)} executions")
        print(f"  parallel   : {_parallel}   pause: {_pause}s")
        if _emulation:
            _inf = _emulation.infra
            _state_parts = [f"llm={_inf.llm}", f"tools={_inf.tools}", f"memory={_inf.memory}"]
            if _inf.embeddings != "live":
                _state_parts.append(f"embeddings={_inf.embeddings}")
            if _inf.state != "live":
                _state_parts.append(f"state={_inf.state}")
            _state_parts.append(f"cache={_cache_policy}")
            print(f"  emulation  : {'  '.join(_state_parts)}")
        print()

    # ------------------------------------------------------------------
    # Resolve emulation plugins from EmulationSpec
    # ------------------------------------------------------------------
    from mas.lab.emulation_resolver import resolve_emulation_plugins, reset_emulation_plugins

    _faults_config = getattr(exp.execution, "faults", None) if exp.execution else None
    _faults_dict = _faults_config if isinstance(_faults_config, dict) else None
    _emulation_plugins = resolve_emulation_plugins(
        _emulation,
        faults_config=_faults_dict,
    )

    async def _run_one(scenario_id: str, item: dict, run_idx: int) -> None:
        nonlocal total_ok, total_fail
        config, spec_path = _scenario_configs[scenario_id]
        item_id = item.get("id", 0)
        prompt = item.get("prompt", item.get("question", ""))
        if not prompt:
            return
        t0 = _time.monotonic()
        error: Optional[str] = None
        output = ""
        status = "ok"

        # Each run gets its own output folder so traces don't collide.
        # run_id keeps the flat key used in CSVs; the directory uses the
        # nested hierarchy: {benchmark}/{scenario}/item{N}/r{N}/
        run_id = f"{scenario_id}__item{item_id}__r{run_idx + 1}"

        # --- Per-scenario flavour resolution --------------------------
        # When a scenario declares its own `flavour:` field, resolve and
        # use that instead of the experiment-level default.
        _sc_flavour = _flavour  # default: experiment-level
        _sc_spec_flavour = exp.get_scenario(scenario_id)
        if _sc_spec_flavour and getattr(_sc_spec_flavour, "flavour", None):
            _sc_flavour = _scenario_flavours.get(scenario_id, _flavour)

        # --- content-addressed trace store ----------------------------
        _flavour_info = _extract_flavour_info(_sc_flavour)
        _item_turns = item.get("turns")
        _run_hash = _compute_run_hash(config, prompt, item_id, run_idx, _flavour_info, base_path=spec_path, turns=_item_turns)
        _trace_cache = _get_trace_cache_dir(explicit=trace_cache_dir)
        _global_run_dir = _trace_cache / _run_hash
        _cached_events = _global_run_dir / "traces" / "events.jsonl"
        # ---------------------------------------------------------------

        # Experiment-local pointer dir (symlink target → global store)
        _sc_spec = exp.get_scenario(scenario_id)
        _sc_dir_name = _sc_spec.output_dir_name if _sc_spec else scenario_id
        run_output_dir = output_dir / _sc_dir_name / f"item{item_id}" / f"r{run_idx + 1}"
        run_output_dir.mkdir(parents=True, exist_ok=True)
        _events_path = run_output_dir / "traces" / "events.jsonl"

        # Idempotency: global cache hit → link and skip execution.
        # Respects emulation.runtime.cache policy:
        #   "content-addressed" → check cache (default)
        #   "disabled"          → always execute live
        #   "forced"            → fail if cache miss
        _use_cache = _cache_policy != "disabled"
        _global_hit = (
            _use_cache
            and not force
            and _cached_events.exists()
            and _cached_events.stat().st_size > 0
        )
        # Legacy local hit (non-cached run from before content-addressing)
        _local_hit = (
            _use_cache
            and not force
            and not _global_hit
            and _events_path.exists()
            and not _events_path.is_symlink()  # actual file, not a broken link
            and _events_path.stat().st_size > 0
        )
        # "forced" cache policy: must have a cache hit or we fail.
        if _cache_policy == "forced" and not _global_hit and not _local_hit:
            error = f"emulation.runtime.cache=forced but no cache entry for hash {_run_hash[:12]}"
            status = "error"
            async with _io_lock:
                total_fail += 1
                results_rows.append({
                    "run_id": run_id, "scenario": scenario_id,
                    "item_id": item_id, "run": run_idx + 1,
                    "group": item.get("group", ""),
                    "target_agents": ",".join(item.get("target_agents", [])),
                    "prompt": item.get("prompt", prompt),
                    "status": status, "output": "", "output_length": 0,
                    "trace_path": "", "elapsed_ms": 0.0, "error": error,
                })
            if progress:
                print(f"  ❌ [{scenario_id}] item={item_id} run={run_idx+1} (cache=forced, miss)")
            return
        if _global_hit or _local_hit:
            _src = "cached:" + _run_hash[:8] if _global_hit else "local"
            if _global_hit:
                _link_trace_to_cache_entry(run_output_dir, _global_run_dir, _run_hash)
            _write_run_info(
                _global_run_dir, run_output_dir, _run_hash, exp.name, scenario_id,
                item_id, run_idx,
                app=_mas_app,
                app_version=_mas_app_version,
                mas_ref=_mas_ref,
                overlay_ref=_scenario_overlay_refs.get(scenario_id, ""),
            )
            if progress:
                print(f"  ⏩  [{scenario_id}] item={item_id} run={run_idx+1} ({_src}, skipping)")
            resolved_events = _cached_events if _global_hit else _events_path
            async with _io_lock:
                results_rows.append({
                    "run_id": run_id,
                    "scenario": scenario_id,
                    "item_id": item_id,
                    "run": run_idx + 1,
                    "group": item.get("group", ""),
                    "target_agents": ",".join(item.get("target_agents", [])),
                    "prompt": item.get("prompt", prompt),
                    "status": "ok",
                    "output": "(cached)",
                    "output_length": 0,
                    "trace_path": str(resolved_events),
                    "elapsed_ms": 0.0,
                    "error": "",
                })
                total_ok += 1
            return

        # Wipe stale traces:
        #   - symlink  → remove link
        #   - real file → remove (stale local trace)
        #   - global cache entry on --force → clear so the recorder starts fresh
        #     (EventRecorder opens in append mode; without this, --force would
        #     accumulate events from the previous run into the same file)
        if _events_path.is_symlink():
            _events_path.unlink()
        elif _events_path.exists():
            _events_path.unlink()
        # --force: rename the existing cache entry to a backup instead of
        # deleting it immediately.  This preserves data if the re-run is
        # interrupted (SIGKILL, crash) — the backup is restored in the
        # finally block when no new events.jsonl was produced.
        _cached_events_backup: Optional[Path] = None
        if force and _cached_events.exists():
            _cached_events_backup = _cached_events.with_suffix(".jsonl.bak")
            _cached_events.rename(_cached_events_backup)

        # Acquire concurrency slot.  pause_between_runs staggers actual starts
        # so the LLM proxy doesn't see a request burst when a slot opens.
        async with _sem:
            if _pause > 0:
                await asyncio.sleep(_pause)

            # Run MAS: write trace directly to the global cache entry so the
            # same trace is never re-generated if another experiment requests
            # the same (config, prompt, model, run_idx) combination.
            _global_run_dir.mkdir(parents=True, exist_ok=True)
            try:
                # Multi-turn support: if the dataset item has a ``turns``
                # list, iterate over user turns on the same runtime instance
                # (session context is preserved between calls).  HITL turns
                # (role: hitl) are injected as user messages without calling
                # the LLM — they simulate operator input.
                _turns = item.get("turns")

                def _do_mas_run() -> dict:
                    from mas.lab.runners.registry import ApplicationRunnerRegistry
                    from mas.lab.benchmark.runners.mas_runtime import MasRuntimeRunner

                    # Ensure the built-in 'mas' runner is always available,
                    # regardless of whether the entry-point metadata is present
                    # (editable installs may not write entry_points.txt).
                    if "mas" not in ApplicationRunnerRegistry.available():
                        ApplicationRunnerRegistry.register("mas", MasRuntimeRunner)

                    _runner_id = "mas"
                    if exp.execution and getattr(exp.execution, "runner", None):
                        _runner_id = exp.execution.runner
                    _item_session_id = (
                        item.get("session_id")
                        or item.get("conversation_id")
                    )
                    _memory_seeds = item.get("memory_seeds")
                    result = ApplicationRunnerRegistry.get(_runner_id).run(
                        prompt,
                        config=config,
                        spec_path=spec_path,
                        flavour=_sc_flavour,
                        output_dir=_global_run_dir,
                        turns=_turns,
                        session_id=_item_session_id,
                        memory_seeds=_memory_seeds,
                        run_seed=run_idx,
                        emulation_plugins=_emulation_plugins,
                    )
                    return {
                        "content": result.content,
                        "status": result.status,
                        "usage": result.metadata.get("usage", {}),
                        "agent_id": result.metadata.get("agent_id", ""),
                    }

                result_dict = await asyncio.to_thread(_do_mas_run)
                output = result_dict.get("content", str(result_dict))
                # Propagate run-level errors from the runtime — runs that
                # return status="error" (e.g. LLM call failed, 401, timeout)
                # must be counted as failures, not silently marked ok.
                if result_dict.get("status") == "error":
                    error = output or "execution error"
                    status = "error"
                # Write immutable input fingerprint to cache (no experiment info).
                _write_cache_inputs(
                    _global_run_dir, _run_hash, prompt, item_id,
                    run_idx, _flavour_info,
                )
            except Exception as exc:
                error = str(exc)
                status = "error"
                async with _io_lock:
                    total_fail += 1
            else:
                async with _io_lock:
                    if status == "error":
                        total_fail += 1
                    else:
                        total_ok += 1
            finally:
                # Always link experiment output → global store.
                _link_trace_to_cache_entry(run_output_dir, _global_run_dir, _run_hash)
                # Backup management: if the run produced a fresh events.jsonl,
                # drop the backup; otherwise restore it so prior data is not lost.
                if _cached_events_backup is not None and _cached_events_backup.exists():
                    if _cached_events.exists() and _cached_events.stat().st_size > 0:
                        _cached_events_backup.unlink()  # new trace is good
                    else:
                        _cached_events_backup.rename(_cached_events)  # restore

        trace_path = str(_cached_events)
        elapsed_ms = (_time.monotonic() - t0) * 1000
        # Write execution results to the global cache (status, timing, error).
        _write_run_result(_global_run_dir, status, elapsed_ms, error or "")
        # Write benchmark reference context to the trace-cache entry.
        _write_run_info(
            _global_run_dir, run_output_dir, _run_hash, exp.name, scenario_id,
            item_id, run_idx,
            app=_mas_app,
            app_version=_mas_app_version,
            mas_ref=_mas_ref,
            overlay_ref=_scenario_overlay_refs.get(scenario_id, ""),
        )
        async with _io_lock:
            results_rows.append({
                "run_id": run_id,
                "scenario": scenario_id,
                "item_id": item_id,
                "run": run_idx + 1,
                "group": item.get("group", ""),
                "target_agents": ",".join(item.get("target_agents", [])),
                "prompt": item.get("prompt", prompt),
                "status": status,
                "output": output[:500],
                "output_length": len(output),
                "trace_path": trace_path,
                "elapsed_ms": round(elapsed_ms, 1),
                "error": error or "",
            })

        if progress:
            tag = "✅" if status == "ok" else "❌"
            print(f"  {tag} [{scenario_id}] item={item_id} run={run_idx+1} ({elapsed_ms:.0f}ms)")

    # Staggered dispatch: pause only between runs that will actually execute
    # (not cached).  The semaphore above caps steady-state concurrency.
    async def _dispatch_all() -> None:
        tasks = []
        for sid, itm, ridx in _execution_plan:
            tasks.append(asyncio.create_task(_run_one(sid, itm, ridx)))
        await asyncio.gather(*tasks, return_exceptions=True)

    await _dispatch_all()

    # ------------------------------------------------------------------
    # Write CSV
    # ------------------------------------------------------------------
    if results_rows:
        fieldnames = [
            "run_id", "scenario", "item_id", "run",
            "group", "target_agents", "prompt",
            "status", "output", "output_length",
            "trace_path", "elapsed_ms", "error",
        ]
        with open(csv_path, "w", newline="") as csvfile:
            writer = csv.DictWriter(csvfile, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(results_rows)
        logger.info(f"Saved results: {csv_path}")

    # ------------------------------------------------------------------
    # Update metadata with final counts and mark completed / failed
    # ------------------------------------------------------------------
    _mas_meta.total_scenarios = len(results_rows)
    _mas_meta.completed_scenarios = total_ok
    _mas_meta.failed_scenarios = total_fail
    _mas_meta.n_scenarios = len(_loaded_ids)
    _mas_meta.n_tests = len(_loaded_ids) * len(dataset_items)
    _mas_meta.n_runs_per_test = n_runs
    if total_fail > 0 and total_ok == 0:
        _mas_meta.mark_failed()
    else:
        _mas_meta.mark_completed()
    _mas_meta.to_yaml(output_dir / "metadata.yaml")

    # ------------------------------------------------------------------
    # Summary
    # ------------------------------------------------------------------
    print()
    print("=" * 70)
    print(f"MAS BENCHMARK COMPLETE — {exp.name}")
    print("=" * 70)
    print(f"  Total  : {len(results_rows)} executions")
    print(f"  OK     : {total_ok}")
    print(f"  Errors : {total_fail}")
    if results_rows:
        print(f"  Results: {csv_path}")
    print("=" * 70)

    _exit_stack.close()

    # ------------------------------------------------------------------
    # Post-processing pipeline
    # Priority: inline pipeline (from experiment YAML ``pipeline:`` section)
    # over sibling ``pipeline.yaml`` file.
    # ------------------------------------------------------------------
    _inline_pipeline_steps = getattr(exp, "pipeline", []) or []
    pipeline_yaml = experiment_yaml.parent / "pipeline.yaml"

    # v2 format: collect steps from all levels
    _is_v2 = getattr(exp, "is_v2", False)
    if _is_v2:
        _inline_pipeline_steps = exp.all_pipeline_steps()

    if _inline_pipeline_steps:
        # Expand per_scenario steps and build a Pipeline object in memory.
        try:
            from mas.lab.benchmark.pipeline.pipeline import Pipeline, PipelineConfig, PipelineStep
            from mas.lab.benchmark.pipeline.executor import PipelineExecutor
            from mas.lab.benchmark.pipeline.resources import ResourceRegistry, ResourceSpec, ScopeContext
        except ImportError as _imp_err:
            logger.warning("Cannot import pipeline module: %s", _imp_err)
            _inline_pipeline_steps = []

        if _inline_pipeline_steps:
            print()
            print("Running inline post-processing pipeline")

            import copy as _copy

            def _inject_vars(obj: Any, ctx: dict) -> Any:
                """Recursively substitute {key} placeholders in string values."""
                if isinstance(obj, str):
                    for k, v in ctx.items():
                        obj = obj.replace("{" + k + "}", str(v))
                    return obj
                if isinstance(obj, dict):
                    return {ky: _inject_vars(vl, ctx) for ky, vl in obj.items()}
                if isinstance(obj, list):
                    return [_inject_vars(i, ctx) for i in obj]
                return obj

            # v2 artifact bridge: map step type + in/out artifacts to config
            # keys expected by existing step implementations.
            _V2_STEP_CONFIG_DEFAULTS: dict = {
                "normalize_events": lambda ctx, scope: {
                    "scenario_dir": ctx.get("scenario_dir", ""),
                    "dry_run": False,
                },
                "normalize_otel": lambda ctx, scope: {
                    "scenario_dir": ctx.get("scenario_dir", ""),
                },
                "normalize_observe": lambda ctx, scope: {
                    "scenario_dir": ctx.get("scenario_dir", ""),
                },
                "eval_mce_batch": lambda ctx, scope: {
                    "runs_dir": ctx.get("scenario_dir", ""),
                    "overwrite": True,
                    "max_workers": 3,
                },
                "eval_batch": lambda ctx, scope: {
                    "runs_dir": ctx.get("scenario_dir", ""),
                    "overwrite": True,
                    "max_workers": 3,
                },
                "metrics_comparison_plot": lambda ctx, scope: {
                    "output_dir": ctx.get("output_dir", ""),
                },
                "collect_metrics": lambda ctx, scope: {
                    "output_dir": ctx.get("output_dir", ""),
                    "output": ctx.get("output_dir", "") + "/results.csv",
                },
                "to_dataframe": lambda ctx, scope: {
                    "input_dir": ctx.get("output_dir", ""),
                    "output": ctx.get("output_dir", "") + "/data.csv",
                },
                "join_dataframe": lambda ctx, scope: {
                    "output": ctx.get("output_dir", "") + "/joined.csv",
                },
                "plotnine": lambda ctx, scope: {
                    "data": ctx.get("output_dir", "") + "/results.csv",
                    "output": ctx.get("output_dir", "") + "/comparison.png",
                },
                "multilevel_trajectory_plotter": lambda ctx, scope: {
                    "processor": "multilevel-trajectory-plotter",
                    "format": "html",
                    "output": ctx.get("run_dir", "") + "/trajectory.html",
                },
            }

            def _v2_artifact_config(
                step_spec: Any, ctx: dict, scope: str,
                processed_config: "Optional[dict]" = None,
            ) -> dict:
                """Auto-generate step config from v2 artifact refs.

                Merges: auto-defaults (from step type) ← explicit config.
                Both are then variable-injected.

                Pass *processed_config* to preserve CLI ``--set`` overrides and
                already-injected variables (avoids starting over from the raw
                step_spec.config and losing caller-applied mutations).
                """
                factory = _V2_STEP_CONFIG_DEFAULTS.get(step_spec.type)
                base = factory(ctx, scope) if factory else {}
                # processed_config carries CLI overrides + prior _inject_vars;
                # fall back to raw step_spec.config for experiment-level steps.
                explicit = processed_config if processed_config is not None else _copy.deepcopy(step_spec.config)
                # Explicit config wins over auto
                merged = {**base, **explicit}
                return _inject_vars(merged, ctx)

            # Build expanded step list
            expanded_steps: list = []
            _already_expanded: set = set()  # track expanded names for depends_on rewriting

            # v2 cross-level dependency inference: higher-scope steps
            # implicitly depend on all lower-scope steps from the
            # previous level.  E.g. scenario steps wait for all run steps.
            if _is_v2:
                _LEVEL_ORDER = ["run", "test", "scenario", "experiment"]
                _steps_by_level: dict = {}
                for step in _inline_pipeline_steps:
                    _steps_by_level.setdefault(step.scope, []).append(step)
                for i, level in enumerate(_LEVEL_ORDER):
                    if i == 0:
                        continue
                    prev_level = _LEVEL_ORDER[i - 1]
                    prev_names = [
                        s.name or s.type for s in _steps_by_level.get(prev_level, [])
                    ]
                    if not prev_names:
                        continue
                    for step in _steps_by_level.get(level, []):
                        if not step.depends_on:
                            step.depends_on = list(prev_names)

            # Build per-scenario trace-path lookup from results_rows so we use
            # the actual events.jsonl path (which may be in the content-addressed
            # trace cache) rather than computing a guessed local path.
            _trace_by_sid: dict = {}
            for _row in results_rows:
                _trace_by_sid[_row["scenario"]] = _row.get("trace_path", "")

            for step_spec in _inline_pipeline_steps:
                # Skip pre-phase steps — they were already executed before inference.
                if getattr(step_spec, "phase", "post") == "pre":
                    continue
                # Determine expansion mode:
                # v2: scope is set to "run", "scenario", "experiment" etc.
                # v1: per_scenario=True means per-scenario expansion.
                _should_expand_per_scenario = (
                    step_spec.per_scenario
                    or step_spec.scope in ("run", "test", "scenario")
                )

                if _should_expand_per_scenario:
                    # One concrete step per scenario
                    for sid in scenario_ids:
                        # Use the actual run output dir (nested hierarchy).
                        # item_id=1 corresponds to the first dataset item (id=1).
                        _item_id = dataset_items[0].get("id", 1) if dataset_items else 1
                        _sc_spec_pip = exp.get_scenario(sid)
                        _sc_dir_pip = _sc_spec_pip.output_dir_name if _sc_spec_pip else sid
                        run_dir = output_dir / _sc_dir_pip / f"item{_item_id}" / "r1"
                        # Resolve the actual events.jsonl via results_rows trace_path
                        # (may point to the content-addressed trace cache).
                        events_jsonl = Path(_trace_by_sid.get(sid, str(run_dir / "traces" / "events.jsonl")))
                        step_config = _copy.deepcopy(step_spec.config)
                        step_config = _apply_step_overrides(step_config, step_spec.type, _step_overrides_dict)
                        scenario_dir = output_dir / _sc_dir_pip
                        ctx = {
                            "scenario_id": sid,
                            "scenario_dir": str(scenario_dir),
                            "run_dir": str(run_dir),
                            "events_jsonl": str(events_jsonl),
                            "output_dir": str(output_dir),
                        }
                        step_config = _inject_vars(step_config, ctx)

                        # v2 artifact bridge: auto-populate step config from
                        # in/out artifact references so existing step impls work.
                        if _is_v2:
                            step_config = _v2_artifact_config(
                                step_spec, ctx, step_spec.scope,
                                processed_config=step_config,
                            )

                        # Always suffix with scenario id so that dependency
                        # rewriting (load → load-baseline) resolves correctly.
                        step_name = f"{step_spec.name or step_spec.type}-{sid}"
                        # Rewrite depends_on: expand per-scenario dep names
                        deps = [
                            f"{d}-{sid}" if d in _already_expanded else d
                            for d in step_spec.depends_on
                        ]
                        expanded_steps.append({
                            "name": step_name,
                            "type": step_spec.type,
                            "config": step_config,
                            "depends_on": deps,
                        })
                    _already_expanded.add(step_spec.name or step_spec.type)
                else:
                    # Scalar step — no expansion, but inject {output_dir}
                    step_name = step_spec.name or step_spec.type
                    _scalar_config = _copy.deepcopy(step_spec.config)
                    _scalar_config = _apply_step_overrides(_scalar_config, step_spec.type, _step_overrides_dict)
                    _scalar_config = _inject_vars(_scalar_config, {"output_dir": str(output_dir)})
                    # Inject --infra into service/codec steps when not set in YAML
                    if infra_name and "infra" not in _scalar_config:
                        if step_spec.type in ("service_start", "service_stop", "serialize", "deserialize"):
                            _scalar_config["infra"] = infra_name

                    # v2 artifact bridge for experiment-level steps
                    if _is_v2:
                        _exp_ctx = {
                            "output_dir": str(output_dir),
                            "experiment_name": exp.name,
                        }
                        _scalar_config = _v2_artifact_config(
                            step_spec, _exp_ctx, "experiment",
                            processed_config=_scalar_config,
                        )
                        _scalar_config = _inject_vars(_scalar_config, _exp_ctx)

                    # Rewrite depends_on: if a dependency was per-scenario expanded,
                    # fan-out to all expanded variants so the scalar step waits
                    # for every scenario to finish.
                    _scalar_deps: list = []
                    for d in step_spec.depends_on:
                        if d in _already_expanded:
                            _scalar_deps.extend(f"{d}-{sid}" for sid in scenario_ids)
                        else:
                            _scalar_deps.append(d)
                    expanded_steps.append({
                        "name": step_name,
                        "type": step_spec.type,
                        "config": _scalar_config,
                        "depends_on": _scalar_deps,
                    })

            # Build Pipeline from expanded steps.
            # config_path is set to experiment_yaml so that relative paths in
            # step configs (e.g. fixture_path) are resolved relative to the
            # experiment YAML directory — consistent with sibling pipeline.yaml.
            _pipe_cfg = PipelineConfig(name=f"{exp.name}-pipeline")
            _pipe_steps = [PipelineStep.from_dict(s, base_dir=experiment_yaml.parent) for s in expanded_steps]
            _pipeline = Pipeline(config=_pipe_cfg, steps=_pipe_steps, config_path=experiment_yaml)

            # Build scoped resource registry — merge experiment-level and
            # scenario-level declarations.  Scenario resources override
            # experiment resources with the same name.
            _exp_resources = {
                r["name"]: r for r in getattr(exp, "pipeline_resources", [])
            }
            for sid in scenario_ids:
                _sc_spec_res = exp.get_scenario(sid)
                if _sc_spec_res:
                    for r in getattr(_sc_spec_res, "pipeline_resources", []):
                        _exp_resources[r["name"]] = r
            _resource_specs = [
                ResourceSpec.from_dict(r) for r in _exp_resources.values()
            ]
            _resource_registry = ResourceRegistry(_resource_specs) if _resource_specs else None
            _scope_ctx = ScopeContext(experiment=exp.name)

            _executor = PipelineExecutor(
                _pipeline,
                output_dir=output_dir,
                resource_registry=_resource_registry,
                scope_context=_scope_ctx,
                progress=progress,
                data_cache_dir=data_cache_dir,
            )
            # Invalidate extract fingerprint so re-extraction always runs
            _extract_fp = output_dir / ".cache" / "extract.fingerprint"
            if _extract_fp.exists():
                _extract_fp.unlink()
            try:
                _pipe_result = await _executor.run()
                print(_pipe_result.summary())
            except Exception as _pe:
                logger.warning("Inline post-processing pipeline failed: %s", _pe)

    elif pipeline_yaml.exists():
        print()
        print(f"Running post-processing pipeline: {pipeline_yaml}")
        try:
            from mas.lab.benchmark.pipeline.pipeline import Pipeline
            from mas.lab.benchmark.pipeline.executor import PipelineExecutor

            # The extract step fingerprint is only keyed on step config, not on
            # the events.jsonl contents — so it would always be seen as "done"
            # if we don't invalidate it here.  Always re-extract after a run.
            _extract_fp = output_dir / ".cache" / "extract.fingerprint"
            if _extract_fp.exists():
                _extract_fp.unlink()

            _pipeline = Pipeline.from_yaml(pipeline_yaml)
            _executor = PipelineExecutor(_pipeline, output_dir=output_dir, progress=progress, data_cache_dir=data_cache_dir)
            _pipe_result = await _executor.run()
            print(_pipe_result.summary())
        except Exception as _pe:
            logger.warning("Post-processing pipeline failed: %s", _pe)
    else:
        logger.debug("No pipeline.yaml found at %s — skipping post-processing", pipeline_yaml)

    return total_fail == 0


async def run_benchmark(
    experiment_yaml: Path,
    progress: bool = True,
    resume: bool = False,       # legacy alias — kept for backward compat
    force: bool = False,        # create a new run; default is resume-last
    benchmark_id: Optional[str] = None,
    dry_run: bool = False,
    max_runs: Optional[int] = None,
    limit_scenarios: Optional[int] = None,
    sample_scenarios: Optional[int] = None,
    single_run: bool = False,
    output_dir: Optional[Path] = None,
    force_lock: bool = False,
    flavour_name: Optional[str] = None,
    infra_name: Optional[str] = None,
    trace_cache_dir: Optional[Path] = None,
    data_cache_dir: Optional[Path] = None,
    strategy: Optional[str] = None,
    step_overrides: Optional[list] = None,
) -> bool:
    """Run benchmark from experiment YAML.

    Default behaviour (Makefile-like):
      - If a completed run exists for this YAML: print a summary and exit 0.
      - If an interrupted / running (stale) run exists: resume it.
      - Otherwise: create a new run.

    Use ``--force`` to always create a new run regardless of existing state.

    Args:
        experiment_yaml: Path to experiment.yaml
        progress: Whether to show progress bar
        resume: Legacy flag (kept for backward compat, now equivalent to default).
        force: Force create a new run even if a prior run exists.
        benchmark_id: Specific benchmark ID to resume (overrides auto-detect).
        dry_run: Validate config and show what would be executed without running
        max_runs: Override n_runs from YAML (useful for testing)
        limit_scenarios: Limit to first N scenarios
        sample_scenarios: Randomly sample N scenarios
        single_run: Run exactly 1 scenario (shortcut for limit_scenarios=1)
        output_dir: Custom output directory (default: ~/.mas-lab/benchmarks)
        force_lock: Force break existing lock

    Returns:
        True if successful
    """
    # Validate experiment YAML
    if not experiment_yaml.exists():
        logger.error(f"Experiment YAML not found: {experiment_yaml}")
        return False
    
    # Initialize run manager with custom output directory if specified
    run_manager = BenchmarkRunManager(benchmarks_root=output_dir)

    if output_dir:
        logger.info(f"Using custom output directory: {output_dir}")

    # Explicit single-ID resume (rare, backward compat entry point)
    if benchmark_id:
        return await resume_benchmark(run_manager, experiment_yaml, benchmark_id, progress, force_lock=force_lock)

    # Route based on schema: MASExperimentConfig.from_yaml raises ValueError
    # when 'experiment.mas' is absent — no heuristic needed.
    try:
        from mas.lab.lab.config import MASExperimentConfig as _MASExpCfg
        _MASExpCfg.from_yaml(experiment_yaml)  # validation only — re-parsed inside run_mas_benchmark
        _is_mas = True
    except ValueError:
        _is_mas = False

    if _is_mas:
        logger.info("MAS experiment schema detected — routing to MAS benchmark runner")
        return await run_mas_benchmark(
            experiment_yaml=experiment_yaml,
            progress=progress,
            dry_run=dry_run,
            max_runs=max_runs,
            limit_scenarios=limit_scenarios,
            single_run=single_run,
            flavour_name=flavour_name,
            infra_name=infra_name,
            force=force,
            trace_cache_dir=trace_cache_dir,
            data_cache_dir=data_cache_dir,
            output_dir=output_dir,
            strategy=strategy,
            step_overrides=step_overrides,
        )

    # Single-agent path — Makefile-like default
    if not force:
        result = run_manager.get_last_run_for_experiment(experiment_yaml)
        if result:
            meta, run_dir = result
            if meta.status == BenchmarkStatus.COMPLETED:
                logger.info(f"Benchmark already complete: {meta.short_id} — nothing to do")
                print(f"✅ Already complete ({meta.short_id}). Use --force to create a new run.")
                print(f"   Output: {run_dir}")
                run_manager.record_last_run(meta, run_dir)
                return True
            elif run_manager.can_resume(meta.benchmark_id):
                logger.info(f"Resuming latest run: {meta.short_id}")
                return await resume_benchmark(
                    run_manager, experiment_yaml, meta.benchmark_id, progress,
                    force_lock=force_lock
                )

    # Load config
    logger.info(f"Loading experiment: {experiment_yaml}")
    experiment = ExperimentConfig.from_yaml(experiment_yaml)
    
    logger.info(f"Experiment: {experiment.name}")
    logger.info(f"  Description: {experiment.description}")
    
    # Log variants (support both single and multi-scenario)
    if experiment.is_multi_scenario:
        logger.info(f"  Scenarios: {list(experiment.scenarios.keys())}")
    else:
        logger.info(f"  Scenarios: {list(experiment.agent.scenarios.keys())}")
    
    logger.info(f"  Flavours: {[f.name for f in experiment.flavours]}")
    logger.info(f"  Plots: {[p.name for p in experiment.plots]}")
    
    # Handle single-run flag
    if single_run:
        limit_scenarios = 1
        logger.info(f"  Single-run mode: executing 1 scenario only")
    
    # Calculate total scenarios
    if max_runs is not None:
        logger.info(f"  Overriding n_runs: {max_runs} (from YAML: {experiment.execution.get('n_runs', 1)})")
    
    if sample_scenarios is not None:
        logger.info(f"  Sampling {sample_scenarios} random scenarios")
    
    if limit_scenarios is not None:
        logger.info(f"  Limiting to first {limit_scenarios} scenarios")
    
    scenarios = experiment.generate_scenarios(
        max_runs=max_runs,
        limit_scenarios=limit_scenarios,
        sample_scenarios=sample_scenarios,
    )
    total_scenarios = len(scenarios)
    
    # Dry run mode - show what would be executed
    if dry_run:
        from mas.lab.benchmark import Dataset
        dataset = Dataset.from_yaml(experiment.dataset)
        
        n_runs_used = max_runs if max_runs is not None else experiment.execution.get("n_runs", 1)
        
        print("\n" + "="*80)
        print("DRY RUN - Configuration Validation")
        print("="*80)
        print(f"Experiment:     {experiment.name}")
        print(f"Description:    {experiment.description}")
        print(f"\nDataset:        {experiment.dataset}")
        print(f"  Items:        {len(dataset.items)}")
        
        if experiment.is_multi_scenario:
            print(f"\nScenarios:      {len(experiment.scenarios)}")
            for name in experiment.scenarios.keys():
                scenarios_list = list(experiment.scenarios[name].scenarios.keys())
                print(f"  {name}: {len(scenarios_list)} scenarios")
        else:
            print(f"\nScenarios:      {len(experiment.agent.scenarios)}")
            for scen_name in experiment.agent.scenarios.keys():
                print(f"  - {scen_name}")
        
        print(f"\nFlavours:       {len(experiment.flavours)}")
        for flavour in experiment.flavours:
            print(f"  - {flavour.name}")
        
        print(f"\nExecution:")
        print(f"  Runs per test: {n_runs_used}")
        print(f"  Parallel:      {experiment.execution.get('parallel_scenarios', 1)}")
        print(f"  Timeout:       {experiment.execution.get('timeout', 60)}s")
        
        # Show filters if applied
        if single_run:
            print(f"\nFilters Applied:")
            print(f"  Single-run mode: executing 1 scenario only")
        elif sample_scenarios or limit_scenarios:
            print(f"\nFilters Applied:")
            if sample_scenarios:
                print(f"  Sample:       {sample_scenarios} random scenarios")
            if limit_scenarios:
                print(f"  Limit:        First {limit_scenarios} scenarios")
        
        print(f"\nTotal Scenarios: {total_scenarios}")
        
        # Calculate breakdown
        n_scenarios = len(experiment.scenarios) if experiment.is_multi_scenario else len(experiment.agent.scenarios)
        n_flavours = len(experiment.flavours)
        n_items = len(dataset.items)
        
        print(f"  Formula:      {n_scenarios} scenarios × {n_flavours} flavours × {n_items} items × {n_runs_used} runs")
        
        # Estimate tokens (rough)
        avg_tokens_per_scenario = 3000  # Conservative estimate
        total_tokens_estimate = total_scenarios * avg_tokens_per_scenario
        cost_estimate = (total_tokens_estimate * 0.4 * 0.50 / 1_000_000) + (total_tokens_estimate * 0.6 * 1.50 / 1_000_000)
        
        print(f"\nEstimated Resources:")
        print(f"  Tokens:       ~{total_tokens_estimate:,} ({total_tokens_estimate/1_000_000:.2f}M)")
        print(f"  Cost:         ~${cost_estimate:.2f} (Gemini Pro pricing)")
        print(f"  Duration:     ~{total_scenarios * 5 / 60:.1f} min (assuming 5s/scenario)")
        
        print("\n" + "="*80)
        print("✓ Configuration valid - ready to run")
        print("="*80)
        print(f"\nTo execute: mas-lab benchmark run {experiment_yaml.name}")
        if max_runs:
            print(f"To test with 1 run: mas-lab benchmark run {experiment_yaml.name} --max-runs 1")
        print("\n")
        return True
    
    # Compute hierarchy counts
    _scenarios_set = set()
    _tests = set()
    for s in scenarios:
        _scenarios_set.add(s['scenario'])
        _tests.add((s['scenario'], s['dataset_item'].id))
    n_scenarios = len(_scenarios_set)
    n_tests = len(_tests)
    n_runs_per_test = experiment.execution.get("n_runs", 1)
    
    # Create benchmark run
    metadata, state, run_dir = run_manager.create_run(
        experiment_name=experiment.name,
        experiment_description=experiment.description,
        experiment_yaml_path=experiment_yaml,
        total_scenarios=total_scenarios,
    )
    metadata.n_scenarios = n_scenarios
    metadata.n_tests = n_tests
    metadata.n_runs_per_test = n_runs_per_test
    
    logger.info(f"Benchmark ID: {metadata.short_id}")
    logger.info(f"Run directory: {run_dir}")
    logger.info(f"  Hierarchy: {n_scenarios} scenarios × {n_tests // n_scenarios} items × {n_runs_per_test} runs = {total_scenarios} executions")
    
    # Setup scenario IDs in state
    scenario_ids = [s.get("scenario_id", f"{s['scenario']}_{s['flavour']}_{s['dataset_item'].id}_run{s['run_id']}") for s in scenarios]
    state.initialize_scenarios(scenario_ids)
    state.total_scenarios = len(scenario_ids)
    run_manager.save_state(run_dir, state)
    
    # Update metadata output paths
    metadata.results_file = str(run_dir / "results.csv")
    metadata.plots_dir = str(run_dir / "plots")
    run_manager.save_metadata(run_dir, metadata)

    # Record as last run (enables `show last`)
    run_manager.record_last_run(metadata, run_dir)

    # Create output directories
    (run_dir / "plots").mkdir(parents=True, exist_ok=True)
    
    # Acquire lock
    lock = BenchmarkLock(run_dir)
    try:
        lock.acquire(force=force_lock)
    except RuntimeError as e:
        logger.error(str(e))
        return False

    progress_tracker = ProgressTracker(enabled=progress)
    progress_tracker.start(total_scenarios)

    executor = BenchmarkExecutor(
        run_manager=run_manager,
        experiment=experiment,
        state=state,
        metadata=metadata,
        run_dir=run_dir,
        lock=lock,
        progress_tracker=progress_tracker,
    )
    results = await executor.run(scenarios)

    return await _post_process_results(
        results=results,
        run_manager=run_manager,
        experiment=experiment,
        run_dir=run_dir,
        metadata=metadata,
        progress_tracker=progress_tracker,
        n_scenarios=n_scenarios,
        n_tests=n_tests,
        n_runs_per_test=n_runs_per_test,
    )


def _generate_plots(df: "pd.DataFrame", experiment, plots_dir: Path, logger):
    """Generate all plots for a benchmark.
    
    Args:
        df: Results DataFrame
        experiment: Experiment configuration
        plots_dir: Directory to save plots
        logger: Logger instance
    """
    from plotnine import (
        ggplot, aes, 
        geom_bar, geom_boxplot, geom_point, geom_text, geom_errorbar, geom_blank,
        labs, theme_minimal, theme, element_text,
        scale_y_continuous, coord_cartesian
    )
    import numpy as np
    
    plots_dir.mkdir(parents=True, exist_ok=True)
    
    # Get config for confidence intervals
    show_ci = experiment.execution.get("show_confidence_interval", True)
    
    for plot_spec in experiment.plots:
        plot_name = plot_spec.name
        logger.info(f"Generating plot: {plot_name}")
        
        try:
            if plot_name == "latency_by_scenario":
                # Bar plot with confidence intervals
                scenario_stats_plot = df.groupby("scenario", as_index=False).agg({
                    "latency_ms": ["mean", "std", "count"]
                })
                scenario_stats_plot.columns = ["scenario", "mean", "std", "count"]
                scenario_stats_plot["ci"] = 1.96 * scenario_stats_plot["std"] / np.sqrt(scenario_stats_plot["count"])
                scenario_stats_plot["ymin"] = scenario_stats_plot["mean"] - scenario_stats_plot["ci"]
                scenario_stats_plot["ymax"] = scenario_stats_plot["mean"] + scenario_stats_plot["ci"]
                
                plot = (
                    ggplot(scenario_stats_plot, aes(x='scenario', y='mean')) +
                    geom_bar(stat='identity', fill='steelblue', alpha=0.7) +
                    (geom_errorbar(aes(ymin='ymin', ymax='ymax'), width=0.3) if show_ci else geom_blank()) +
                    labs(title="Latency by Scenario", 
                         x="Scenario", y="Latency (ms)") +
                    theme_minimal() +
                    theme(axis_text_x=element_text(angle=45, hjust=1))
                )
                
            elif plot_name == "success_by_scenario":
                # Success rate (convert bool to numeric)
                scenario_success = df.groupby("scenario", as_index=False).agg({
                    "success": lambda x: (x.astype(int).mean() * 100)
                })
                scenario_success.columns = ["scenario", "success_rate"]
                
                plot = (
                    ggplot(scenario_success, aes(x='scenario', y='success_rate')) +
                    geom_bar(stat='identity', fill='forestgreen', alpha=0.7) +
                    coord_cartesian(ylim=(0, 105)) +
                    labs(title="Success Rate by Scenario", 
                         x="Scenario", y="Success Rate (%)") +
                    theme_minimal() +
                    theme(axis_text_x=element_text(angle=45, hjust=1))
                )
                
            elif plot_name == "pattern_comparison":
                # Extract pattern type from variant name
                df_plot = df.copy()
                df_plot["pattern_type"] = df_plot["scenario"].str.split("_").str[0]
                
                plot = (
                    ggplot(df_plot, aes(x='pattern_type', y='latency_ms')) +
                    geom_boxplot(fill='lightblue', alpha=0.7) +
                    labs(title="Latency Distribution by Pattern Type",
                         x="Pattern Type", y="Latency (ms)") +
                    theme_minimal()
                )
                
            elif plot_name == "pareto_frontier":
                # Latency vs Success
                scenario_stats_pareto = df.groupby("scenario", as_index=False).agg({
                    "latency_ms": "mean",
                    "success": lambda x: x.astype(int).mean() * 100
                })
                scenario_stats_pareto.columns = ["scenario", "latency_ms", "success_rate"]
                
                plot = (
                    ggplot(scenario_stats_pareto, aes(x='latency_ms', y='success_rate')) +
                    geom_point(size=3, alpha=0.6, color='steelblue') +
                    geom_text(aes(label='scenario'), size=8, alpha=0.7, 
                             nudge_x=0.05, nudge_y=0.5) +
                    labs(title="Pareto Frontier: Latency vs Success",
                         x="Latency (ms)", y="Success Rate (%)") +
                    theme_minimal()
                )
            else:
                logger.warning(f"  Unknown plot type: {plot_name}")
                continue
            
            plot_path = plots_dir / f"{plot_name}.svg"
            plot.save(plot_path, format='svg', width=12, height=6, dpi=150, verbose=False)
            
            logger.info(f"  Saved: {plot_path}")
            
        except Exception as e:
            logger.error(f"  Failed to generate {plot_name}: {e}")
            import traceback
            traceback.print_exc()


def list_command(args) -> int:
    """List all benchmark runs."""
    run_manager = BenchmarkRunManager(
        benchmarks_root=_resolve_run_manager_dir(getattr(args, "output_dir", None))
    )
    
    # Get filter
    status_filter = None
    if args.status:
        try:
            status_filter = BenchmarkStatus(args.status)
        except ValueError:
            logger.error(f"Invalid status: {args.status}")
            logger.info(f"Valid statuses: {', '.join(s.value for s in BenchmarkStatus)}")
            return 1
    
    # List runs
    runs = run_manager.list_runs(status_filter=status_filter, limit=args.limit)

    # Filter by experiment YAML path
    experiment_filter: Path | None = getattr(args, "experiment", None)
    if experiment_filter is not None:
        _exp_resolved = str(experiment_filter.resolve())
        runs = [r for r in runs if r.experiment_yaml_path == _exp_resolved]
    
    if not runs:
        print("No benchmark runs found")
        return 0
    
    # Get output format
    output_format = getattr(args, "format", "simple")
    
    # Convert runs to dict format
    status_emoji = {
        BenchmarkStatus.RUNNING: "🔄",
        BenchmarkStatus.COMPLETED: "✅",
        BenchmarkStatus.FAILED: "❌",
        BenchmarkStatus.INTERRUPTED: "⏸️",
    }
    
    data = []
    for run_info in runs:
        emoji = status_emoji.get(run_info.status, "❓")
        # Build hierarchy string: "12 × 60 × 3 = 180"
        if run_info.n_scenarios:
            n_items = run_info.n_tests // max(run_info.n_scenarios, 1)
            hierarchy = f"{run_info.n_scenarios}×{n_items}×{run_info.n_runs_per_test}"
        else:
            hierarchy = "-"
        # Use name if present, otherwise experiment name
        display_name = run_info.name if run_info.name else run_info.experiment_name[:30]
        # Format tags
        tags_str = ", ".join(run_info.tags) if run_info.tags else "-"
        data.append({
            "status_icon": emoji,
            "id": run_info.short_id,
            "timestamp": run_info.timestamp.strftime("%Y-%m-%d %H:%M:%S"),
            "experiment": display_name[:30],
            "tags": tags_str[:20],  # Truncate long tag lists
            "status": run_info.status.value,
            "scenarios": str(run_info.n_scenarios) if run_info.n_scenarios else "-",
            "tests": str(run_info.n_tests) if run_info.n_tests else "-",
            "runs": f"{run_info.completed_scenarios}/{run_info.total_scenarios}",
        })
    
    # Format output
    columns = ["status_icon", "id", "timestamp", "experiment", "tags", "status", "scenarios", "tests", "runs"]
    headers = {
        "status_icon": "",
        "id": "ID",
        "timestamp": "Timestamp",
        "experiment": "Experiment",
        "tags": "Tags",
        "status": "Status",
        "scenarios": "Scenarios",
        "tests": "Tests",
        "runs": "Runs",
    }
    
    output = format_table(data, format=output_format, columns=columns, headers=headers)
    print(output)
    
    # Add summary footer (only for table formats)
    if output_format in ["simple", "plain", "grid", "pipe", "markdown"]:
        print(f"\nTotal: {len(runs)} runs")
        if status_filter:
            print(f"Filter: status={status_filter.value}")
    
    return 0


# ---------------------------------------------------------------------------
# show_command helpers
# ---------------------------------------------------------------------------

def _show_plots(metadata, run_dir: Path) -> int:
    """List plot files for a benchmark run."""
    plots_dir = Path(metadata.plots_dir) if metadata.plots_dir else run_dir / "plots"
    if not plots_dir.exists():
        print(f"No plots directory found at: {plots_dir}")
        print("Run the benchmark first, or generate plots with:")
        print(f"  mas-lab benchmark pipeline run <pipeline.yaml>")
        return 1

    files = sorted(plots_dir.rglob("*"))
    files = [f for f in files if f.is_file()]
    if not files:
        print(f"Plots directory is empty: {plots_dir}")
        return 1

    print(f"Plots in {plots_dir}:")
    for f in files:
        print(f"  {f}")
    return 0


def _show_events_traces(run_dir: Path) -> int:
    """List per-run event trace files (traces/events.jsonl)."""
    runs_dir = run_dir / "runs"
    if not runs_dir.exists():
        print(f"No runs directory found at: {runs_dir}")
        return 1

    traces = sorted(runs_dir.glob("*/traces/events.jsonl"))
    if not traces:
        print(f"No event traces found under: {runs_dir}")
        return 1

    print(f"Event traces ({len(traces)} run(s)):")
    for t in traces:
        rel = t.relative_to(run_dir)
        size = t.stat().st_size
        print(f"  {rel}  ({size:,} bytes)")
    return 0


def _show_otel_traces(run_dir: Path) -> int:
    """List OTel span files written by the Docker collector."""
    otel_dir = run_dir / "otel"
    if not otel_dir.exists():
        print(f"No OTel traces directory found at: {otel_dir}")
        print("OTel spans are only collected when the flavour uses ioa_observe backend.")
        return 1

    files = sorted(otel_dir.rglob("*"))
    files = [f for f in files if f.is_file()]
    if not files:
        print(f"OTel directory is empty: {otel_dir}")
        return 1

    print(f"OTel traces in {otel_dir}:")
    for f in files:
        size = f.stat().st_size
        print(f"  {f}  ({size:,} bytes)")
    return 0


def show_command(args) -> int:
    """Show details of a benchmark run."""
    run_manager = BenchmarkRunManager(
        benchmarks_root=_resolve_run_manager_dir(getattr(args, "output_dir", None))
    )

    # Handle "last" / "latest" as alias for most-recent run
    if args.benchmark_id in ("last", "latest"):
        result = run_manager.get_last_run()
        if not result:
            logger.error("No benchmark runs found.")
            return 1
    else:
        result = run_manager.get_run(args.benchmark_id)
        if not result:
            logger.error(f"Benchmark run not found: {args.benchmark_id}")
            return 1

    metadata, run_dir = result

    # Dispatch on 'what' (default: info)
    what = getattr(args, "what", "info") or "info"

    if what == "plots":
        return _show_plots(metadata, run_dir)

    if what == "events-trace":
        return _show_events_traces(run_dir)

    if what == "otel-traces":
        return _show_otel_traces(run_dir)

    # -- default: info --

    # Get verbose flag (default: False)
    verbose = getattr(args, "verbose", False)

    # Resolve trace-cache dir (CLI > env var > default)
    trace_cache_dir = _get_trace_cache_dir(explicit=getattr(args, "trace_cache_dir", None))

    # Print details (concise by default, full with --verbose)
    print(run_manager.format_run_details(metadata, run_dir, verbose=verbose,
                                         trace_cache_root=trace_cache_dir))
    
    # Only show detailed info in verbose mode
    if verbose:
        # Show hierarchy
        if metadata.n_scenarios:
            n_items = metadata.n_tests // max(metadata.n_scenarios, 1)
            print()
            print("Hierarchy:")
            print(f"  Scenarios:  {metadata.n_scenarios}")
            print(f"  Tests:      {metadata.n_tests} (scenario × item)")
            print(f"  Runs:       {metadata.n_runs_per_test} per test = {metadata.total_scenarios} total")
            print(f"  Formula:    {metadata.n_scenarios} × {n_items} × {metadata.n_runs_per_test} = {metadata.total_scenarios}")
        
        # Show state if available
        state = run_manager.load_state(run_dir)
        if state:
            print()
            print("State:")
            print(f"  Pending:    {state.pending_count}")
            print(f"  Completed:  {state.completed_count}")
            print(f"  Successful: {state.success_count}")
            print(f"  Failed:     {state.failed_count}")
        
        # Show results summary if available
        results_path = run_dir / "results.csv"
        if results_path.exists():
            try:
                import pandas as pd
                df = pd.read_csv(results_path)
                if len(df) > 0:
                    print()
                    _print_benchmark_summary(
                        df,
                        n_scenarios=metadata.n_scenarios or df["scenario"].nunique(),
                        n_tests=metadata.n_tests or df.groupby(["scenario", "item_id"]).ngroups,
                        n_runs_per_test=metadata.n_runs_per_test or df["run_id"].nunique(),
                    )
            except Exception as e:
                logger.debug(f"Could not load results: {e}")
    
    # Show resume hint if interrupted (all modes)
    if run_manager.can_resume(metadata.benchmark_id):
        print()
        print(f"⏸️  This run can be resumed with:")
        print(f"   mas-lab benchmark run <yaml> --benchmark-id {metadata.short_id} --resume")
    
    return 0


# ---------------------------------------------------------------------------
# show_artifact_by_id_command — look up a single artifact by its short hash
# ---------------------------------------------------------------------------

def show_artifact_by_id_command(args) -> int:
    """Find an artifact anywhere in the lab tree by its 8-char SHA-256 prefix."""
    import hashlib as _hlib

    art_id: str = args.artifact_id.lower()
    search_root = Path(getattr(args, "search_root", ".")).resolve()

    # Collect experiment YAMLs (same logic as show_lab_tree_command)
    exp_yamls: list = []
    direct = search_root / "experiment.yaml"
    if direct.exists():
        exp_yamls = [direct]
    else:
        exp_yamls = sorted(search_root.glob("*/experiment.yaml"))
    if not exp_yamls:
        logger.error(f"No experiment.yaml found under {search_root}")
        return 1

    from mas.lab.lab.config import MASExperimentConfig
    from mas.lab.artifacts import classify_file as _classify_file

    def _data_dir_for(exp_yaml: "Path") -> "Path | None":
        try:
            exp = MASExperimentConfig.from_yaml(exp_yaml)
        except Exception:
            return None
        dd = getattr(exp, "output_dir", None)
        if dd and dd.exists():
            csv = dd / "results.csv"
            if csv.exists() and csv.stat().st_size > 150:
                return dd
        # legacy fallback
        if exp.name:
            try:
                from mas.lab import paths as _paths
                fb = _paths.labs_root() / exp.name
                if fb.exists():
                    return fb
            except Exception:
                pass
        return dd if (dd and dd.exists()) else None

    for exp_yaml in exp_yamls:
        dd = _data_dir_for(exp_yaml)
        if dd is None:
            continue
        for fpath in sorted(dd.rglob("*")):
            if not fpath.is_file():
                continue
            try:
                fhash = _hlib.sha256(fpath.read_bytes()).hexdigest()[:8]
            except Exception:
                continue
            if fhash != art_id:
                continue
            # Found — print details
            ft = _classify_file(fpath)
            try:
                display_path = "~/" + str(fpath.relative_to(Path.home()))
            except ValueError:
                display_path = str(fpath)
            size_kb = fpath.stat().st_size / 1024
            exp_label = exp_yaml.parent.name
            try:
                _exp = MASExperimentConfig.from_yaml(exp_yaml)
                exp_name = _exp.name
            except Exception:
                exp_name = "?"
            print(f"artifact  {art_id}")
            print(f"  type:  [{ft.abbrev}] {ft.label}")
            print(f"  file:  {fpath.name}")
            print(f"  path:  {display_path}")
            print(f"  size:  {size_kb:.1f} KB")
            print(f"  exp:   {exp_label}  [{exp_name}]")
            if ft.description:
                print(f"  desc:  {ft.description}")
            if ft.produced_by:
                print(f"  from:  {', '.join(ft.produced_by)}")
            return 0

    logger.error(f"No artifact found with id '{art_id}' under {search_root}")
    return 1


# ---------------------------------------------------------------------------
# show_lab_tree_command — recursive lab/experiment tree view
# ---------------------------------------------------------------------------

def show_lab_tree_command(args) -> int:
    """Show a lab or experiment directory as a hierarchical tree.

    Verbosity levels:
      0 (default) — structure only: scenarios + item/run counts
      1 (-v)       — + final output artifacts (results.csv, figures)
      2 (-vv)      — + intermediate artifacts (.cache fingerprints, metrics.json)
      3 (-vvv)     — + pipeline DAG with artifact lineage and provenance
    """
    target = Path(args.target).resolve()
    verbose: int = getattr(args, "verbose", 0)
    scenario_filter: "str | None" = getattr(args, "scenario", None)
    item_filter: "str | None" = getattr(args, "item", None)
    run_filter: "int | None" = getattr(args, "run_idx", None)
    artifact_type_filter: "str | None" = getattr(args, "artifact_type", None)
    artifacts_only: bool = getattr(args, "artifacts_only", False)
    # depth controls how many levels of the tree are expanded.
    # Map named levels → integer for easy comparison:
    #   exp=1  scenario=2 (default)  item=3  run=4
    _DEPTH_MAP = {"exp": 1, "experiment": 1, "scenario": 2, "item": 3, "run": 4}
    depth_str: "str | None" = getattr(args, "depth", None)
    depth_int: int = _DEPTH_MAP.get(depth_str or "scenario", 2)
    # artifacts_only implies at least -v
    if artifacts_only and verbose < 1:
        verbose = 1

    # Collect experiment YAML files under target
    exp_yamls: list = []
    if target.is_dir():
        direct = target / "experiment.yaml"
        if direct.exists():
            exp_yamls = [direct]
        else:
            exp_yamls = sorted(target.glob("*/experiment.yaml"))
    elif target.suffix == ".yaml" and target.exists():
        exp_yamls = [target]

    if not exp_yamls:
        logger.error(f"No experiment.yaml found under {target}")
        return 1

    # Display root label
    _cwd = Path.cwd()
    try:
        display_root = str(target.relative_to(_cwd))
    except ValueError:
        display_root = str(target)

    multi = len(exp_yamls) > 1
    if multi:
        print(f"{display_root}/")

    for i, exp_yaml in enumerate(exp_yamls):
        is_last = i == len(exp_yamls) - 1
        _render_exp_tree(
            exp_yaml=exp_yaml,
            verbose=verbose,
            depth=depth_int,
            scenario_filter=scenario_filter,
            item_filter=item_filter,
            run_filter=run_filter,
            artifact_type_filter=artifact_type_filter,
            artifacts_only=artifacts_only,
            prefix="└── " if (multi and is_last) else ("├── " if multi else ""),
            child_prefix="    " if (multi and is_last) else ("│   " if multi else ""),
        )

    return 0


def _render_exp_tree(
    exp_yaml: "Path",
    verbose: int,
    depth: int,
    scenario_filter: "str | None",
    item_filter: "str | None",
    run_filter: "int | None",
    artifact_type_filter: "str | None",
    artifacts_only: bool,
    prefix: str,
    child_prefix: str,
) -> None:
    """Render one experiment subtree."""
    import json as _json

    from mas.lab.lab.config import MASExperimentConfig

    # Load experiment config
    try:
        exp = MASExperimentConfig.from_yaml(exp_yaml)
    except Exception as e:
        print(f"{prefix}{exp_yaml.parent.name}/  [config error: {e}]")
        return

    exp_dir_name = exp_yaml.parent.name
    data_dir: "Path | None" = getattr(exp, "output_dir", None)

    def _has_results(d: "Path | None") -> bool:
        if d is None or not d.exists():
            return False
        csv = d / "results.csv"
        if not csv.exists():
            return False
        # A header-only CSV is ~100 bytes; require at least one data row.
        if csv.stat().st_size < 150:
            return False
        try:
            import pandas as _pd0
            return len(_pd0.read_csv(csv)) > 0
        except Exception:
            return csv.stat().st_size > 150

    # If the canonical output_dir has no results, fall back to legacy path:
    # experiments run before the lab-name prefix was introduced land at
    # labs_root/<experiment_name> instead of labs_root/<lab_name>/<experiment_name>.
    if not _has_results(data_dir) and exp.name:
        try:
            from mas.lab import paths as _paths
            _fallback = _paths.labs_root() / exp.name
            if _fallback != data_dir and _has_results(_fallback):
                data_dir = _fallback
        except Exception:
            pass

    # Resolve status / row count
    legacy_note = ""
    if data_dir and data_dir.exists():
        results_csv = data_dir / "results.csv"
        if results_csv.exists():
            try:
                import pandas as _pd
                n_rows = len(_pd.read_csv(results_csv))
                canonical = getattr(exp, "output_dir", None)
                if canonical and data_dir != canonical:
                    legacy_note = f"  ⚠ legacy path: {data_dir.name}"
                status_str = f"✓  {n_rows} rows"
            except Exception:
                status_str = "✓  (results.csv present)"
        else:
            status_str = "⚑  no results.csv"
    else:
        status_str = "○  not run"

    print(f"{prefix}{exp_dir_name}/  [{exp.name}]  {status_str}{legacy_note}")

    if data_dir is None or not data_dir.exists():
        return

    # Reserved top-level dir names that are not scenarios
    _NON_SCENARIO_DIRS = {"results", "plots", "runs", "otel", "traces"}

    # Collect scenario directories (skip hidden + reserved names)
    scenarios = sorted(
        d for d in data_dir.iterdir()
        if d.is_dir() and not d.name.startswith(".") and d.name not in _NON_SCENARIO_DIRS
    )
    if scenario_filter:
        scenarios = [s for s in scenarios if scenario_filter in s.name]

    # Sections to render: scenarios + optional artifacts + optional pipeline DAG
    _has_pipeline = verbose >= 3 and bool(getattr(exp, "pipeline", []))
    n_sections = len(scenarios) + (1 if verbose >= 1 else 0) + (1 if _has_pipeline else 0)

    if not artifacts_only and depth >= 2:
        for j, sc_dir in enumerate(scenarios):
            is_last_sc = (j == len(scenarios) - 1) and (verbose < 1)
            sc_prefix = child_prefix + ("└── " if is_last_sc else "├── ")
            sc_child = child_prefix + ("    " if is_last_sc else "│   ")

            # Collect item directories
            items = sorted(
                d for d in sc_dir.iterdir()
                if d.is_dir() and not d.name.startswith(".")
            )
            if item_filter:
                items = [it for it in items if item_filter in it.name]

            # Summarise runs for compact display
            item_summaries = []
            for it_dir in items:
                runs = sorted(
                    d for d in it_dir.iterdir()
                    if d.is_dir() and d.name.startswith("r")
                )
                if run_filter is not None:
                    runs = [r for r in runs if r.name == f"r{run_filter}"]

                statuses = []
                for r in runs:
                    metrics_path = r / "metrics.json"
                    if metrics_path.exists():
                        try:
                            info = _json.loads(metrics_path.read_text())
                            rq = info.get("run_quality", {})
                            s = rq.get("status", "?")
                            statuses.append("✓" if s == "ok" else "✗")
                        except Exception:
                            statuses.append("?")
                    elif (r / "run_info.json").exists() or (r / ".run_ref").exists():
                        statuses.append("✓")
                    else:
                        statuses.append("○")

                # Strip "item" prefix for display
                name = it_dir.name
                if name.startswith("item"):
                    name = name[4:]
                item_summaries.append((name, statuses))

            n_items = len(item_summaries)
            n_runs = max((len(s) for _, s in item_summaries), default=0)
            print(f"{sc_prefix}{sc_dir.name}/  ({n_items} items × {n_runs} runs)")

            # Expand items only when explicitly requested (filter or --depth item/run)
            if item_filter or run_filter is not None or depth >= 3:
                for k, (it_name, run_statuses) in enumerate(item_summaries):
                    is_last_it = k == len(item_summaries) - 1
                    it_prefix = sc_child + ("└── " if is_last_it else "├── ")
                    runs_str = "  ".join(
                        f"r{ri + 1}{s}" for ri, s in enumerate(run_statuses)
                    )
                    print(f"{it_prefix}{it_name}  {runs_str}")

    # Artifacts section
    if verbose >= 1:
        from mas.lab.artifacts import classify_file as _classify_file

        arts_is_last = not _has_pipeline
        arts_prefix = child_prefix + ("└── " if arts_is_last else "├── ")
        arts_child  = child_prefix + ("    " if arts_is_last else "│   ")

        # ----------------------------------------------------------------
        # Helpers
        # ----------------------------------------------------------------
        import hashlib as _hashlib

        def _artifact_id(p: "Path") -> str:
            try:
                return _hashlib.sha256(p.read_bytes()).hexdigest()[:8]
            except Exception:
                return "--------"

        def _fmt_path(p: "Path") -> str:
            try:
                return "~/" + str(p.relative_to(Path.home()))
            except ValueError:
                return str(p)

        # Build provenance map: filename → producing step name
        _provenance: dict[str, str] = {}
        for _step in getattr(exp, "pipeline", []):
            _sname = getattr(_step, "name", None) or getattr(_step, "type", "")
            _stype = getattr(_step, "type", "")
            _scfg  = getattr(_step, "config", {}) or {}
            for _key in ("output", "output_file"):
                _out = _scfg.get(_key, "")
                if _out and not str(_out).startswith("@"):
                    _provenance[Path(str(_out)).name] = _sname
            _schema_out = _PIPELINE_ARTIFACT_SCHEMA.get(_stype, {}).get("outputs", [])
            for _out_entry in _schema_out:
                if len(_out_entry) >= 5:
                    _, _, _cfg_k, _tmpl, _glob = _out_entry
                    if _glob and "." in _glob:
                        _provenance[_glob.lstrip("*/")] = _sname

        def _prov(p: "Path") -> str:
            fname = p.name
            note  = _provenance.get(fname, "")
            if not note:
                for k, v in _provenance.items():
                    if fname == k or fname.endswith(k.lstrip("*")):
                        note = v
                        break
            return f" ← {note}" if note else ""

        # Types that are implementation details, not user-facing artefacts
        _SKIP_TYPES = {"Ref", "FP"}

        _type_filter = artifact_type_filter

        # ----------------------------------------------------------------
        # Collect flat (experiment-level) artifacts
        # ----------------------------------------------------------------
        _flat_src: list = []  # (Path, info_str)

        results_csv = data_dir / "results.csv"
        if results_csv.exists():
            _size_kb = results_csv.stat().st_size / 1024
            try:
                import pandas as _pd2
                _n_rows = len(_pd2.read_csv(results_csv))
                _flat_src.append((results_csv, f"{_n_rows} rows, {_size_kb:.1f} KB"))
            except Exception:
                _flat_src.append((results_csv, f"{_size_kb:.1f} KB"))

        results_dir = data_dir / "results"
        if results_dir.exists():
            for _f in sorted(results_dir.iterdir()):
                if _f.is_file() and not _f.name.startswith("."):
                    _flat_src.append((_f, f"{_f.stat().st_size / 1024:.1f} KB"))

        if verbose >= 2:
            _cache_dir = data_dir / ".cache"
            if _cache_dir.exists():
                for _f in sorted(_cache_dir.iterdir()):
                    if _f.is_file():
                        _flat_src.append((_f, ""))

        # ----------------------------------------------------------------
        # Discover per-run structure from a representative run
        # ----------------------------------------------------------------
        _NON_SC = {"results", "plots", "runs", "otel", "traces"}
        _repr_run_dir: "Path | None" = None
        _per_run_files: list = []
        _n_runs_total: int = 0

        for _sc_d in sorted(data_dir.iterdir()):
            if not _sc_d.is_dir() or _sc_d.name.startswith(".") or _sc_d.name in _NON_SC:
                continue
            for _it_d in sorted(_sc_d.iterdir()):
                if not _it_d.is_dir() or _it_d.name.startswith("."):
                    continue
                for _r_d in sorted(_it_d.iterdir()):
                    if not _r_d.is_dir() or _r_d.name.startswith("."):
                        continue
                    _n_runs_total += 1
                    if _repr_run_dir is None:
                        _repr_run_dir = _r_d
                        _per_run_files = sorted(
                            _fp.name for _fp in _r_d.iterdir() if _fp.is_file()
                        )

        # ----------------------------------------------------------------
        # Build row lists: ("art", name, art_id, type_abbrev, info_str)
        # ----------------------------------------------------------------
        _flat_rows: list = []
        for _ap, _ai in _flat_src:
            _ft = _classify_file(_ap)
            if _ft.abbrev in _SKIP_TYPES:
                continue
            if _type_filter and _ft.abbrev.lower() != _type_filter.lower():
                continue
            _flat_rows.append((_ap.name, _artifact_id(_ap), _ft.abbrev,
                                f"{_ai}{_prov(_ap)}" if _ai else _prov(_ap).lstrip(),
                                _fmt_path(_ap)))

        _pr_rows: list = []
        if _repr_run_dir is not None:
            for _fname in _per_run_files:
                _fpath = _repr_run_dir / _fname
                if not _fpath.is_file():
                    continue
                _ft = _classify_file(_fpath)
                if _ft.abbrev in _SKIP_TYPES:
                    continue
                if _type_filter and _ft.abbrev.lower() != _type_filter.lower():
                    continue
                _size_s = f"{_fpath.stat().st_size / 1024:.1f} KB"
                _pr_rows.append((_fname, _artifact_id(_fpath), _ft.abbrev,
                                  f"{_size_s}{_prov(_fpath)}",
                                  _fmt_path(_fpath)))

        has_per_run = bool(_repr_run_dir) and (bool(_pr_rows) or not _type_filter)

        # ----------------------------------------------------------------
        # Compute column widths across ALL rows (flat + per-run sub-rows)
        # ----------------------------------------------------------------
        _ID_W = 8
        _all_type_abbrevs = [r[2] for r in _flat_rows] + [r[2] for r in _pr_rows]
        _TYPE_W = max((len(t) for t in _all_type_abbrevs), default=6)

        # col1 = tree-art prefix + filename; compute max length
        _arts_indent = len(arts_child) + 4      # "├── " = 4 chars
        _pr_indent   = len(arts_child) + 4 + 4  # "    " + "├── " (child of [per-run ×N])
        _pr_hdr_len  = _arts_indent + len(f"[per-run × {_n_runs_total}]")
        _col1_lengths = (
            [_arts_indent + len(r[0]) for r in _flat_rows]
            + [_pr_indent  + len(r[0]) for r in _pr_rows]
            + ([_pr_hdr_len] if has_per_run else [])
        )
        _COL1_W = max(_col1_lengths, default=_arts_indent + 20) + 2

        def _print_row(col1: str, art_id: str, type_abbrev: str, info: str) -> None:
            _id_s   = f"{art_id:<{_ID_W}}"   if art_id   else " " * _ID_W
            _type_s = f"{type_abbrev:<{_TYPE_W}}" if type_abbrev else " " * _TYPE_W
            _info_s = f"  {info}" if info else ""
            print(f"{col1:<{_COL1_W}}  {_id_s}  {_type_s}{_info_s}")

        # ----------------------------------------------------------------
        # Print
        # ----------------------------------------------------------------
        print(f"{arts_prefix}[artifacts]")

        for _ridx, (_name, _aid, _type, _info, _path) in enumerate(_flat_rows):
            _is_last = (_ridx == len(_flat_rows) - 1) and not has_per_run
            _cont    = arts_child + ("    " if _is_last else "│   ")
            _tree    = arts_child + ("└── " if _is_last else "├── ")
            _print_row(f"{_tree}{_name}", _aid, _type, _info)
            print(f"{_cont}  {_path}")

        if has_per_run:
            pr_prefix = arts_child + "└── "
            pr_child  = arts_child + "    "
            _sc_dirs  = [d for d in data_dir.iterdir()
                         if d.is_dir() and not d.name.startswith(".") and d.name not in _NON_SC]
            _n_sc    = len(_sc_dirs)
            _n_items = max((sum(1 for d in s.iterdir() if d.is_dir() and not d.name.startswith("."))
                            for s in _sc_dirs), default=0)
            _n_r     = max((_n_runs_total // (_n_sc * _n_items)) if (_n_sc * _n_items) else 0, 1)

            _pr_hdr_col1 = f"{pr_prefix}[per-run \u00d7 {_n_runs_total}]"
            _pr_hdr_info = f"{_n_sc} scenarios \u00d7 {_n_items} items \u00d7 {_n_r} runs"
            _print_row(_pr_hdr_col1, "", "", _pr_hdr_info)

            # At -vv show the path pattern and a concrete example
            if verbose >= 2:
                _base = _fmt_path(data_dir)
                print(f"{pr_child}  pattern: {_base}/<scenario>/item<id>/r<N>/")
                print(f"{pr_child}  example: {_fmt_path(_repr_run_dir)}")

            for _ridx, (_name, _aid, _type, _info, _path) in enumerate(_pr_rows):
                _is_last = _ridx == len(_pr_rows) - 1
                _cont    = pr_child + ("    " if _is_last else "\u2502   ")
                _tree    = pr_child + ("\u2514\u2500\u2500 " if _is_last else "\u251c\u2500\u2500 ")
                _print_row(f"{_tree}{_name}", _aid, _type, _info)
                print(f"{_cont}  {_path}")

    # Pipeline DAG section (verbose >= 3)
    if _has_pipeline:
        _render_pipeline_dag(
            steps=exp.pipeline,
            data_dir=data_dir,
            prefix=child_prefix + "└── ",
            child_prefix=child_prefix + "    ",
        )


# ---------------------------------------------------------------------------
# _render_pipeline_dag — show pipeline step DAG with artifact lineage (-vvv)
# ---------------------------------------------------------------------------

# Artifact descriptors:
#   inputs:  (label, materialized, glob_pattern_for_count | None)
#   outputs: (label, materialized, config_key | None, default_template | None, glob_pat | None)
_PIPELINE_ARTIFACT_SCHEMA: dict = {
    "eval_mce": {
        "inputs":  [("events.jsonl per run", False, None)],
        "outputs": [("metrics.json per run", True, None, None, "**/metrics.json")],
    },
    "eval_mce_batch": {
        "inputs":  [("events.jsonl per run", False, None)],
        "outputs": [("metrics.json per run", True, None, None, "**/metrics.json")],
    },
    "eval_batch": {
        "inputs":  [("events.jsonl per run", False, None)],
        "outputs": [("metrics.json per run", True, None, None, "**/metrics.json")],
    },
    "collect_metrics": {
        "inputs":  [("metrics.json per run", True, "**/metrics.json")],
        "outputs": [("results.csv", True, "output", "{output_dir}/results.csv", None)],
    },
    "to_dataframe": {
        "inputs":  [("metrics.json per run", True, "**/metrics.json")],
        "outputs": [("data.csv", True, "output", "{output_dir}/data.csv", None)],
    },
    "join_dataframe": {
        "inputs":  [("data.csv", True, None)],
        "outputs": [("joined.csv", True, "output", "{output_dir}/joined.csv", None)],
    },
    "plotnine": {
        "inputs":  [("results.csv", True, None)],
        "outputs": [("figure", True, "output", None, None)],
    },
    "metrics_comparison_plot": {
        "inputs":  [("results.csv", True, None)],
        "outputs": [("comparison.png", True, "output", "{output_dir}/comparison.png", None)],
    },
    "normalize_events": {
        "inputs":  [("raw run dirs", False, None)],
        "outputs": [("events.jsonl per run", True, None, None, "**/events.jsonl")],
    },
    "normalize_otel": {
        "inputs":  [("OTLP spans (in-memory)", False, None)],
        "outputs": [("events.jsonl per run", True, None, None, "**/events.jsonl")],
    },
    "normalize_observe": {
        "inputs":  [("observe data (in-memory)", False, None)],
        "outputs": [("events.jsonl per run", True, None, None, "**/events.jsonl")],
    },
}


def _render_pipeline_dag(
    steps: list,
    data_dir: "Path",
    prefix: str,
    child_prefix: str,
) -> None:
    """Render the pipeline DAG with artifact lineage at -vvv verbosity.

    Legend:
      ●  materialized artifact (written to disk / already exists)
      ○  virtual artifact (in-memory / not directly persisted by this step)
      ←  input consumed by step
      →  output produced by step
    """

    def _subst(s: str) -> str:
        return s.replace("{output_dir}", str(data_dir))

    def _fmt_path(p: "Path") -> str:
        try:
            return "~/" + str(p.relative_to(Path.home()))
        except ValueError:
            return str(p)

    def _file_info(p: "Path") -> str:
        if not p.exists():
            return "missing"
        size_kb = p.stat().st_size / 1024
        if p.suffix == ".csv" and size_kb > 0:
            try:
                import pandas as _pd3
                n = len(_pd3.read_csv(p))
                return f"{n} rows, {size_kb:.1f} KB"
            except Exception:
                pass
        return f"{size_kb:.1f} KB"

    print(f"{prefix}[pipeline]  legend: ● materialized  ○ virtual  ← in  → out")

    for i, step in enumerate(steps):
        is_last = i == len(steps) - 1
        step_pfx   = child_prefix + ("└── " if is_last else "├── ")
        step_child = child_prefix + ("    " if is_last else "│   ")

        step_name  = step.name or step.type
        scope_note = f"  scope:{step.scope}" if getattr(step, "scope", "") else (
            "  per-scenario" if getattr(step, "per_scenario", False) else ""
        )
        deps_note  = f"  ← {', '.join(step.depends_on)}" if getattr(step, "depends_on", []) else ""
        print(f"{step_pfx}{step_name}  [{step.type}]{scope_note}{deps_note}")

        schema  = _PIPELINE_ARTIFACT_SCHEMA.get(step.type, {})
        cfg     = getattr(step, "config", {}) or {}
        lines: list[str] = []

        # Inputs
        for label, materialized, glob_pat in schema.get("inputs", []):
            sym  = "●" if materialized else "○"
            note = "" if materialized else "  (virtual)"
            if glob_pat and data_dir:
                count     = sum(1 for _ in data_dir.rglob(glob_pat))
                count_str = f"  ×{count}" if count else ""
            else:
                count_str = ""
            lines.append(f"← {sym}  {label}{count_str}{note}")

        # Outputs
        for label, materialized, config_key, default_tmpl, glob_pat in schema.get("outputs", []):
            sym = "●" if materialized else "○"

            # Resolve actual path: config key > default template > glob
            actual: "Path | None" = None
            if config_key and config_key in cfg:
                raw = str(cfg[config_key])
                if not raw.startswith("@"):      # skip @step-ref data sources
                    actual = Path(_subst(raw))
            elif default_tmpl:
                actual = Path(_subst(default_tmpl))

            if actual:
                info        = _file_info(actual)
                exist_mark  = " ✓" if actual.exists() else " ✗"
                lines.append(f"→ {sym}  {_fmt_path(actual)}  ({info}){exist_mark}")
            elif glob_pat and data_dir:
                count     = sum(1 for _ in data_dir.rglob(glob_pat))
                count_str = f"  ×{count}" if count else ""
                lines.append(f"→ {sym}  {label}{count_str}")
            else:
                lines.append(f"→ {sym}  {label}")

        for j, line in enumerate(lines):
            is_last_line = j == len(lines) - 1
            line_pfx = step_child + ("└── " if is_last_line else "├── ")
            print(f"{line_pfx}{line}")


def update_command(args) -> int:
    """Update benchmark metadata (name, tags)."""
    run_manager = BenchmarkRunManager(
        benchmarks_root=_resolve_run_manager_dir(getattr(args, "output_dir", None))
    )
    
    # Collect updates
    name = getattr(args, "name", None)
    tags = None
    add_tags = None
    remove_tags = None
    
    # Parse tags operations
    if hasattr(args, "tags") and args.tags:
        tags = [t.strip() for t in args.tags.split(",")]
    
    if hasattr(args, "add_tag") and args.add_tag:
        add_tags = [args.add_tag]
    
    if hasattr(args, "remove_tag") and args.remove_tag:
        remove_tags = [args.remove_tag]
    
    # Check if any update requested
    if not any([name, tags, add_tags, remove_tags]):
        logger.error("No updates specified. Use --name, --tags, --add-tag, or --remove-tag")
        return 1
    
    # Update
    success = run_manager.update_metadata(
        benchmark_id=args.benchmark_id,
        name=name,
        tags=tags,
        add_tags=add_tags,
        remove_tags=remove_tags,
    )
    
    if not success:
        return 1
    
    # Show updated info
    result = run_manager.get_run(args.benchmark_id)
    if result:
        metadata, run_dir = result
        print(f"\n✓ Updated benchmark: {metadata.short_id}")
        if metadata.name:
            print(f"  Name: {metadata.name}")
        if metadata.tags:
            print(f"  Tags: {', '.join(metadata.tags)}")
    
    return 0


def rename_command(args) -> int:
    """Rename a benchmark run directory to a new slug.

    Performs an atomic directory rename (same filesystem, no data copy) and
    patches the absolute path fields in ``metadata.yaml`` so they reflect the
    new location.  Supports ``--dry-run`` to preview the operation without
    touching the filesystem.
    """
    run_manager = BenchmarkRunManager(
        benchmarks_root=_resolve_run_manager_dir(getattr(args, "output_dir", None))
    )

    result = run_manager.get_run(args.benchmark_id)
    if not result:
        logger.error(f"Benchmark not found: {args.benchmark_id}")
        return 1

    metadata, old_run_dir = result
    new_slug = args.new_slug.strip()

    if not new_slug:
        logger.error("new_slug must not be empty")
        return 1

    new_run_dir = old_run_dir.parent / new_slug

    if old_run_dir == new_run_dir:
        print(f"Directory is already named '{new_slug}' — nothing to do.")
        return 0

    if new_run_dir.exists():
        logger.error(f"Target directory already exists: {new_run_dir}")
        return 1

    print(f"  {old_run_dir}")
    print(f"→ {new_run_dir}")

    if getattr(args, "dry_run", False):
        print()
        print("[dry-run — no files were modified]")
        return 0

    # Atomic rename (same filesystem only, no data copy)
    old_run_dir.rename(new_run_dir)

    # Patch absolute path fields in metadata
    old_prefix = str(old_run_dir)
    new_prefix = str(new_run_dir)

    def _repatch(value: str) -> str:
        if value and value.startswith(old_prefix):
            return new_prefix + value[len(old_prefix):]
        return value

    metadata.run_dir = _repatch(metadata.run_dir)
    metadata.results_file = _repatch(metadata.results_file)
    metadata.plots_dir = _repatch(metadata.plots_dir)

    run_manager.save_metadata(new_run_dir, metadata)

    print()
    print(f"✓ Renamed benchmark {metadata.short_id}")

    return 0


def migrate_command(args) -> int:
    """Migrate a benchmark run directory to ~/mas-data/ (or another root).

    Copies the data, patches absolute paths in metadata.yaml, and
    optionally replaces the old directory with a symlink so existing
    references keep working.
    """
    from mas.lab.benchmark.migrate import migrate, default_target

    source = Path(args.source_dir).expanduser()          # do NOT resolve — preserve symlink for already-done detection
    target = Path(args.target_dir).expanduser() if getattr(args, "target_dir", None) else None
    symlink = not getattr(args, "no_symlink", False)
    dry_run = getattr(args, "dry_run", False)
    mas_data_root = Path(args.mas_data_root).expanduser() if getattr(args, "mas_data_root", None) else None

    if dry_run:
        print("  [dry-run — no files will be modified]\n")

    try:
        result = migrate(
            source=source,
            target=target,
            symlink=symlink,
            dry_run=dry_run,
            mas_data_root=mas_data_root,
        )
    except (FileNotFoundError, FileExistsError, ValueError) as exc:
        logger.error(str(exc))
        return 1

    print(result.summary())

    if not dry_run and not result.already_done:
        print()
        print("Tip: update experiment.yaml output_dir to point to the new location:")
        print(f"  output_dir: {result.target}")

    return 0


def step_list_command(args) -> int:
    """List all steps/scenarios in a benchmark run."""
    run_manager = BenchmarkRunManager(
        benchmarks_root=_resolve_run_manager_dir(getattr(args, "output_dir", None))
    )
    
    # Get run
    result = run_manager.get_run(args.benchmark_id)
    if not result:
        logger.error(f"Benchmark run not found: {args.benchmark_id}")
        return 1
    
    metadata, run_dir = result
    
    # Load state
    state = run_manager.load_state(run_dir)
    if not state:
        logger.error("No state file found for this benchmark")
        return 1
    
    # Detect stale scenarios
    stale_count = state.detect_stale()
    if stale_count > 0:
        logger.info(f"Detected {stale_count} stale scenarios")
    
    # Print header
    print()
    print(f"Steps in benchmark: {metadata.short_id} ({metadata.name or 'unnamed'})")
    print("=" * 80)
    print()
    
    # Group by state
    state_groups = [
        ("🟢 COMPLETED", state.completed_scenarios),
        ("🔴 FAILED", state.failed_scenarios),
        ("🔵 RUNNING", state.running_scenarios),
        ("⚠️  STALE", state.stale_scenarios),
        ("⚪ TODO", state.todo_scenarios),
    ]
    
    for label, scenario_ids in state_groups:
        if scenario_ids:
            print(f"{label} ({len(scenario_ids)}):")
            for sid in sorted(scenario_ids):
                result = state.scenarios.get(sid)
                if result and result.started_at:
                    print(f"  {sid}")
                else:
                    print(f"  {sid}")
            print()
    
    # Summary
    print(f"Total: {len(state.scenarios)} scenarios")
    print(f"  Completed: {state.success_count}")
    print(f"  Failed: {state.failed_count}")
    print(f"  Running: {len(state.running_scenarios)}")
    print(f"  Stale: {len(state.stale_scenarios)}")
    print(f"  Pending: {len(state.todo_scenarios)}")
    print()
    
    return 0


def step_show_command(args) -> int:
    """Show details of a specific step/scenario."""
    run_manager = BenchmarkRunManager(
        benchmarks_root=_resolve_run_manager_dir(getattr(args, "output_dir", None))
    )
    
    # Get run
    result = run_manager.get_run(args.benchmark_id)
    if not result:
        logger.error(f"Benchmark run not found: {args.benchmark_id}")
        return 1
    
    metadata, run_dir = result
    
    # Load state
    state = run_manager.load_state(run_dir)
    if not state:
        logger.error("No state file found for this benchmark")
        return 1
    
    step_id = args.step_id
    
    # Find scenario
    if step_id not in state.scenarios:
        logger.error(f"Step not found: {step_id}")
        return 1
    
    result = state.scenarios[step_id]
    
    # Print details
    print()
    print(f"Step: {step_id}")
    print("=" * 80)
    print()
    print(f"Status:      {result.state.value.upper()}")
    print(f"Success:     {result.success if result.success is not None else 'N/A'}")
    
    if result.started_at:
        print(f"Started:     {result.started_at}")
    
    if result.completed_at:
        print(f"Completed:   {result.completed_at}")
    
    if result.duration_seconds:
        print(f"Duration:    {result.duration_seconds:.2f}s")
    
    if result.process_pid:
        print(f"Process PID: {result.process_pid}")
    
    if result.score is not None:
        print(f"Score:       {result.score}")
    
    if result.tokens_total > 0:
        print(f"Tokens:      {result.tokens_total} (in: {result.tokens_input}, out: {result.tokens_output})")
    
    if result.error:
        print()
        print("Error:")
        print(f"  {result.error}")
    
    if result.result:
        print()
        print("Result Data:")
        for key, value in result.result.items():
            print(f"  {key}: {value}")
    
    # Try to find log file
    log_path = run_dir / "logs" / f"{step_id}.log"
    if log_path.exists():
        print()
        print(f"Log file: {log_path}")
        print()
        print("Last 20 lines:")
        print("-" * 80)
        try:
            with open(log_path) as f:
                lines = f.readlines()
                for line in lines[-20:]:
                    print(f"  {line.rstrip()}")
        except Exception as e:
            print(f"  (could not read log: {e})")
    
    print()
    
    return 0


def step_restart_command(args) -> int:
    """Restart a specific step/scenario."""
    run_manager = BenchmarkRunManager(
        benchmarks_root=_resolve_run_manager_dir(getattr(args, "output_dir", None))
    )
    
    # Get run
    result = run_manager.get_run(args.benchmark_id)
    if not result:
        logger.error(f"Benchmark run not found: {args.benchmark_id}")
        return 1
    
    metadata, run_dir = result
    
    # Load state
    state = run_manager.load_state(run_dir)
    if not state:
        logger.error("No state file found for this benchmark")
        return 1
    
    step_id = args.step_id
    
    # Find scenario
    if step_id not in state.scenarios:
        logger.error(f"Step not found: {step_id}")
        return 1
    
    # Load experiment config to get scenario details
    experiment_yaml = Path(metadata.experiment_yaml_path)
    if not experiment_yaml.exists():
        logger.error(f"Experiment file not found: {experiment_yaml}")
        return 1
    
    try:
        experiment = ExperimentConfig.from_yaml(experiment_yaml)
    except Exception as e:
        logger.error(f"Failed to load experiment: {e}")
        return 1
    
    # Parse step_id to extract variant, flavour, item_id, run_id
    # Format: {variant}_{flavour}_{item_id}_run{run_id}
    import re
    match = re.match(r'(.+)_(\w+)_(\d+)_run(\d+)$', step_id)
    if not match:
        logger.error(f"Invalid step ID format: {step_id}")
        return 1
    
    scen_name, flavour, item_id, run_id = match.groups()
    
    # Find matching scenario in experiment
    scenarios = experiment.generate_scenarios()
    matching_scenario = None
    for scenario in scenarios:
        if (scenario.get("scenario") == scen_name and 
            scenario.get("flavour") == flavour and 
            scenario.get("item_id") == item_id and 
            scenario.get("run_id") == int(run_id)):
            matching_scenario = scenario
            break
    
    if not matching_scenario:
        logger.error(f"Could not find matching scenario config for {step_id}")
        return 1
    
    print(f"\n🔄 Restarting step: {step_id}")
    print(f"   Scenario: {scen_name}")
    print(f"   Flavour: {flavour}")
    print(f"   Item: {item_id}, Run: {run_id}")
    print()
    
    # Execute scenario
    try:
        result = asyncio.run(execute_scenario(matching_scenario))
        
        # Update state
        from mas.lab.benchmark.metadata import ScenarioResult, ScenarioState
        scenario_result = ScenarioResult(
            scenario_id=step_id,
            state=ScenarioState.COMPLETED if result.get("success") else ScenarioState.FAILED,
            success=result.get("success", False),
            score=result.get("score"),
            tokens_input=result.get("tokens_input", 0),
            tokens_output=result.get("tokens_output", 0),
            tokens_total=result.get("tokens", 0),
            duration_seconds=result.get("latency_ms", 0) / 1000.0,
            error=result.get("error"),
            result=result,
        )
        
        state.mark_completed(step_id, scenario_result)
        run_manager.save_state(run_dir, state)
        
        # Append to results CSV
        results_path = run_dir / "results.csv"
        if results_path.exists():
            import pandas as pd
            df = pd.read_csv(results_path)
            # Remove old result for this step
            df = df[df['scenario_id'] != step_id]
            # Append new result
            new_row = pd.DataFrame([result])
            df = pd.concat([df, new_row], ignore_index=True)
            df.to_csv(results_path, index=False)
            logger.info(f"Updated results.csv")
        
        if result.get("success"):
            print(f"✅ Step completed successfully")
            print(f"   Duration: {result.get('latency_ms', 0) / 1000:.2f}s")
            if result.get("tokens"):
                print(f"   Tokens: {result.get('tokens')}")
        else:
            print(f"❌ Step failed")
            if result.get("error"):
                print(f"   Error: {result.get('error')}")
        
        return 0 if result.get("success") else 1
        
    except Exception as e:
        logger.error(f"Failed to restart step: {e}")
        import traceback
        traceback.print_exc()
        return 1


def export_command(args) -> int:
    """Pack a benchmark run into a portable .tar.gz archive.

    The archive layout::

        <benchmark_id>/                    ← benchmark output dir
            metadata.yaml
            results.csv
            plots/
            <scenario>/item<n>/r<n>/
                traces/events.jsonl
                traces/otel_spans.jsonl    (if present)
                ...
        trace-cache/                       ← referenced trace-cache entries
            <run_hash>/
                events.jsonl
                run_info.json
                ...
        MANIFEST.json                      ← import metadata
    """
    import json as _json
    import tarfile
    import tempfile

    benchmark_id = args.benchmark_id
    include_trace_cache = getattr(args, "include_trace_cache", True)
    dry_run = getattr(args, "dry_run", False)

    run_manager = BenchmarkRunManager(
        benchmarks_root=_resolve_run_manager_dir(getattr(args, "output_dir", None))
    )

    # Handle "last" / "latest" as alias for most-recent run
    result = None
    if benchmark_id in ("last", "latest"):
        result = run_manager.get_last_run()
        if not result:
            logger.error("No benchmark runs found.")
            return 1
        benchmark_id = result[0].benchmark_id

    if result is None:
        result = run_manager.get_run(benchmark_id)
    if not result:
        logger.error("Benchmark not found: %s", benchmark_id)
        return 1

    metadata, run_dir = result
    run_dir = run_dir.resolve()

    # Determine output path
    out_path = getattr(args, "output", None)
    if out_path is None:
        out_path = Path.cwd() / f"{metadata.short_id}.tar.gz"
    out_path = Path(out_path).expanduser().resolve()

    print(f"\nExporting benchmark {metadata.short_id} → {out_path}")
    print(f"  Run dir:  {run_dir}")

    # Collect trace-cache entries referenced in results.csv / metadata
    trace_dirs: list[Path] = []
    if include_trace_cache:
        explicit_tc = getattr(args, "trace_cache_dir", None)
        tc_root = _get_trace_cache_dir(explicit=explicit_tc)
        results_csv = run_dir / "results.csv"
        if results_csv.exists():
            import csv as _csv
            with open(results_csv) as f:
                reader = _csv.DictReader(f)
                for row in reader:
                    trace_path_str = row.get("trace_path", "")
                    if trace_path_str:
                        tp = Path(trace_path_str)
                        # tc_entry = the direct child of tc_root that holds this trace
                        # e.g. tc_root/<hash>/traces/events.jsonl → tc_root/<hash>
                        try:
                            tc_entry = tc_root / Path(trace_path_str).relative_to(tc_root).parts[0]
                        except (ValueError, IndexError):
                            # Fallback: walk up until a direct child of tc_root
                            tc_entry = tp.parent
                            while tc_entry.parent != tc_root and tc_entry.parent != tc_entry:
                                tc_entry = tc_entry.parent
                        if tc_entry.exists() and tc_entry.parent == tc_root:
                            trace_dirs.append(tc_entry.resolve())
        trace_dirs = list({str(d): d for d in trace_dirs}.values())  # deduplicate
        print(f"  Trace-cache entries: {len(trace_dirs)}")

    # Count total run_info.json entries in the benchmark dir (= expected run count)
    total_runs = sum(1 for _ in run_dir.rglob("run_info.json"))

    # Build MANIFEST
    manifest = {
        "benchmark_id": metadata.benchmark_id,
        "short_id": metadata.short_id,
        "experiment_name": metadata.experiment_name,
        "run_dir_basename": run_dir.name,
        "has_trace_cache": bool(trace_dirs),
        "total_runs": total_runs,
        "trace_cache_entry_names": [d.name for d in trace_dirs],
    }

    if dry_run:
        print("\n  [dry-run — nothing written]")
        print(f"  Would create: {out_path}")
        print(f"  Benchmark dir: {run_dir}")
        for td in trace_dirs:
            print(f"  Trace-cache:  {td}")
        return 0

    with tempfile.NamedTemporaryFile(suffix=".json", delete=False, mode="w") as mf:
        _json.dump(manifest, mf, indent=2)
        manifest_path = Path(mf.name)

    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(out_path, "w:gz") as tar:
            # Add MANIFEST.json at archive root
            tar.add(manifest_path, arcname="MANIFEST.json")
            # Add benchmark run dir
            tar.add(run_dir, arcname=run_dir.name)
            # Add trace-cache entries
            for tc_dir in trace_dirs:
                tar.add(tc_dir, arcname=f"trace-cache/{tc_dir.name}")
    finally:
        manifest_path.unlink(missing_ok=True)

    size_mb = out_path.stat().st_size / 1_048_576
    print(f"\n✓ Exported {size_mb:.1f} MB → {out_path}")
    print(f"\nTo restore:\n  mas-lab benchmark import {out_path}")
    print(f"\nTo restore to a temp directory:\n  mas-lab benchmark import {out_path} \\")
    print(f"      --output-dir /tmp/test-bench --trace-cache /tmp/test-trace-cache")
    return 0


def import_command(args) -> int:
    """Restore a benchmark archive produced by ``benchmark export``."""
    import json as _json
    import tarfile

    tarball = Path(args.tarball).expanduser().resolve()
    dry_run = getattr(args, "dry_run", False)

    if not tarball.exists():
        logger.error("Archive not found: %s", tarball)
        return 1

    # Peek at MANIFEST.json inside the archive
    with tarfile.open(tarball, "r:gz") as tar:
        try:
            mf_member = tar.getmember("MANIFEST.json")
        except KeyError:
            logger.error("Archive is missing MANIFEST.json — was it created by 'benchmark export'?")
            return 1
        manifest = _json.loads(tar.extractfile(mf_member).read())

    short_id = manifest["short_id"]
    run_dir_basename = manifest["run_dir_basename"]
    has_trace_cache = manifest.get("has_trace_cache", False)
    total_runs = manifest.get("total_runs", len(manifest.get("trace_cache_entry_names", [])))
    tc_entry_names: list[str] = manifest.get("trace_cache_entry_names", [])

    # Resolve target directories
    output_dir_arg = getattr(args, "output_dir", None)
    trace_cache_arg = getattr(args, "trace_cache_dir", None)

    if output_dir_arg:
        bench_target = Path(output_dir_arg).expanduser().resolve()
    else:
        from mas.lab import paths as _paths
        bench_target = (_paths.benchmark_root() / run_dir_basename).resolve()

    trace_cache_target = _get_trace_cache_dir(explicit=trace_cache_arg)

    # Determine the data root for the demo hint
    from mas.lab import paths as _paths
    data_root = _paths.data_root()

    # Count cached entries BEFORE import
    cached_before = sum(1 for name in tc_entry_names if (trace_cache_target / name).exists())

    print(f"\nImporting benchmark {short_id} from {tarball.name}")
    print(f"  Benchmark dir:  {bench_target}")
    if has_trace_cache:
        print(f"  Trace-cache:    {trace_cache_target}")
    print()
    print(f"  Before import — cache coverage: {cached_before}/{total_runs} runs available")
    if cached_before == 0 and total_runs > 0:
        print(f"  (to verify from a fresh environment, run first:)")
        print(f"    export {_paths.MAS_DATA_ROOT_ENV}={data_root}")
        print(f"    mas-lab benchmark show {short_id}")
    print()

    if dry_run:
        with tarfile.open(tarball, "r:gz") as tar:
            members = [m.name for m in tar.getmembers() if not m.name.endswith(".json") or m.name == "MANIFEST.json"]
            print(f"  [dry-run — nothing written]")
            print(f"  Archive contains {len(members)} entries")
        return 0

    bench_target.mkdir(parents=True, exist_ok=True)
    trace_cache_target.mkdir(parents=True, exist_ok=True)

    # Extract archive, routing entries to correct destinations
    with tarfile.open(tarball, "r:gz") as tar:
        # Build a quick lookup for trace-cache member names (for hardlink resolution)
        tc_members_in_archive: set[str] = {
            m.name for m in tar.getmembers() if m.name.startswith("trace-cache/")
        }
        for member in tar.getmembers():
            name = member.name
            if name == "MANIFEST.json":
                continue
            if name.startswith("trace-cache/"):
                rel = name[len("trace-cache/"):]
                dest = trace_cache_target / rel
            elif name.startswith(run_dir_basename + "/") or name == run_dir_basename:
                rel = name[len(run_dir_basename):].lstrip("/")
                dest = bench_target / rel if rel else bench_target
            else:
                # Unexpected entry — skip
                continue

            if member.isdir():
                dest.mkdir(parents=True, exist_ok=True)
            elif member.islnk() or member.issym():
                # The run_dir may contain hardlinks/symlinks pointing to trace-cache
                # entries on the original machine. Rewrite them to the new trace-cache
                # location or extract the referenced content from the archive.
                linkname = member.linkname
                # Strip the run_dir_basename prefix if present (tar hardlink format)
                if linkname.startswith(run_dir_basename + "/"):
                    abs_part = linkname[len(run_dir_basename) + 1:]
                else:
                    abs_part = linkname
                # Find "trace-cache/<hash>/<file>" suffix in the link target
                tc_marker = "trace-cache/"
                idx = abs_part.rfind(tc_marker)
                if idx >= 0:
                    tc_rel = abs_part[idx + len(tc_marker):]  # e.g. "HASH/events.jsonl"
                    archive_tc_name = f"trace-cache/{tc_rel}"
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    if archive_tc_name in tc_members_in_archive:
                        # Copy content from the archived trace-cache entry
                        # Unlink dangling symlinks first (e.g. after trace-cache wipe)
                        if dest.is_symlink():
                            dest.unlink()
                        fobj = tar.extractfile(archive_tc_name)
                        if fobj is not None:
                            dest.write_bytes(fobj.read())
                    else:
                        # Rewrite as symlink to new trace-cache location
                        new_target = str(trace_cache_target / tc_rel)
                        if dest.is_symlink() or dest.exists():
                            dest.unlink(missing_ok=True)
                        dest.symlink_to(new_target)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                fobj = tar.extractfile(member)
                if fobj is not None:
                    dest.write_bytes(fobj.read())

    # Patch absolute paths in metadata.yaml
    meta_path = bench_target / "metadata.yaml"
    if meta_path.exists():
        import yaml as _yaml
        raw = _yaml.safe_load(meta_path.read_text()) or {}
        old_run_dir = raw.get("run_dir", "")
        if old_run_dir and old_run_dir != str(bench_target):
            old_prefix = old_run_dir.rstrip("/")
            new_prefix = str(bench_target).rstrip("/")
            def _repatch(v: str) -> str:
                if v and v.startswith(old_prefix):
                    return new_prefix + v[len(old_prefix):]
                return v
            for field in ("run_dir", "results_file", "plots_dir", "experiment_yaml_path"):
                if field in raw:
                    raw[field] = _repatch(raw[field])
            meta_path.write_text(_yaml.dump(raw, default_flow_style=False))
            logger.debug("Patched metadata.yaml: %s → %s", old_prefix, new_prefix)

    # Count cached entries AFTER import
    cached_after = sum(1 for name in tc_entry_names if (trace_cache_target / name).exists())

    print(f"✓ Imported benchmark {short_id} → {bench_target}")
    print(f"  After import  — cache coverage: {cached_after}/{total_runs} runs available")
    print()
    print(f"  mas-lab benchmark show {short_id}")
    return 0


def analyze_command(args) -> int:
    """Regenerate statistics and plots from existing results."""
    run_manager = BenchmarkRunManager(
        benchmarks_root=_resolve_run_manager_dir(getattr(args, "output_dir", None))
    )
    
    # Get run
    result = run_manager.get_run(args.benchmark_id)
    if not result:
        logger.error(f"Benchmark run not found: {args.benchmark_id}")
        return 1
    
    metadata, run_dir = result
    
    # Load results CSV
    results_path = run_dir / "results.csv"
    if not results_path.exists():
        logger.error(f"Results file not found: {results_path}")
        return 1
    
    logger.info(f"Analyzing benchmark: {metadata.short_id}")
    logger.info(f"  Run directory: {run_dir}")
    
    # Load experiment.yaml (needed for plot config)
    experiment_yaml_path = None
    
    # Try user-provided path first
    if hasattr(args, "experiment_yaml") and args.experiment_yaml:
        experiment_yaml_path = Path(args.experiment_yaml)
        if not experiment_yaml_path.exists():
            logger.error(f"Provided experiment YAML not found: {args.experiment_yaml}")
            return 1
    else:
        # Try auto-detection in common locations
        search_paths = [
            # Original absolute or CWD-relative path
            Path(metadata.experiment_yaml_path),
            # Relative to run directory
            run_dir / metadata.experiment_yaml_path,
            # Relative to CWD
            Path.cwd() / metadata.experiment_yaml_path,
        ]
        
        for path in search_paths:
            if path.exists():
                experiment_yaml_path = path
                logger.info(f"  Found experiment.yaml: {path}")
                break
    
    if experiment_yaml_path and experiment_yaml_path.exists():
        from mas.lab.benchmark.experiment import ExperimentConfig
        experiment = ExperimentConfig.from_yaml(experiment_yaml_path)
    else:
        logger.error(f"Experiment YAML not found. Tried: {metadata.experiment_yaml_path}")
        logger.warning("Cannot generate plots without experiment configuration")
        logger.info("Hint: Use --experiment-yaml path/to/experiment.yaml to specify the file")
        experiment = None
    
    # Load CSV
    import pandas as pd
    df = pd.read_csv(results_path)
    logger.info(f"Loaded {len(df)} results")
    
    # Print statistics
    print()
    _print_benchmark_summary(
        df,
        n_scenarios=metadata.n_scenarios or df["scenario"].nunique(),
        n_tests=metadata.n_tests or df.groupby(["scenario", "item_id"]).ngroups,
        n_runs_per_test=metadata.n_runs_per_test or df["run_id"].nunique(),
    )
    
    # Regenerate plots
    if experiment and hasattr(experiment, 'plots') and experiment.plots:
        print()
        logger.info("Regenerating plots...")
        plots_dir = run_dir / "plots"
        _generate_plots(df, experiment, plots_dir, logger)
        logger.info(f"✓ Plots saved to: {plots_dir}")
    else:
        logger.warning("No plot configuration found, skipping plot generation")

    return 0


def clean_command(args) -> int:
    """Delete cached runs for selected scenarios so they are re-executed on the next run.

    What gets deleted
    -----------------
    For each matched scenario directory under ``<output_dir>/<scenario>/``:

    * All ``item*/r*`` run directories (``run_info.json``, ``metrics.json``,
      symlinked ``traces/``, ``.run_ref``) are removed.
    * The corresponding global trace-cache entry (``~/.mas-lab/data/trace-cache/<hash>/``)
      is removed, unless ``--keep-traces`` is given.

    After the run dirs are gone, the next ``mas-lab benchmark run`` will
    re-execute those scenarios from scratch and overwrite ``results.csv``.

    Examples
    --------
    # Wipe only the ToT scenario from the design-patterns experiment
    mas-lab benchmark clean labs/design-space.lab/01-design-patterns/experiment.yaml \\
        --scenario pattern-tree-of-thoughts

    # Dry-run: see what would be removed without touching anything
    mas-lab benchmark clean labs/design-space.lab/01-design-patterns/experiment.yaml \\
        --scenario pattern-tree-of-thoughts --dry-run

    # Wipe ALL scenarios (full reset, keeps experiment dir)
    mas-lab benchmark clean labs/design-space.lab/01-design-patterns/experiment.yaml
    """
    import shutil

    experiment_yaml = Path(args.experiment_yaml).resolve()
    dry_run: bool = args.dry_run
    keep_traces: bool = args.keep_traces
    scenario_filter: list[str] | None = args.scenarios  # None → clean all

    # ------------------------------------------------------------------
    # Resolve experiment output directory
    # ------------------------------------------------------------------
    output_dir_override: Path | None = getattr(args, "output_dir", None)

    if output_dir_override is not None:
        output_dir = Path(output_dir_override).expanduser().resolve()
    elif str(experiment_yaml) == str(Path("-").resolve()):
        print("✗ EXPERIMENT_YAML is '-' but --output-dir was not provided.")
        return 1
    else:
        try:
            from mas.lab.lab.config import MASExperimentConfig
            exp = MASExperimentConfig.from_yaml(experiment_yaml)
            output_dir = exp.output_dir
        except Exception as exc:
            print(f"✗ Cannot load experiment YAML: {exc}")
            return 1

    if not output_dir.exists():
        print(f"Output directory does not exist — nothing to clean: {output_dir}")
        return 0

    # ------------------------------------------------------------------
    # Enumerate scenario dirs to clean
    # ------------------------------------------------------------------
    if scenario_filter:
        scenario_dirs = []
        for sc_id in scenario_filter:
            d = output_dir / sc_id
            if not d.exists():
                print(f"  ⚠ Scenario dir not found (already clean?): {d}")
            else:
                scenario_dirs.append(d)
    else:
        # All subdirectories that look like scenario dirs (contain item* children)
        scenario_dirs = [
            d for d in sorted(output_dir.iterdir())
            if d.is_dir() and any(d.glob("item*"))
        ]

    if not scenario_dirs:
        print("Nothing to clean.")
        return 0

    tc_root = _get_trace_cache_dir()

    total_runs = 0
    total_tc_entries = 0

    for sc_dir in scenario_dirs:
        print(f"\nScenario: {sc_dir.name}  ({sc_dir})")
        run_dirs = sorted(sc_dir.glob("item*/r*"))

        for run_dir in run_dirs:
            if not run_dir.is_dir():
                continue
            total_runs += 1

            # Collect trace-cache hash before we delete anything
            tc_hash: str | None = None
            run_ref = run_dir / ".run_ref"
            if run_ref.exists():
                tc_hash = run_ref.read_text().strip()

            print(f"  {run_dir.relative_to(output_dir)}  hash={tc_hash or '(none)'}")

            if not dry_run:
                shutil.rmtree(run_dir)

            # Delete the global trace-cache entry
            if tc_hash and not keep_traces:
                tc_entry = tc_root / tc_hash
                if tc_entry.exists():
                    total_tc_entries += 1
                    print(f"    trace-cache: {tc_entry}")
                    if not dry_run:
                        shutil.rmtree(tc_entry)

        # Remove now-empty item dirs
        if not dry_run:
            for item_dir in sorted(sc_dir.glob("item*")):
                if item_dir.is_dir() and not any(item_dir.iterdir()):
                    item_dir.rmdir()

    # results.csv is stale once runs are gone — remove it so it gets regenerated
    csv_path = output_dir / "results.csv"
    if csv_path.exists() and not dry_run and not keep_traces:
        print(f"\nRemoving stale results.csv: {csv_path}")
        csv_path.unlink()

    action = "Would delete" if dry_run else "Deleted"
    print(
        f"\n{'[DRY-RUN] ' if dry_run else ''}"
        f"{action} {total_runs} run dir(s) across {len(scenario_dirs)} scenario(s)"
        + (f", {total_tc_entries} trace-cache entr(ies)" if not keep_traces else "")
    )
    return 0


def main():
    """CLI entry point."""
    import argparse

    # Load .env file from workspace root (searches upward)
    load_dotenv(find_dotenv(usecwd=True))
    
    parser = argparse.ArgumentParser(
        description="MAS-Lab Benchmark - Stateful benchmark execution and management",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Run new benchmark
  mas-lab benchmark run experiments/exp1/experiment.yaml
  
  # Resume last interrupted run
  mas-lab benchmark run experiments/exp1/experiment.yaml --resume
  
  # Resume specific run
  mas-lab benchmark run experiments/exp1/experiment.yaml --benchmark-id a1b2c3d4 --resume
  
  # List all runs
  mas-lab benchmark list
  
  # List only interrupted runs
  mas-lab benchmark list --status interrupted
  
  # Show run details
  mas-lab benchmark show a1b2c3d4
  
  # Set benchmark name and tags
  mas-lab benchmark update a1b2c3d4 --name "Design Patterns Evaluation"
  mas-lab benchmark update a1b2c3d4 --tags baseline,production,complete
  
  # Add or remove specific tags
  mas-lab benchmark update a1b2c3d4 --add-tag verified
  mas-lab benchmark update a1b2c3d4 --remove-tag draft
"""
    )
    
    subparsers = parser.add_subparsers(dest="command", help="Command to execute")
    
    # Run subcommand
    run_parser = subparsers.add_parser("run", help="Run a benchmark")
    run_parser.add_argument(
        "experiment_yaml",
        type=Path,
        help="Path to experiment.yaml"
    )
    run_parser.add_argument(
        "--resume",
        action="store_true",
        help="Resume an interrupted run (default: last interrupted)"
    )
    run_parser.add_argument(
        "--benchmark-id",
        type=str,
        help="Specific benchmark ID to resume (use with --resume)"
    )
    run_parser.add_argument(
        "--progress",
        action="store_true",
        default=True,
        help="Show real-time progress bar (default: True)"
    )
    run_parser.add_argument(
        "--no-progress",
        dest="progress",
        action="store_false",
        help="Disable progress bar"
    )
    
    # List subcommand
    list_parser = subparsers.add_parser("list", help="List all benchmark runs")
    list_parser.add_argument(
        "--status",
        type=str,
        choices=[s.value for s in BenchmarkStatus],
        help="Filter by status"
    )
    list_parser.add_argument(
        "--experiment",
        type=Path,
        default=None,
        help="Filter to runs matching this experiment.yaml path"
    )
    list_parser.add_argument(
        "--limit",
        type=int,
        default=20,
        help="Maximum number of runs to show (default: 20)"
    )
    
    # Show subcommand
    show_parser = subparsers.add_parser("show", help="Show benchmark run details")
    show_parser.add_argument(
        "benchmark_id",
        type=str,
        help="Benchmark ID (full or short 8-char)"
    )
    show_parser.add_argument(
        "what",
        nargs="?",
        default="info",
        choices=["info", "plots", "events-trace", "otel-traces"],
        help="What to show: info (default), plots, events-trace, otel-traces"
    )
    show_parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        default=False,
        help="Show full details including state and results summary"
    )

    # Update subcommand
    update_parser = subparsers.add_parser("update", help="Update benchmark metadata")
    update_parser.add_argument(
        "benchmark_id",
        type=str,
        help="Benchmark ID (full or short 8-char)"
    )
    update_parser.add_argument(
        "--name",
        type=str,
        help="Set benchmark name"
    )
    update_parser.add_argument(
        "--tags",
        type=str,
        help="Set tags (comma-separated, replaces all existing tags)"
    )
    update_parser.add_argument(
        "--add-tag",
        type=str,
        help="Add a single tag"
    )
    update_parser.add_argument(
        "--remove-tag",
        type=str,
        help="Remove a single tag"
    )

    # Clean subcommand
    clean_parser = subparsers.add_parser(
        "clean",
        help="Delete cached runs for specific scenarios so they are re-executed on the next run",
    )
    clean_parser.add_argument(
        "experiment_yaml",
        type=Path,
        help="Path to experiment.yaml",
    )
    clean_parser.add_argument(
        "--scenario",
        dest="scenarios",
        action="append",
        metavar="SCENARIO_ID",
        help="Scenario ID to clean (repeatable). If omitted, ALL scenarios are cleaned.",
    )
    clean_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be deleted without deleting anything.",
    )
    clean_parser.add_argument(
        "--keep-traces",
        action="store_true",
        help="Delete only the scenario run dirs; keep the global trace-cache entries.",
    )
    clean_parser.add_argument(
        "-o", "--output-dir",
        type=Path,
        default=None,
        metavar="DIR",
        help=(
            "Override (or replace) the experiment output directory. "
            "Use this when the original experiment.yaml is no longer available "
            "but you know the output directory path directly. "
            "When provided, EXPERIMENT_YAML may be omitted by passing '-' as the argument."
        ),
    )

    args = parser.parse_args()

    # Handle subcommands
    if args.command == "run":
        success = asyncio.run(run_benchmark(
            experiment_yaml=args.experiment_yaml,
            progress=args.progress,
            resume=args.resume,
            benchmark_id=getattr(args, "benchmark_id", None),
        ))
        return 0 if success else 1
    
    elif args.command == "list":
        return list_command(args)
    
    elif args.command == "show":
        return show_command(args)
    
    elif args.command == "update":
        return update_command(args)

    elif args.command == "clean":
        return clean_command(args)

    else:
        parser.print_help()
        return 1


if __name__ == "__main__":
    sys.exit(main())

