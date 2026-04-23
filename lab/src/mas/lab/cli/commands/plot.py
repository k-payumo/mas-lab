"""Click commands for ``mas-lab plot``.

Source resolution
-----------------
Every plot command accepts a SOURCE argument which can be:

1. **File path** — a ``kg.json`` or ``events.jsonl`` (absolute or relative).
2. **Lab shorthand** — ``<lab>/<experiment>/<scenario>/<item>/<run>`` resolved
   under ``~/.mas-lab/labs/``.  Omitted trailing segments default to the first
   child at each level.
3. **run_id** — e.g. ``"20260224-062142-baseline-673d6359"``; searched under
   ``~/.mas-lab/data/runs/``.

The preferred input is ``kg.json`` (knowledge graph).  When an ``events.jsonl``
is given, it is loaded directly; when a ``kg.json`` is given, synthetic events
are derived automatically.  The shorthand resolver looks for ``kg.json`` first,
falling back to ``events.jsonl``.
"""
from __future__ import annotations

import sys
from pathlib import Path

import click


# ---------------------------------------------------------------------------
# Shared source resolver
# ---------------------------------------------------------------------------

def _resolve_source(source: str) -> str:
    """Resolve a SOURCE argument into an actual file path.

    Tries, in order:
      1. If source is an existing file path → return as-is.
      2. If source looks like a lab shorthand (contains ``/``) → resolve via
         :func:`mas.lab.paths.resolve_run_artifact`.
      3. Fall through to ``load_trace``'s built-in run_id resolution.
    """
    p = Path(source).expanduser()
    if p.exists():
        return str(p)

    # Lab shorthand: contains "/" and doesn't look like a real (but missing) file
    if "/" in source and not source.endswith((".jsonl", ".json")):
        try:
            from mas.lab import paths as _paths
            resolved = _paths.resolve_run_artifact(source)
            return str(resolved)
        except FileNotFoundError:
            pass  # fall through — let load_trace try run_id resolution

    return source


def _default_output(resolved_source: str, plot_kind: str, fmt: str) -> Path:
    """Derive a default output path next to the source file.

    Places the plot in the same directory as the resolved source file
    (or its parent ``traces/`` directory) with a name like
    ``trajectory.svg`` or ``multilevel-trajectory.html``.
    """
    ext_map = {
        "mermaid": ".mmd", "table": ".txt", "html": ".html",
        "svg": ".svg",
    }
    ext = ext_map.get(fmt, f".{fmt}")
    src = Path(resolved_source).expanduser()
    # If source is inside a traces/ subdir, go up one level
    parent = src.parent
    if parent.name == "traces":
        parent = parent.parent
    return parent / f"{plot_kind}{ext}"


# ---------------------------------------------------------------------------
# Plot group
# ---------------------------------------------------------------------------

@click.group("plot")
def plot_group() -> None:
    """Generate trajectory and other MAS visualisations.

    \b
    Commands:
      trajectory              Delegation-flow diagram (mermaid / table / html / svg)
      multilevel-trajectory   Multilevel swimlane diagram (html / svg)
      communication-flow      Agent-to-agent routing graph (html / mermaid)
      list                    Discover generated plot artefacts in a directory

    \b
    Source resolution (applies to trajectory, multilevel-trajectory, communication-flow):
      FILE PATH         Path to kg.json or events.jsonl (preferred: kg.json)
      LAB SHORTHAND     <lab>/<experiment>[/<scenario>/<item>/<run>]
                        resolved under ~/.mas-lab/labs/; missing segments
                        auto-expand to the first child
      RUN ID            e.g. 20260224-062142-baseline-673d6359

    \b
    Examples:
      mas-lab plot trajectory path/to/kg.json --format svg -o traj.svg
      mas-lab plot multilevel-trajectory tutorials/t3-analysis --format html -o out.html
      mas-lab plot communication-flow tutorials/t3-analysis/baseline/item1/r1
    """


# ---------------------------------------------------------------------------
# trajectory
# ---------------------------------------------------------------------------

@plot_group.command("trajectory")
@click.argument("source", metavar="SOURCE")
@click.option(
    "--format", "fmt",
    type=click.Choice(["mermaid", "table", "html", "svg"], case_sensitive=False),
    default="mermaid",
    show_default=True,
    help="Output format.",
)
@click.option(
    "--no-prompts", "no_prompts",
    is_flag=True,
    default=False,
    help="Omit task/prompt text from diagram edges.",
)
@click.option(
    "--output", "-o",
    type=Path,
    default=None,
    metavar="FILE",
    help="Write output to FILE (default: <source-dir>/trajectory.<ext>).",
)
@click.option(
    "--highlight", "highlights",
    multiple=True,
    metavar="CORR_OR_INDEX",
    help=(
        "Highlight a delegation (amber + ⚠️).  Repeat to flag multiple.  "
        "Each value is a correlation-id prefix (e.g. 'f19445b6') "
        "or a 1-based delegation index (e.g. '2')."
    ),
)
def trajectory_cmd(
    source: str,
    fmt: str,
    no_prompts: bool,
    output: Path | None,
    highlights: tuple[str, ...],
) -> None:
    """Generate an agent delegation-flow diagram.

    SOURCE can be a file path (kg.json or events.jsonl), a lab shorthand,
    or a run_id.  See ``mas-lab plot --help`` for details.

    \b
    Examples:
      mas-lab plot trajectory path/to/kg.json
      mas-lab plot trajectory tutorials/t3-analysis/baseline/item1/r1 --format svg -o traj.svg
      mas-lab plot trajectory events.jsonl --format html --highlight 2
    """
    try:
        from mas.lab.plots.trajectory import load_trace, plot_trajectory
    except ImportError as exc:  # pragma: no cover
        click.echo(f"❌  Could not import mas.lab.plots: {exc}", err=True)
        sys.exit(1)

    resolved = _resolve_source(source)
    try:
        events = load_trace(resolved)
    except FileNotFoundError as exc:
        click.echo(f"❌  {exc}", err=True)
        sys.exit(1)

    if not events:
        click.echo("⚠️  Trace is empty — no events loaded.", err=True)
        sys.exit(0)

    result = plot_trajectory(
        events,
        fmt=fmt,
        include_prompts=not no_prompts,
        highlights=list(highlights) if highlights else None,
    )

    if output is None:
        output = _default_output(resolved, "trajectory", fmt)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(result, encoding="utf-8")
    click.echo(f"✅  Written to {output}")


# ---------------------------------------------------------------------------
# multilevel-trajectory
# ---------------------------------------------------------------------------

@plot_group.command("multilevel-trajectory")
@click.argument("source", metavar="SOURCE")
@click.option(
    "--format", "fmt",
    type=click.Choice(["html", "svg"], case_sensitive=False),
    default="html",
    show_default=True,
    help="Output format.",
)
@click.option("--title", default="MAS Multilevel Trajectory", show_default=True,
              help="Diagram title.")
@click.option(
    "--width-mode", "width_mode",
    type=click.Choice(["fixed", "proportional", "log"], case_sensitive=False),
    default="log",
    show_default=True,
    help="Column-width strategy.",
)
@click.option("--no-user-actors", "no_user_actors", is_flag=True, default=False,
              help="Suppress person-icon user nodes.")
@click.option(
    "--output", "-o",
    type=Path,
    default=None,
    metavar="FILE",
    help="Write output to FILE (default: <source-dir>/multilevel-trajectory.<ext>).",
)
def multilevel_trajectory_cmd(
    source: str,
    fmt: str,
    title: str,
    width_mode: str,
    no_user_actors: bool,
    output: "Path | None",
) -> None:
    """Render a multilevel MAS swimlane diagram.

    SOURCE can be a file path (kg.json or events.jsonl), a lab shorthand,
    or a run_id.  See ``mas-lab plot --help`` for details.

    \b
    Examples:
      mas-lab plot multilevel-trajectory path/to/kg.json -o swimlane.html
      mas-lab plot multilevel-trajectory tutorials/t3-analysis -o out.html
      mas-lab plot multilevel-trajectory tutorials/t3-analysis/baseline/item1/r1 --format svg
    """
    try:
        from mas.lab.plots.multilevel_trajectory_processor import MultilevelTrajectoryPlotter
        from mas.lab.artifacts import Trajectory
    except ImportError as exc:
        click.echo(f"❌  Could not import multilevel trajectory processor: {exc}", err=True)
        sys.exit(1)

    resolved = _resolve_source(source)
    resolved_path = Path(resolved).expanduser()

    if output is None:
        output = _default_output(resolved, "multilevel-trajectory", fmt)
    output.parent.mkdir(parents=True, exist_ok=True)

    proc = MultilevelTrajectoryPlotter()
    try:
        result = proc.process(
            Trajectory(path=resolved_path if resolved_path.exists() else None,
                       run_id=resolved),
            fmt=fmt,
            title=title,
            width_mode=width_mode,
            show_user_actors=not no_user_actors,
            output=output,
        )
    except (FileNotFoundError, ValueError) as exc:
        click.echo(f"❌  {exc}", err=True)
        sys.exit(1)

    click.echo(f"✅  Written to {output}")


# ---------------------------------------------------------------------------
# communication-flow
# ---------------------------------------------------------------------------

@plot_group.command("communication-flow")
@click.argument("source", metavar="SOURCE")
@click.option(
    "--format", "fmt",
    type=click.Choice(["html", "mermaid"], case_sensitive=False),
    default="html",
    show_default=True,
    help="Output format.",
)
@click.option("--title", default="MAS Agent Communication Flow", show_default=True,
              help="Diagram title.")
@click.option(
    "--output", "-o",
    type=Path,
    default=None,
    metavar="FILE",
    help="Write output to FILE (default: <source-dir>/communication-flow.<ext>).",
)
def communication_flow_cmd(
    source: str,
    fmt: str,
    title: str,
    output: "Path | None",
) -> None:
    """Render an agent-to-agent communication flow diagram.

    SOURCE can be a file path (kg.json or events.jsonl), a lab shorthand,
    or a run_id.  See ``mas-lab plot --help`` for details.

    \b
    Examples:
      mas-lab plot communication-flow path/to/kg.json -o flow.html
      mas-lab plot communication-flow tutorials/t3-analysis/baseline/item1/r1
      mas-lab plot communication-flow tutorials/t3-analysis --format mermaid
    """
    try:
        from mas.lab.plots.communication_flow import CommunicationFlowPlotter
        from mas.lab.artifacts import Trajectory
    except ImportError as exc:
        click.echo(f"❌  Could not import communication flow plotter: {exc}", err=True)
        sys.exit(1)

    resolved = _resolve_source(source)
    resolved_path = Path(resolved).expanduser()

    if output is None:
        output = _default_output(resolved, "communication-flow", fmt)
    output.parent.mkdir(parents=True, exist_ok=True)

    proc = CommunicationFlowPlotter()
    try:
        result = proc.process(
            Trajectory(path=resolved_path if resolved_path.exists() else None,
                       run_id=resolved),
            fmt=fmt,
            title=title,
            output=output,
        )
    except (FileNotFoundError, ValueError) as exc:
        click.echo(f"❌  {exc}", err=True)
        sys.exit(1)

    click.echo(f"✅  Written to {output}")


# ---------------------------------------------------------------------------
# list
# ---------------------------------------------------------------------------

@plot_group.command("list")
@click.argument(
    "directory",
    metavar="DIR",
    default=".",
    type=click.Path(exists=True, file_okay=False, dir_okay=True, path_type=Path),
)
@click.option(
    "--traces", "show_traces",
    is_flag=True,
    default=False,
    help="Also list events.jsonl trace files.",
)
def list_cmd(directory: Path, show_traces: bool) -> None:
    """List generated plot artefacts in DIR (defaults to cwd).

    Recursively scans DIR for HTML/SVG plots and optionally events.jsonl traces,
    grouped by sub-directory and plot type.

    \b
    Examples:
      mas-lab plot list
      mas-lab plot list ~/mas-data/sre-triage --traces
    """
    directory = directory.resolve()

    html_files: list[Path] = sorted(directory.rglob("*.html"))
    svg_files:  list[Path] = sorted(directory.rglob("*.svg"))
    trace_files: list[Path] = sorted(directory.rglob("events.jsonl")) if show_traces else []

    if not html_files and not svg_files and not trace_files:
        click.echo(f"No plot artefacts found under {directory}")
        return

    PREFIXES = [
        ("multilevel_",       "Multilevel DAG",        "⏱ "),
        ("trajectory_",       "Delegation Flow",       "↗ "),
        ("commflow_",         "Communication Graph",   "⬡ "),
    ]

    def classify(p: Path) -> tuple[str, str]:
        name = p.name
        for prefix, label, icon in PREFIXES:
            if name.startswith(prefix):
                return label, icon
        return "HTML Plot", "◉ "

    by_dir: dict[str, list[tuple[str, str, Path, int]]] = {}
    for f in html_files + svg_files + trace_files:
        rel_dir = str(f.parent.relative_to(directory)) if f.parent != directory else "."
        if rel_dir not in by_dir:
            by_dir[rel_dir] = []
        if f.suffix == ".html":
            label, icon = classify(f)
        elif f.suffix == ".svg":
            label, icon = "SVG Plot", "▣ "
        else:
            label, icon = "Trace (JSONL)", "📋 "
        size_kb = f.stat().st_size // 1024
        by_dir[rel_dir].append((label, icon, f, size_kb))

    total = sum(len(v) for v in by_dir.values())
    click.echo(f"\n📂  {directory}  ({total} artefact{'s' if total != 1 else ''})\n")

    for sub, items in sorted(by_dir.items()):
        click.echo(f"  {sub}/")
        for label, icon, path, size_kb in sorted(items, key=lambda x: x[2].name):
            rel = path.relative_to(directory)
            click.echo(f"    {icon} {rel.name:<45}  {label}  ({size_kb} KB)")
        click.echo()