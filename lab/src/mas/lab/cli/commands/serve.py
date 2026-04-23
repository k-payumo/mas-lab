"""``mas-lab serve`` — unified UI server (benchmarks + optional demo).

    mas-lab serve                                # benchmarks only (port 8090)
    mas-lab serve sre-triage                     # benchmarks + demo adapter
    mas-lab serve sre-triage --port 8088
    mas-lab serve path/to/custom-example/configs # direct path

When USE_CASE is omitted the server starts in benchmark-only mode.
When a use-case name or config path is given the demo adapter is initialised
and the demo section becomes active in the UI.

Use-case discovery follows the same rules as ``mas-lab demo``:
  1. ``mas.lab.example_paths`` entries in the nearest ``mas-workspace.yaml``
  2. ``mas.lab.example_paths`` in ``~/.mas-lab/config.yaml``
  3. ``examples/`` relative to CWD as a fallback
"""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

import click


@click.command("serve")
@click.argument("use_case", required=False, default=None, metavar="[USE_CASE]")
@click.option("--port", "-p", type=int, default=8090, show_default=True,
              help="TCP port to listen on.")
@click.option("--no-browser", is_flag=True, default=False,
              help="Do not open a browser window automatically.")
@click.option("-o", "--output-dir", type=Path, default=None,
              help="Benchmarks root / demo output directory.")
@click.option("--scenario", "-s", default=None, metavar="SCENARIO",
              help="Initial scenario for the demo (use-case mode only).")
@click.option("--reload", "with_reload", is_flag=True, default=False,
              help="Auto-restart when UI source files change (dev mode).")
@click.pass_context
def serve_cmd(ctx: click.Context,
              use_case: str | None,
              port: int,
              no_browser: bool,
              output_dir: Path | None,
              scenario: str | None,
              with_reload: bool) -> None:
    """Launch the unified MAS Lab UI server.

    Without a USE_CASE argument starts in benchmark-only mode.  Pass a
    use-case name (or a path to a configs directory) to also activate the
    interactive demo adapter.

    \b
    Examples
    --------
    mas-lab serve                     # benchmark explorer only
    mas-lab serve sre-triage          # benchmarks + demo
    mas-lab serve sre-triage -p 8088  # custom port
    mas-lab serve --no-browser        # headless (remote machine)
    mas-lab serve -o ./my-runs        # custom benchmarks root
    """
    from mas.lab.studio.server import BenchmarkUIServer

    if with_reload:
        _run_with_reload()
        return  # child process takes over from here

    if use_case is None:
        # ── Benchmark-only mode ──────────────────────────────────────────
        _print_banner(port, use_case=None)
        server = BenchmarkUIServer(port=port, benchmarks_root=output_dir)
        try:
            server.serve(open_browser=not no_browser)
        except KeyboardInterrupt:
            print("\n✓ Server stopped")
        return

    # ── Demo + benchmark mode ────────────────────────────────────────────
    ws = ctx.obj.get("workspace") if ctx.obj else None
    if ws is None:
        try:
            from mas.runtime.workspace_config import WorkspaceConfig
            ws = WorkspaceConfig.load()
        except ImportError:
            ws = None

    # Reuse path-resolution helpers from cli_demo
    from mas.lab.cli_demo import (
        _load_search_paths,
        _resolve_use_case,
        _list_available_use_cases,
        _find_lab_yaml,
    )
    from mas.lab.lab.config import discover_scenario_stems

    search_paths = _load_search_paths(ws)
    configs_dir = _resolve_use_case(use_case, search_paths)

    if configs_dir is None:
        available = _list_available_use_cases(search_paths)
        click.echo(f"❌ Use case not found: '{use_case}'")
        if search_paths:
            click.echo(f"\n  Searched: {', '.join(str(p) for p in search_paths)}")
        if available:
            click.echo("\nAvailable use cases:")
            for uc in available:
                click.echo(f"  mas-lab serve {uc}")
        raise SystemExit(1)

    # Resolve scenario
    scenarios   = discover_scenario_stems(configs_dir)
    use_scenario = scenario or (scenarios[0] if scenarios else "baseline")

    # Look for companion lab.yaml
    lab_yaml = _find_lab_yaml(use_case, configs_dir, search_paths)
    lab_cfg  = None
    if lab_yaml:
        try:
            from mas.lab.lab.config import LabConfig
            lab_cfg = LabConfig.from_yaml(lab_yaml)
            if lab_cfg.mas:
                configs_dir = lab_cfg.mas.configs_dir
            ids = lab_cfg.scenario_ids()
            if ids:
                scenarios = ids
            if not scenario and lab_cfg.mas:
                use_scenario = lab_cfg.mas.base_scenario
            if lab_cfg.ui and lab_cfg.ui.port is not None and port == 8090:
                port = lab_cfg.ui.port
        except Exception as exc:
            click.echo(f"⚠️  Warning: could not load lab.yaml ({exc}), using defaults")
            lab_yaml = None
            lab_cfg  = None
        else:
            os.environ["MAS_LAB_CONFIG"] = str(lab_yaml)

    # Environment variables expected by the controller adapter
    os.environ["MAS_CONFIG_DIR"] = str(configs_dir)
    os.environ["MAS_SCENARIO"]   = use_scenario
    os.environ["UI_PORT"]        = str(port)

    use_case_dir = configs_dir.parent
    _output_dir  = (
        output_dir
        or (lab_cfg.output_dir if lab_cfg is not None else None)
        or (use_case_dir / "output")
    )
    _output_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("UI_FEED_PATH",    str(_output_dir))
    os.environ.setdefault("UI_RUN_ID_FILE",  str(_output_dir / "current_run_id.txt"))

    _print_banner(port, use_case=use_case,
                  configs_dir=configs_dir,
                  scenario=use_scenario,
                  scenarios=scenarios,
                  lab_yaml=lab_yaml)

    # Build controller adapter (provides demo routes)
    from mas.lab.studio.server import BenchmarkUIServer, ControllerAdapter

    try:
        ctrl_adapter = ControllerAdapter(
            lab_config_path=lab_yaml,
            use_case=use_case,
            output_dir=_output_dir,
            start_ws=True,
        )
    except Exception as exc:
        click.echo(
            f"⚠️  Warning: controller adapter init failed ({exc}), "
            "running without demo features"
        )
        ctrl_adapter = None

    server = BenchmarkUIServer(
        port=port,
        benchmarks_root=output_dir,
        controller_adapter=ctrl_adapter,
    )
    try:
        server.serve(open_browser=not no_browser)
    except KeyboardInterrupt:
        print("\n✓ Server stopped")


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _print_banner(port: int, *,
                  use_case: str | None,
                  configs_dir: Path | None = None,
                  scenario: str | None = None,
                  scenarios: list[str] | None = None,
                  lab_yaml: Path | None = None) -> None:
    print()
    print("=" * 60)
    if use_case:
        print(f"  MAS Lab Serve — {use_case}")
    else:
        print("  MAS Lab Serve — benchmark explorer")
    print("=" * 60)
    if configs_dir:
        print(f"  Config dir : {configs_dir}")
    if scenario:
        print(f"  Scenario   : {scenario}")
    if scenarios and len(scenarios) > 1:
        print(f"  Scenarios  : {', '.join(scenarios)}")
    if lab_yaml:
        print(f"  Lab config : {lab_yaml}")
    print(f"  UI         : http://localhost:{port}")
    print()
    print("  Press Ctrl+C to stop")
    print()


# ---------------------------------------------------------------------------
# Hot-reload helpers
# ---------------------------------------------------------------------------

_UI_EXTENSIONS = {".py", ".js", ".css", ".html"}


def _ui_watch_dirs() -> list[Path]:
    """Directories to monitor for source-file changes."""
    here = Path(__file__).resolve()
    # Walk up to find the mas-lab package root in the source tree
    # Typical layout: .../mas-lab/src/mas/lab/cli/commands/serve.py
    #   → watch .../mas-lab/src/
    #   → also watch .../mas-lab/components/bench/src/ (server.py + app.js live there)
    for _ in range(6):
        here = here.parent
        if (here / "pyproject.toml").exists():
            dirs = [here / "src"]
            bench_src = here / "components" / "bench" / "src"
            if bench_src.exists():
                dirs.append(bench_src)
            return dirs
    return [Path(__file__).resolve().parent.parent.parent]


def _snapshot(dirs: list[Path]) -> dict[Path, float]:
    """Return {path: mtime} for every watched file under dirs."""
    snap: dict[Path, float] = {}
    for d in dirs:
        if not d.exists():
            continue
        for p in d.rglob("*"):
            if p.is_file() and p.suffix in _UI_EXTENSIONS:
                try:
                    snap[p] = p.stat().st_mtime
                except OSError:
                    pass
    return snap


def _run_with_reload() -> None:
    """Spawn the real server in a subprocess and re-exec on file change.

    Removes ``--reload`` from sys.argv before re-execing so the child runs
    in normal (non-watcher) mode.  The watcher loop lives entirely in this
    parent process.
    """
    import subprocess

    # Build child argv: same interpreter + same args but without --reload
    child_argv = [sys.executable] + [
        a for a in sys.argv if a not in ("--reload",)
    ]
    watch_dirs = _ui_watch_dirs()
    click.echo(f"[reload] Watching {', '.join(str(d) for d in watch_dirs)}")
    click.echo("[reload] Server will auto-restart when source files change.")
    click.echo("[reload] Press Ctrl+C twice to exit.\n")

    snap = _snapshot(watch_dirs)

    while True:
        proc = subprocess.Popen(child_argv)
        try:
            while True:
                time.sleep(1)
                new_snap = _snapshot(watch_dirs)
                added    = set(new_snap) - set(snap)
                removed  = set(snap) - set(new_snap)
                modified = {p for p in new_snap if new_snap[p] != snap.get(p)}
                if added or removed or modified:
                    for p in sorted(added | removed | modified):
                        click.echo(f"[reload] changed: {p.name}")
                    click.echo("[reload] Restarting server...\n")
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                    snap = new_snap
                    break  # restart outer loop → spawn new child
        except KeyboardInterrupt:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            raise SystemExit(0)
