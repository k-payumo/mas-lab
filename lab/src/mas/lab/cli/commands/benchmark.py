"""Click wrappers for ``mas-lab benchmark`` subcommands."""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import click


@click.group("benchmark")
def group() -> None:
    """Benchmark management — run, list, show, update, analyze, step."""


# ---------------------------------------------------------------------------
# benchmark run
# ---------------------------------------------------------------------------

@group.command("run")
@click.argument("experiment_yaml", type=Path, metavar="EXPERIMENT_YAML")
@click.option("--force", is_flag=True, default=False,
              help="Force a new run even if a previous run exists (Makefile --force semantics).")
@click.option("--resume", is_flag=True, default=False, hidden=True,
              help="(Deprecated) Resume an interrupted run — default behaviour now.")
@click.option("--benchmark-id", default=None,
              help="Specific benchmark ID to resume.")
@click.option("--progress/--no-progress", default=True, show_default=True,
              help="Show real-time progress bar.")
@click.option("--dry-run", is_flag=True, default=False,
              help="Validate config and show what would be executed without running.")
@click.option("--max-runs", type=int, default=None,
              help="Override n_runs from YAML.")
@click.option("--limit-scenarios", type=int, default=None,
              help="Limit to first N scenarios.")
@click.option("--sample-scenarios", type=int, default=None,
              help="Randomly sample N scenarios.")
@click.option("--single-run", is_flag=True, default=False,
              help="Run exactly 1 scenario for quick pipeline testing.")
@click.option("-o", "--output-dir", type=Path, default=None,
              help="Output directory for benchmark results.")
@click.option("--trace-cache", "trace_cache_dir", type=Path, default=None,
              help="Override trace-cache directory (CLI > YAML > MAS_TRACE_CACHE > ~/.mas-lab/data/trace-cache).")
@click.option("--data-cache", "data_cache_dir", type=Path, default=None,
              help="Override step-cache directory (CLI > MAS_DATA_CACHE > <output_dir>/.cache). "
                   "Use a shared path to reuse computed pipeline outputs after benchmark import.")
@click.option("--force-lock", is_flag=True, default=False,
              help="Force break existing lock.")
@click.option("--flavour", default=None,
              show_default=False,
              help=(
                  "Runtime flavour name resolved to <experiment_dir>/flavours/<name>.yaml. "
                  "Defaults to experiment's default_flavour, then 'local'."
              ))
@click.option("--infra", "infra", default=None,
              show_default=False,
              help=(
                  "Infra bundle name resolved to <experiment_dir>/infra/<name>.yaml. "
                  "Selects which infrastructure services (OTel collector, storage, …) "
                  "are provisioned by service_start / service_stop pipeline steps. "
                  "Defaults to experiment's default_infra (opt-in, no default)."
              ))
@click.option("--strategy",
              type=click.Choice(["coverage", "depth"], case_sensitive=False),
              default=None,
              help=(
                  "Execution ordering strategy (overrides YAML execution.strategy). "
                  "coverage (default): breadth-first — every condition gets one run before "
                  "any gets a second run, maximising coverage after partial execution. "
                  "depth: depth-first — complete all runs for each condition before moving on."
              ))
@click.option("--set", "step_overrides", multiple=True, metavar="STEP.KEY=VALUE",
              help=(
                  "Override a pipeline step config key from the CLI. "
                  "Format: STEP_TYPE.key=value (e.g. --set export_otel.destination=mock). "
                  "Value is auto-coerced: 'true'/'false' → bool, integers → int. "
                  "Can be repeated for multiple overrides."
              ))
@click.option("-b", "--background", "background", is_flag=True, default=False,
              help="Submit via controller daemon and return immediately (print worker id).")
def run_cmd(experiment_yaml: Path, force: bool, resume: bool, benchmark_id: str | None,
            progress: bool, dry_run: bool, max_runs: int | None,
            limit_scenarios: int | None, sample_scenarios: int | None,
            single_run: bool, output_dir: Path | None, trace_cache_dir: Path | None,
            data_cache_dir: Path | None,
            force_lock: bool, flavour: str | None, infra: str | None, strategy: str | None,
            step_overrides: tuple[str, ...], background: bool) -> None:
    """Run a benchmark from an experiment YAML via the controller daemon.

    All runs are submitted to the daemon. Without -b, the CLI polls the worker
    and streams stdout/stderr until completion (same model as the UI job poll).

    Use -b/--background to submit and exit immediately with the worker id.
    """
    from mas.lab.controller.client import ControllerClient, follow_worker

    spec = {
        "experiment_yaml": str(experiment_yaml.resolve()),
        "progress": progress,
        "resume": resume,
        "force": force,
        "benchmark_id": benchmark_id,
        "dry_run": dry_run,
        "max_runs": max_runs,
        "limit_scenarios": limit_scenarios,
        "sample_scenarios": sample_scenarios,
        "single_run": single_run,
        "output_dir": str(output_dir) if output_dir else None,
        "trace_cache_dir": str(trace_cache_dir) if trace_cache_dir else None,
        "data_cache_dir": str(data_cache_dir) if data_cache_dir else None,
        "force_lock": force_lock,
        "flavour_name": flavour,
        "infra_name": infra,
        "strategy": strategy,
        "step_overrides": list(step_overrides),
    }

    client = ControllerClient()
    client.ensure_running()
    result = client.call("submit_benchmark", spec)
    worker_id = result["worker_id"]

    if background:
        click.echo(worker_id)
        raise SystemExit(0)

    detail = follow_worker(worker_id, poll=0.5, stream=True)
    ok = detail.get("status") == "completed" and (detail.get("exit_code") in (0, None))
    raise SystemExit(0 if ok else 1)


# ---------------------------------------------------------------------------
# benchmark list
# ---------------------------------------------------------------------------

@group.command("list")
@click.option("--status", default=None,
              help="Filter by status (running, completed, failed, …).")
@click.option("--experiment", type=Path, default=None,
              help="Filter to runs matching this experiment.yaml path.")
@click.option("--limit", type=int, default=20, show_default=True,
              help="Maximum number of runs to show.")
@click.option("--format", "fmt",
              type=click.Choice(["simple","plain","grid","pipe","markdown","csv","tsv","json","jsonl"]),
              default="simple", show_default=True, help="Output format.")
@click.option("-o", "--output-dir", type=Path, default=None,
              help="Benchmarks root directory.")
def list_cmd(status: str | None, experiment: Path | None, limit: int, fmt: str, output_dir: Path | None) -> None:
    """List all benchmark runs."""
    from mas.lab.cli_benchmark import list_command

    args = SimpleNamespace(status=status, experiment=experiment, limit=limit, format=fmt, output_dir=output_dir)
    raise SystemExit(list_command(args))


# ---------------------------------------------------------------------------
# benchmark show
# ---------------------------------------------------------------------------

@group.command("show")
@click.argument("target", default=None, required=False)
@click.argument("what", default="info",
                type=click.Choice(["info", "plots", "events-trace", "otel-traces"]),
                required=False)
@click.option("-r", "--recursive", is_flag=True, default=False,
              help="Show a lab or experiment directory as a hierarchical tree. "
                   "TARGET must be a path to a lab directory or experiment YAML.")
@click.option("-o", "--output-dir", type=Path, default=None)
@click.option("--trace-cache", "trace_cache_dir", type=Path, default=None,
              help="Override trace-cache directory used for cache coverage display "
                   "(CLI > MAS_TRACE_CACHE > ~/.mas-lab/data/trace-cache).")
@click.option("--format", "fmt",
              type=click.Choice(["text","json","yaml"]),
              default="text", show_default=True)
@click.option("-v", "--verbose", count=True,
              help="-v: show output artifacts (results.csv, figures)  "
                   "-vv: also show intermediate artifacts (.cache, metrics.json)  "
                   "-vvv: also show pipeline DAG with artifact lineage and provenance")
@click.option("-a", "--artifacts-only", is_flag=True, default=False,
              help="Show only the [artifacts] section, skip the scenario/run tree. "
                   "Implies -v. Useful with -t to filter by type.")
@click.option("-t", "--type", "artifact_type", default=None, metavar="TYPE",
              help="Filter artifacts by type abbreviation (e.g. CSV, PNG, Metrics). "
                   "Case-insensitive. Use 'mas-lab benchmark artifact-types' to list all.")
@click.option("-d", "--depth", "depth",
              type=click.Choice(["exp", "scenario", "item", "run"], case_sensitive=False),
              default=None, metavar="LEVEL",
              help="Limit tree depth (requires -r).  "
                   "exp: experiment headers only  "
                   "scenario: + scenarios with counts (default)  "
                   "item: + expanded item list  "
                   "run: + per-run status")
@click.option("--scenario", default=None, metavar="SCENARIO",
              help="Filter tree to a specific scenario ID (requires --recursive).")
@click.option("--item", default=None, metavar="ITEM",
              help="Filter tree to a specific dataset item ID (requires --recursive).")
@click.option("--run", "run_idx", type=int, default=None, metavar="N",
              help="Filter tree to a specific run index (requires --recursive).")
def show_cmd(target: str, what: str, recursive: bool, output_dir: "Path | None",
             trace_cache_dir: "Path | None", fmt: str, verbose: int,
             artifacts_only: bool, artifact_type: "str | None", depth: "str | None",
             scenario: "str | None", item: "str | None", run_idx: "int | None") -> None:
    """Show benchmark run details, or display a lab/experiment tree.

    TARGET is a benchmark ID (full/short UUID or 'last'), or a path to a lab
    directory / experiment YAML when used with --recursive (-r).

    WHAT can be one of: info (default), plots, events-trace, otel-traces.

    \b
    Tree mode (--recursive / -r):
      mas-lab benchmark show labs/design-space.lab/ -r
      mas-lab benchmark show labs/design-space.lab/ -r -v    # + output artifacts
      mas-lab benchmark show labs/design-space.lab/ -r -vv   # + intermediate artifacts
      mas-lab benchmark show labs/design-space.lab/ -r -d exp         # experiments only
      mas-lab benchmark show labs/design-space.lab/ -r -d item        # expand items
      mas-lab benchmark show labs/design-space.lab/01-design-patterns/ -r
      mas-lab benchmark show labs/design-space.lab/ -r --scenario pattern-cot
      mas-lab benchmark show labs/design-space.lab/ -r --item analysis-1 --run 2
      mas-lab benchmark show -r 318222ed   # look up artifact by short id
    """
    # Tree mode: -r + optional path target (defaults to CWD)
    if recursive:
        import re as _re
        # If target looks like an 8-char hex artifact ID, do a lookup.
        if target and _re.fullmatch(r'[0-9a-fA-F]{8}', target):
            from mas.lab.cli_benchmark import show_artifact_by_id_command
            raise SystemExit(show_artifact_by_id_command(
                SimpleNamespace(artifact_id=target, search_root=Path.cwd())
            ))
        _target_path = Path(target) if target else Path.cwd()
        if not _target_path.exists():
            raise click.ClickException(
                f"Path not found: {_target_path}  (--recursive requires a lab or experiment path)"
            )
        from mas.lab.cli_benchmark import show_lab_tree_command
        args = SimpleNamespace(
            target=_target_path,
            verbose=verbose,
            scenario=scenario,
            item=item,
            run_idx=run_idx,
            output_dir=output_dir,
            artifacts_only=artifacts_only,
            artifact_type=artifact_type,
            depth=depth,
        )
        raise SystemExit(show_lab_tree_command(args))

    # Standard mode: target is a benchmark ID or alias
    if not target:
        raise click.UsageError(
            "TARGET is required in non-recursive mode (a benchmark ID or 'last')."
        )
    from mas.lab.cli_benchmark import show_command

    args = SimpleNamespace(benchmark_id=target, what=what,
                           output_dir=output_dir, trace_cache_dir=trace_cache_dir,
                           format=fmt, verbose=bool(verbose))
    raise SystemExit(show_command(args))


# ---------------------------------------------------------------------------
# benchmark artifact-types
# ---------------------------------------------------------------------------

@group.command("artifact-types")
def artifact_types_cmd() -> None:
    """List all registered file artifact types with their abbreviation and description.

    The abbreviation shown in brackets (e.g. [CSV]) is what you pass to
    ``mas-lab benchmark show -r -v -t CSV`` to filter by type.
    """
    from mas.lab.artifacts import FILE_ARTIFACT_TYPES
    # Deduplicate by abbrev, preserving insertion order (first def wins)
    seen: set = set()
    rows: list = []
    for t in FILE_ARTIFACT_TYPES:
        if t.abbrev in seen:
            continue
        seen.add(t.abbrev)
        rows.append(t)
    width_abbrev = max(len(t.abbrev) for t in rows)
    width_label  = max(len(t.label)  for t in rows)
    header = f"  {'Abbrev':<{width_abbrev}}  {'Label':<{width_label}}  Description"
    print(header)
    print("  " + "-" * (len(header) - 2))
    for t in rows:
        prod = f"  (produced by: {', '.join(t.produced_by)})" if t.produced_by else ""
        print(f"  {t.abbrev:<{width_abbrev}}  {t.label:<{width_label}}  {t.description}{prod}")


# ---------------------------------------------------------------------------
# benchmark update
# ---------------------------------------------------------------------------

@group.command("update")
@click.argument("benchmark_id")
@click.option("--name", default=None, help="Set benchmark name.")
@click.option("--tags", default=None, help="Set tags (comma-separated, replaces all).")
@click.option("--add-tag", default=None, help="Add a single tag.")
@click.option("--remove-tag", default=None, help="Remove a single tag.")
@click.option("-o", "--output-dir", type=Path, default=None)
def update_cmd(benchmark_id: str, name: str | None, tags: str | None,
               add_tag: str | None, remove_tag: str | None,
               output_dir: Path | None) -> None:
    """Update benchmark metadata."""
    from mas.lab.cli_benchmark import update_command

    args = SimpleNamespace(benchmark_id=benchmark_id, name=name, tags=tags,
                           add_tag=add_tag, remove_tag=remove_tag,
                           output_dir=output_dir)
    raise SystemExit(update_command(args))


# ---------------------------------------------------------------------------
# benchmark rename
# ---------------------------------------------------------------------------

@group.command("rename")
@click.argument("benchmark_id")
@click.argument("new_slug")
@click.option("--dry-run", is_flag=True, default=False,
              help="Show what would be done without touching the filesystem.")
@click.option("-o", "--output-dir", type=Path, default=None,
              help="Override the benchmarks root directory.")
def rename_cmd(
    benchmark_id: str,
    new_slug: str,
    dry_run: bool,
    output_dir: "Path | None",
) -> None:
    """Rename a benchmark run directory to NEW_SLUG.

    Performs an atomic directory rename (same filesystem — no data copy) and
    patches the absolute path fields inside ``metadata.yaml`` so the benchmark
    remains accessible under the new name.

    \b
    Examples
    --------
    # Rename by short ID
    mas-lab benchmark rename a1b2c3d4 trip-planner-d3-gemini

    # Preview without touching files
    mas-lab benchmark rename a1b2c3d4 trip-planner-d3-gemini --dry-run
    """
    from mas.lab.cli_benchmark import rename_command

    args = SimpleNamespace(benchmark_id=benchmark_id, new_slug=new_slug,
                           dry_run=dry_run, output_dir=output_dir)
    raise SystemExit(rename_command(args))


# ---------------------------------------------------------------------------
# benchmark migrate
# ---------------------------------------------------------------------------

@group.command("migrate")
@click.argument("source_dir", type=Path, metavar="SOURCE_DIR")
@click.argument("target_dir", type=Path, metavar="TARGET_DIR", required=False)
@click.option("--no-symlink", is_flag=True, default=False,
              help="Do not replace SOURCE_DIR with a symlink after copying.")
@click.option("--dry-run", is_flag=True, default=False,
              help="Show what would be done without touching the filesystem.")
@click.option("--mas-data-root", type=Path, default=None,
              help="Override the ~/.mas-lab/labs root used for auto-derived targets "
                   "(default: ~/.mas-lab/labs).",)
def migrate_cmd(
    source_dir: Path,
    target_dir: Path | None,
    no_symlink: bool,
    dry_run: bool,
    mas_data_root: Path | None,
) -> None:
    """Move a benchmark run directory to ~/.mas-lab/labs/ (or TARGET_DIR).

    SOURCE_DIR must contain a ``metadata.yaml`` file (benchmark run folder).

    TARGET_DIR is optional — when omitted mas-lab derives a canonical path
    under ``~/.mas-lab/labs/<experiment_name>/``.

    After copying the data mas-lab patches all absolute paths inside the
    copied ``metadata.yaml`` so the benchmark remains accessible via the
    new location.

    Unless ``--no-symlink`` is set, SOURCE_DIR is replaced by a symlink that
    transparently points to TARGET_DIR, keeping any existing relative-path
    references working.

    \b
    Examples
    --------
    # Auto-derive target from the experiment name
    mas-lab benchmark migrate examples/trip-planner/output/01-semantic-grouping

    # Explicit target
    mas-lab benchmark migrate ./output/my-run ~/.mas-lab/labs/trip-planner/my-run

    # Preview without touching the filesystem
    mas-lab benchmark migrate ./output/my-run --dry-run
    """
    from mas.lab.cli_benchmark import migrate_command

    args = SimpleNamespace(
        source_dir=source_dir,
        target_dir=target_dir,
        no_symlink=no_symlink,
        dry_run=dry_run,
        mas_data_root=str(mas_data_root) if mas_data_root else None,
    )
    raise SystemExit(migrate_command(args))


# ---------------------------------------------------------------------------
# benchmark analyze
# ---------------------------------------------------------------------------

@group.command("analyze")
@click.argument("benchmark_id")
@click.option("--experiment-yaml", type=Path, default=None,
              help="Path to experiment.yaml (auto-detected if omitted).")
@click.option("-o", "--output-dir", type=Path, default=None)
def analyze_cmd(benchmark_id: str, experiment_yaml: Path | None,
                output_dir: Path | None) -> None:
    """Regenerate statistics and plots from existing results."""
    from mas.lab.cli_benchmark import analyze_command

    args = SimpleNamespace(benchmark_id=benchmark_id,
                           experiment_yaml=experiment_yaml,
                           output_dir=output_dir)
    raise SystemExit(analyze_command(args))


# ---------------------------------------------------------------------------
# benchmark export
# ---------------------------------------------------------------------------

@group.command("export")
@click.argument("benchmark_id")
@click.option("-o", "--output", type=Path, default=None,
              help="Output .tar.gz path (default: <benchmark_id>.tar.gz in cwd).")
@click.option("--no-trace-cache", is_flag=True, default=False,
              help="Exclude trace-cache entries from the archive (smaller, not re-runnable).")
@click.option("--output-dir", type=Path, default=None,
              help="Benchmark runs root (default: auto-detect).")
@click.option("--trace-cache", "trace_cache_dir", type=Path, default=None,
              help="Trace-cache directory to read from (default: ~/.mas-lab/data/trace-cache).")
def export_cmd(benchmark_id: str, output: Path | None, no_trace_cache: bool,
               output_dir: Path | None, trace_cache_dir: Path | None) -> None:
    """Pack a benchmark run into a portable .tar.gz archive.

    The archive includes the benchmark output directory (metadata.yaml,
    results.csv, plots/, traces/) and, unless --no-trace-cache is set, the
    referenced trace-cache entries.

    The archive also embeds a MANIFEST.json so that ``benchmark import`` can
    restore everything to custom directories.

    \b
    Examples
    --------
    mas-lab benchmark export abc123                 # → abc123.tar.gz in cwd
    mas-lab benchmark export abc123 -o /tmp/run.tgz
    mas-lab benchmark export abc123 --no-trace-cache  # output dir only
    """
    from mas.lab.cli_benchmark import export_command

    args = SimpleNamespace(
        benchmark_id=benchmark_id,
        output=output,
        include_trace_cache=not no_trace_cache,
        output_dir=output_dir,
        trace_cache_dir=trace_cache_dir,
    )
    raise SystemExit(export_command(args))


# ---------------------------------------------------------------------------
# benchmark import
# ---------------------------------------------------------------------------

@group.command("import")
@click.argument("tarball", type=Path)
@click.option("--output-dir", type=Path, default=None,
              help="Directory to restore the benchmark output into "
                   "(default: ~/.mas-lab/benchmarks/<benchmark_id>).")
@click.option("--trace-cache", "trace_cache_dir", type=Path, default=None,
              help="Directory to restore trace-cache entries into "
                   "(default: ~/.mas-lab/data/trace-cache or MAS_TRACE_CACHE).")
@click.option("--dry-run", is_flag=True, default=False,
              help="Show what would be extracted without touching the filesystem.")
def import_cmd(tarball: Path, output_dir: Path | None,
               trace_cache_dir: Path | None, dry_run: bool) -> None:
    """Restore a benchmark archive produced by ``benchmark export``.

    Extracts the benchmark output and trace-cache entries into the specified
    directories, then patches absolute paths inside metadata.yaml so the
    benchmark is immediately accessible via ``mas-lab benchmark show``.

    \b
    Examples
    --------
    # Restore to defaults (~/.mas-lab/)
    mas-lab benchmark import run.tar.gz

    # Restore to a temp directory for inspection / testing
    mas-lab benchmark import run.tar.gz \\
        --output-dir /tmp/test-bench \\
        --trace-cache /tmp/test-trace-cache

    # Preview without writing anything
    mas-lab benchmark import run.tar.gz --dry-run
    """
    from mas.lab.cli_benchmark import import_command

    args = SimpleNamespace(
        tarball=tarball,
        output_dir=output_dir,
        trace_cache_dir=trace_cache_dir,
        dry_run=dry_run,
    )
    raise SystemExit(import_command(args))


# ---------------------------------------------------------------------------
# benchmark follow
# ---------------------------------------------------------------------------

@group.command("follow")
@click.argument("experiment_yaml", type=Path, metavar="EXPERIMENT_YAML", required=False)
@click.option("--interval", type=float, default=5.0, show_default=True,
              help="Polling interval in seconds.")
@click.option("--once", is_flag=True, default=False,
              help="Print a single progress snapshot and exit immediately.")
@click.option("-o", "--output-dir", type=Path, default=None,
              help="Override the experiment output directory.")
def follow_cmd(experiment_yaml: Path | None, interval: float, once: bool,
               output_dir: Path | None) -> None:
    """Watch live progress of a running benchmark.

    Polls run_info.json files under the experiment output directory and
    prints a running tally of completed / failed / total runs.  Exits
    automatically when all expected runs have finished.

    Press Ctrl-C to stop watching at any time.

    Examples:

    \b
      mas-lab benchmark follow experiments/01-semantic-grouping/experiment.yaml
      mas-lab benchmark follow --once experiments/01-semantic-grouping/experiment.yaml
    """
    import json as _json
    import time

    _out: Path | None = None
    total: int | None = None

    # ---- resolve output_dir and expected total --------------------------
    if experiment_yaml is not None:
        experiment_yaml = experiment_yaml.expanduser().resolve()
        if not experiment_yaml.exists():
            raise click.ClickException(f"Experiment YAML not found: {experiment_yaml}")

        from mas.lab.lab.config import MASExperimentConfig
        exp = MASExperimentConfig.from_yaml(experiment_yaml)

        # Load dataset items (mirrors run_mas_benchmark() logic)
        dataset_items: list = []
        if exp.dataset and exp.dataset.exists():
            try:
                with open(exp.dataset) as _f:
                    _ds = _json.load(_f)
                dataset_items = _ds.get("items", [])
            except Exception:
                pass
        if not dataset_items:
            dataset_items = [{}]  # same fallback used by run_mas_benchmark

        n_runs: int = (exp.execution.n_runs if exp.execution else 1) or 1
        n_scenarios: int = len(exp.scenario_ids())
        total = n_scenarios * len(dataset_items) * n_runs

        _out = output_dir or exp.output_dir
    else:
        _out = output_dir

    if _out is None:
        raise click.ClickException(
            "Cannot determine output directory — pass EXPERIMENT_YAML or use -o/--output-dir."
        )

    _out = Path(_out).expanduser().resolve()
    if not _out.exists():
        raise click.ClickException(f"Output directory not found: {_out}")

    # ---- helpers --------------------------------------------------------
    def _snapshot():
        counts = {}
        for p in _out.rglob("run_info.json"):  # type: ignore[union-attr]
            try:
                info = _json.loads(p.read_text())
                s = str(info.get("status", "unknown"))
            except Exception:
                s = "unknown"
            counts[s] = counts.get(s, 0) + 1
        return counts

    def _render(counts, elapsed_s):
        done = counts.get("ok", 0)
        err = counts.get("error", 0)
        finished = done + err
        total_str = f"/{total}" if total is not None else ""
        pct_str = f"  {100 * finished / total:5.1f}%" if total else ""
        err_str = f"  err={err}" if err else ""
        mins, secs = divmod(int(elapsed_s), 60)
        elapsed_str = f"{mins}m{secs:02d}s" if mins else f"{secs}s"
        return f"ok={done}{err_str}  done={finished}{total_str}{pct_str}  elapsed={elapsed_str}"

    # ---- polling loop ---------------------------------------------------
    start = time.monotonic()
    try:
        while True:
            counts = _snapshot()
            finished = counts.get("ok", 0) + counts.get("error", 0)
            line = _render(counts, time.monotonic() - start)

            if once:
                click.echo(line)
                break

            # Overwrite in place using ANSI CSI 2K (erase entire line) + CR
            click.echo("\033[2K\r" + line, nl=False)

            if total is not None and finished >= total:
                click.echo("")  # final newline
                click.echo(f"Benchmark complete — {finished} runs finished.")
                break

            time.sleep(interval)

    except KeyboardInterrupt:
        click.echo("")  # clean newline on Ctrl-C


# ---------------------------------------------------------------------------
# benchmark step (list / show / restart)
# ---------------------------------------------------------------------------

@group.group("step")
def step_group() -> None:
    """Manage benchmark steps."""


@step_group.command("list")
@click.argument("benchmark_id")
@click.option("-o", "--output-dir", type=Path, default=None)
def step_list_cmd(benchmark_id: str, output_dir: Path | None) -> None:
    """List all steps in a benchmark."""
    from mas.lab.cli_benchmark import step_list_command

    args = SimpleNamespace(benchmark_id=benchmark_id, output_dir=output_dir)
    raise SystemExit(step_list_command(args))


@step_group.command("show")
@click.argument("benchmark_id")
@click.argument("step_id")
@click.option("-o", "--output-dir", type=Path, default=None)
def step_show_cmd(benchmark_id: str, step_id: str, output_dir: Path | None) -> None:
    """Show details of a specific step."""
    from mas.lab.cli_benchmark import step_show_command

    args = SimpleNamespace(benchmark_id=benchmark_id, step_id=step_id,
                           output_dir=output_dir)
    raise SystemExit(step_show_command(args))


@step_group.command("restart")
@click.argument("benchmark_id")
@click.argument("step_id")
@click.option("-o", "--output-dir", type=Path, default=None)
def step_restart_cmd(benchmark_id: str, step_id: str, output_dir: Path | None) -> None:
    """Restart a specific step."""
    from mas.lab.cli_benchmark import step_restart_command

    args = SimpleNamespace(benchmark_id=benchmark_id, step_id=step_id,
                           output_dir=output_dir)
    raise SystemExit(step_restart_command(args))


# ---------------------------------------------------------------------------
# benchmark clean
# ---------------------------------------------------------------------------

@group.command("clean")
@click.argument("experiment_yaml", type=Path, metavar="EXPERIMENT_YAML")
@click.option("--scenario", "scenarios", multiple=True, metavar="SCENARIO_ID",
              help="Scenario ID(s) to clean. Repeatable. If omitted, ALL scenarios are cleaned.")
@click.option("--dry-run", is_flag=True, default=False,
              help="Print what would be deleted without deleting anything.")
@click.option("--keep-traces", is_flag=True, default=False,
              help="Delete only the scenario run dirs; keep the global trace-cache entries.")
@click.option("-o", "--output-dir", type=Path, default=None,
              help="Override the output dir directly (use when experiment.yaml is unavailable; pass '-' as EXPERIMENT_YAML).")
def clean_cmd(
    experiment_yaml: Path,
    scenarios: tuple[str, ...],
    dry_run: bool,
    keep_traces: bool,
    output_dir: Path | None,
) -> None:
    """Delete cached runs for selected scenarios so they are re-executed on the next run.

    Examples:

    \b
    # Clean only the ToT scenario
    mas-lab benchmark clean labs/design-space.lab/01-design-patterns/experiment.yaml \\
        --scenario pattern-tree-of-thoughts

    \b
    # Dry-run: see what would be removed
    mas-lab benchmark clean labs/design-space.lab/01-design-patterns/experiment.yaml \\
        --scenario pattern-tree-of-thoughts --dry-run

    \b
    # Clean all scenarios in an experiment
    mas-lab benchmark clean labs/design-space.lab/01-design-patterns/experiment.yaml
    """
    from mas.lab.cli_benchmark import clean_command

    args = SimpleNamespace(
        experiment_yaml=experiment_yaml,
        scenarios=list(scenarios) if scenarios else None,
        dry_run=dry_run,
        keep_traces=keep_traces,
        output_dir=output_dir,
    )
    raise SystemExit(clean_command(args))


# ---------------------------------------------------------------------------
# benchmark step
# ---------------------------------------------------------------------------

@group.group("step")
def step_group() -> None:
    """Manage benchmark steps."""

@group.group("pipeline")
def pipeline_group() -> None:
    """Run a declarative post-processing pipeline (normalize, graph export, plot, …)."""


@pipeline_group.command("run")
@click.argument("config", type=Path, metavar="PIPELINE_YAML")
@click.option("--only", multiple=True, metavar="STEP",
              help="Run only these steps (dependencies included automatically).")
@click.option("--force", multiple=True, metavar="STEP",
              help="Force-rerun these steps (ignore cache).")
@click.option("--var", "template_vars", multiple=True, metavar="KEY=VALUE",
              help="Template variable(s) used in step config (e.g. --var events_jsonl=/path/events.jsonl).")
@click.option("--dry-run", is_flag=True, default=False,
              help="Propagate dry_run=True to every step: execute each step but skip real I/O.")
@click.option("--parallel", is_flag=True, default=False,
              help="Execute independent steps in parallel.")
@click.option("-o", "--output-dir", type=Path, default=None,
              help="Override the pipeline's base output directory.")
def pipeline_run_cmd(config: Path, only: tuple, force: tuple, template_vars: tuple,
                     dry_run: bool, parallel: bool, output_dir: Path | None) -> None:
    """Execute a declarative pipeline YAML."""
    import logging
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    from mas.lab.benchmark.pipelines.cli import _load_lab_custom_steps
    from mas.lab.benchmark.pipelines import Pipeline, PipelineExecutor

    _load_lab_custom_steps(config.resolve())

    parsed_template_vars = {}
    for raw in template_vars:
        if "=" not in raw:
            raise SystemExit(f"Invalid --var format: {raw!r}. Expected KEY=VALUE.")
        key, value = raw.split("=", 1)
        key = key.strip()
        if not key:
            raise SystemExit(f"Invalid --var key in: {raw!r}")
        parsed_template_vars[key] = value

    pipeline = Pipeline.from_yaml(config)
    executor = PipelineExecutor(pipeline, output_dir=output_dir)
    result = asyncio.run(executor.run(
        steps=list(only) or None,
        force_rerun=list(force) or None,
        dry_run=dry_run,
        parallel=parallel,
        template_vars=parsed_template_vars,
    ))
    print(result.summary())
    raise SystemExit(0 if result.success else 1)


@pipeline_group.command("plan")
@click.argument("config", type=Path, metavar="PIPELINE_YAML")
@click.option("--only", multiple=True, metavar="STEP")
@click.option("--force", multiple=True, metavar="STEP")
@click.option("-v", "--verbose", is_flag=True, default=False)
def pipeline_plan_cmd(config: Path, only: tuple, force: tuple, verbose: bool) -> None:
    """Show the execution plan without running any steps."""
    from mas.lab.benchmark.pipelines.cli import _load_lab_custom_steps
    from mas.lab.benchmark.pipelines import Pipeline, PipelineExecutor

    _load_lab_custom_steps(config.resolve())

    pipeline = Pipeline.from_yaml(config)
    executor = PipelineExecutor(pipeline)
    plan = executor.plan(steps=list(only) or None, force_rerun=list(force) or None)
    print(plan.summary())
    if verbose:
        for i, name in enumerate(plan.execution_order, 1):
            step = pipeline.get_step(name)
            status = "RERUN" if name in plan.steps_to_rerun else "CACHED"
            deps = ", ".join(step.depends_on) if step.depends_on else "none"
            print(f"  {i}. [{status}] {name}  deps: {deps}")


@pipeline_group.command("show")
@click.argument("config", type=Path, metavar="PIPELINE_YAML")
@click.option("-v", "--verbose", is_flag=True, default=False)
def pipeline_show_cmd(config: Path, verbose: bool) -> None:
    """Show the pipeline structure (steps and dependencies)."""
    from mas.lab.benchmark.pipelines.cli import _load_lab_custom_steps
    from mas.lab.benchmark.pipelines import Pipeline

    _load_lab_custom_steps(config.resolve())

    pipeline = Pipeline.from_yaml(config)
    print(f"Pipeline: {pipeline.config.name} v{pipeline.config.version}")
    if pipeline.config.description:
        print(f"Description: {pipeline.config.description}")
    print()
    for i, step in enumerate(pipeline.steps, 1):
        deps = ", ".join(step.depends_on) if step.depends_on else "none"
        print(f"  {i}. {step.name}  type={step.type}  deps=[{deps}]")
        if verbose:
            print(f"     config: {step.config}")


@pipeline_group.command("validate")
@click.argument("config", type=Path, metavar="PIPELINE_YAML")
def pipeline_validate_cmd(config: Path) -> None:
    """Validate a pipeline YAML (checks steps, deps, and types)."""
    from mas.lab.benchmark.pipelines.cli import _load_lab_custom_steps
    from mas.lab.benchmark.pipelines import Pipeline

    _load_lab_custom_steps(config.resolve())

    try:
        pipeline = Pipeline.from_yaml(config)
        print(f"✓ Pipeline valid: {pipeline.config.name}  ({len(pipeline.steps)} steps)")
    except Exception as exc:
        print(f"✗ Validation failed: {exc}")
        raise SystemExit(1)


# ---------------------------------------------------------------------------
# benchmark daemon — run the Benchmark Explorer as a background process
# ---------------------------------------------------------------------------
#
# PID file format  (one JSON line):
#   {"pid": 12345, "port": 8090, "output_dir": "/path/to/benches"}
#
# Location: ~/.mas-lab/daemon.pid
# ---------------------------------------------------------------------------

import json as _json
import os as _os
import signal as _signal
import subprocess as _subprocess
import sys as _sys
from pathlib import Path as _Path

_DAEMON_DIR = _Path.home() / ".mas-lab"
_DAEMON_PID = _DAEMON_DIR / "daemon.pid"


def _read_daemon_pid() -> dict | None:
    """Return the daemon metadata dict, or None if no PID file exists."""
    if not _DAEMON_PID.exists():
        return None
    try:
        return _json.loads(_DAEMON_PID.read_text())
    except Exception:
        return None


def _daemon_running(info: dict) -> bool:
    """True if the PID in *info* is still alive."""
    try:
        _os.kill(info["pid"], 0)
        return True
    except (ProcessLookupError, PermissionError, KeyError):
        return False


@group.group("daemon")
def daemon_group() -> None:
    """Manage the MAS Lab UI server as a background daemon.

    The daemon runs ``mas-lab serve`` as a detached background process
    and writes ``~/.mas-lab/daemon.pid`` so subsequent CLI/UI invocations can
    find it.

    \b
    Examples
    --------
    mas-lab benchmark daemon start -o ~/.mas-lab             # start on port 8090
    mas-lab benchmark daemon start --port 9000 -o ~/data     # custom port
    mas-lab benchmark daemon status
    mas-lab benchmark daemon stop
    """


@daemon_group.command("start")
@click.option("--port", "-p", type=int, default=8090, show_default=True,
              help="TCP port for the Benchmark Explorer.")
@click.option("-o", "--output-dir", type=Path, default=None,
              help="Benchmarks root directory (persisted in the PID file).")
@click.option("--force", is_flag=True, default=False,
              help="Kill an existing daemon before starting a new one.")
def daemon_start_cmd(port: int, output_dir: Path | None, force: bool) -> None:
    """Start the Benchmark Explorer daemon."""
    info = _read_daemon_pid()
    if info and _daemon_running(info):
        if not force:
            click.echo(
                f"Daemon already running  pid={info['pid']}  port={info['port']}\n"
                f"Use --force to restart, or: mas-lab benchmark daemon stop"
            )
            return
        # Kill and restart
        _os.kill(info["pid"], _signal.SIGTERM)
        click.echo(f"Stopped daemon  pid={info['pid']}")

    _DAEMON_DIR.mkdir(parents=True, exist_ok=True)
    # Resolve the mas-lab executable (use the one running right now via sys.argv[0])
    import shutil as _shutil
    mas_lab_bin = _shutil.which("mas-lab") or _sys.argv[0]
    cmd: list[str] = [mas_lab_bin, "serve",
                      "--port", str(port), "--no-browser"]
    if output_dir:
        cmd += ["-o", str(output_dir)]

    proc = _subprocess.Popen(
        cmd,
        stdout=_subprocess.DEVNULL,
        stderr=_subprocess.DEVNULL,
        start_new_session=True,   # detach from terminal
    )
    pid_data = {
        "pid":        proc.pid,
        "port":       port,
        "output_dir": str(output_dir) if output_dir else None,
    }
    _DAEMON_PID.write_text(_json.dumps(pid_data))
    click.echo(
        f"Daemon started  pid={proc.pid}  port={port}\n"
        f"  http://localhost:{port}\n"
        f"  PID file: {_DAEMON_PID}"
    )


@daemon_group.command("stop")
def daemon_stop_cmd() -> None:
    """Stop the running daemon."""
    info = _read_daemon_pid()
    if not info:
        click.echo("No daemon PID file found.")
        return
    if not _daemon_running(info):
        click.echo(f"Daemon not running (stale PID {info['pid']}).")
        _DAEMON_PID.unlink(missing_ok=True)
        return
    _os.kill(info["pid"], _signal.SIGTERM)
    _DAEMON_PID.unlink(missing_ok=True)
    click.echo(f"Daemon stopped  pid={info['pid']}")


@daemon_group.command("status")
def daemon_status_cmd() -> None:
    """Show daemon status."""
    info = _read_daemon_pid()
    if not info:
        click.echo("Status: stopped  (no PID file)")
        return
    alive = _daemon_running(info)
    status = "running" if alive else "stopped (stale PID)"
    click.echo(f"Status: {status}")
    click.echo(f"  pid:        {info.get('pid')}")
    click.echo(f"  port:       {info.get('port', 8090)}")
    click.echo(f"  output_dir: {info.get('output_dir', '(default)')}")
    if alive:
        click.echo(f"  url:        http://localhost:{info.get('port', 8090)}")
    else:
        _DAEMON_PID.unlink(missing_ok=True)
        click.echo("  (PID file removed)")


# ---------------------------------------------------------------------------
# benchmark step-info
# ---------------------------------------------------------------------------

@group.command("step-info")
@click.argument("step_type", required=False, default=None)
@click.option("--json-output", "json_out", is_flag=True, help="Output as JSON.")
def step_info_cmd(step_type: str | None, json_out: bool) -> None:
    """Show parameters, defaults, and artifacts for a pipeline step type.

    Without STEP_TYPE, lists all registered step types.

    \b
    Examples:
        mas-lab benchmark step-info
        mas-lab benchmark step-info export_otel
        mas-lab benchmark step-info eval_ioc --json-output
    """
    import json as _json
    import textwrap
    from mas.lab.benchmark.pipelines.pipeline import get_step_registry

    registry = get_step_registry()

    # ── List mode ──────────────────────────────────────────────────────────
    if step_type is None:
        types = sorted(set(registry.keys()))
        if json_out:
            click.echo(_json.dumps(types, indent=2))
            return
        click.echo(f"Registered step types ({len(types)}):\n")
        for t in types:
            cls = registry[t]
            # First sentence of the class docstring
            doc = (cls.__doc__ or "").strip().split("\n")[0].strip().rstrip(".")
            click.echo(f"  {t:40s}  {doc}")
        click.echo(f"\nRun: mas-lab benchmark step-info <type>  for detailed parameters.")
        return

    # ── Detail mode ────────────────────────────────────────────────────────
    cls = registry.get(step_type)
    if cls is None:
        click.secho(f"Unknown step type: {step_type!r}", fg="red")
        click.echo(f"Run 'mas-lab benchmark step-info' to list available types.")
        raise SystemExit(1)

    params = cls.PARAMS  # list[ConfigParam] — empty for steps not yet migrated
    doc = textwrap.dedent(cls.__doc__ or "").strip()

    if json_out:
        param_list = []
        for p in params:
            param_list.append({
                "name": p.name,
                "type": p.type.__name__,
                "required": p.required,
                "default": None if p.required else p.default,
                "description": p.description,
            })
        click.echo(_json.dumps({
            "type": step_type,
            "class": cls.__name__,
            "params": param_list,
        }, indent=2))
        return

    # Human-readable output
    click.echo()
    click.secho(f"Step type: {step_type}", bold=True)
    click.echo(f"Class:     {cls.__name__}")
    click.echo()

    if params:
        req_params  = [p for p in params if p.required]
        opt_params  = [p for p in params if not p.required]
        col_w = max((len(p.name) for p in params), default=12) + 2

        if req_params:
            click.secho("  Required parameters:", fg="red")
            for p in req_params:
                desc = textwrap.fill(p.description, width=70,
                                     subsequent_indent=" " * (col_w + 18))
                click.echo(f"    {p.name:{col_w}s}  {p.type.__name__:<8s}  {desc}")

        if opt_params:
            click.echo()
            click.secho("  Optional parameters (with defaults):", fg="green")
            for p in opt_params:
                default_str = p.default_repr()
                desc = textwrap.fill(p.description, width=70,
                                     subsequent_indent=" " * (col_w + 18))
                click.echo(f"    {p.name:{col_w}s}  {p.type.__name__:<8s}  "
                           f"[default: {default_str}]  {desc}")
    else:
        # Fallback: show the raw docstring which already contains "Config keys::"
        click.echo("  (No structured PARAMS declared — showing module docstring)\n")
        for line in doc.splitlines():
            click.echo(f"  {line}")

    # Manifest (inputs/outputs) if available
    manifest = cls.manifest()
    if manifest:
        click.echo()
        if manifest.inputs:
            click.secho("  Input artifacts:", fg="cyan")
            for a in manifest.inputs:
                req = "required" if "optional" not in a.kind else "optional"
                click.echo(f"    {a.name} ({req}): {a.description}")
        if manifest.outputs:
            click.secho("  Output artifacts:", fg="cyan")
            for a in manifest.outputs:
                suffix = f"  [{a.file_pattern}]" if a.file_pattern else ""
                click.echo(f"    {a.name}{suffix}: {a.description}")
    click.echo()

