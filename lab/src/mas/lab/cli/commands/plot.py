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
      message-graph           Whole-run message-flow swimlane (svg)
      kg                      Interactive knowledge-graph explorer (html)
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
# message-graph
# ---------------------------------------------------------------------------

@plot_group.command("message-graph")
@click.argument("source", metavar="SOURCE")
@click.option(
    "--format", "fmt",
    type=click.Choice(["svg", "html"], case_sensitive=False),
    default="svg",
    show_default=True,
    help="Output format.",
)
@click.option(
    "--theme",
    type=click.Choice(["auto", "light", "dark"], case_sensitive=False),
    default="auto",
    show_default=True,
    help="Colour theme: auto (follow OS), light, or dark.",
)
@click.option(
    "--hover/--no-hover",
    default=True,
    show_default=True,
    help="Attach hover tooltips (HTML mode) / native SVG title elements.",
)
@click.option(
    "--time-axis/--no-time-axis",
    default=True,
    show_default=True,
    help="Draw a horizontal time axis below the diagram lanes.",
)
@click.option(
    "--respect-timing/--no-respect-timing",
    default=True,
    show_default=True,
    help="Scale box widths proportionally to LLM call duration.",
)
@click.option(
    "--title",
    default="",
    show_default=False,
    help="Diagram title (default: run_id from kg metadata).",
)
@click.option(
    "--output", "-o",
    type=Path,
    default=None,
    metavar="FILE",
    help="Write output to FILE (default: <source-dir>/message-graph.<ext>).",
)
def message_graph_cmd(
    source: str,
    fmt: str,
    theme: str,
    hover: bool,
    time_axis: bool,
    respect_timing: bool,
    title: str,
    output: "Path | None",
) -> None:
    """Render a whole-run agent message-flow swimlane diagram.

    Shows agent lanes, iteration bands, delegation + return edges, and
    tool-call indicators.  Reads kg.json (preferred) or events.jsonl.

    SOURCE can be a file path (kg.json or events.jsonl), a lab shorthand,
    or a run_id.  See ``mas-lab plot --help`` for details.

    \b
    Examples:
      mas-lab plot message-graph path/to/kg.json -o flow.svg
      mas-lab plot message-graph path/to/kg.json --format html -o flow.html
      mas-lab plot message-graph ioc-challenges/c4-smoke -o flow.svg
      mas-lab plot message-graph 20260224-062142-baseline-673d6359
    """
    try:
        from mas.lab.plots.kg_adapter import load_kg
        from mas.lab.plots.message_graph import plot_message_graph
    except ImportError as exc:
        click.echo(f"❌  Could not import message graph plotter: {exc}", err=True)
        sys.exit(1)

    resolved = _resolve_source(source)
    resolved_path = Path(resolved).expanduser()

    # Accept kg.json directly or fall back to events.jsonl path
    if resolved_path.exists() and resolved_path.suffix == ".json":
        try:
            kg = load_kg(resolved_path)
        except Exception as exc:
            click.echo(f"❌  Could not load kg.json: {exc}", err=True)
            sys.exit(1)
    elif resolved_path.exists() and resolved_path.suffix == ".jsonl":
        # Derive kg.json from sibling directory
        kg_candidate = resolved_path.parent.parent / "kg.json"
        if not kg_candidate.exists():
            kg_candidate = resolved_path.parent / "kg.json"
        if kg_candidate.exists():
            try:
                kg = load_kg(kg_candidate)
            except Exception as exc:
                click.echo(f"❌  Could not load kg.json: {exc}", err=True)
                sys.exit(1)
        else:
            click.echo(
                "❌  message-graph requires a kg.json file.  "
                "Run the normalize step first to produce kg.json.",
                err=True,
            )
            sys.exit(1)
    elif resolved_path.is_dir():
        # Directory: look for kg.json inside
        candidates = list(resolved_path.rglob("kg.json"))
        if not candidates:
            click.echo(
                f"❌  No kg.json found under {resolved_path}",
                err=True,
            )
            sys.exit(1)
        kg_path = candidates[0]
        click.echo(f"ℹ️   Using {kg_path}", err=True)
        try:
            kg = load_kg(kg_path)
        except Exception as exc:
            click.echo(f"❌  Could not load kg.json: {exc}", err=True)
            sys.exit(1)
        resolved_path = kg_path
    else:
        # Try ~/.mas-lab/labs/<source> directory first
        lab_dir = Path.home() / ".mas-lab" / "labs" / resolved
        if lab_dir.is_dir():
            candidates = list(lab_dir.rglob("kg.json"))
            if not candidates:
                click.echo(f"❌  No kg.json found under {lab_dir}", err=True)
                sys.exit(1)
            kg_path = candidates[0]
            click.echo(f"ℹ️   Using {kg_path}", err=True)
            try:
                kg = load_kg(kg_path)
            except Exception as exc:
                click.echo(f"❌  Could not load kg.json: {exc}", err=True)
                sys.exit(1)
            resolved_path = kg_path
        else:
            # Try run_id resolution via mas.lab.paths
            try:
                from mas.lab import paths as _paths
                kg_path = _paths.resolve_run_artifact(resolved, artifact="kg.json")
                kg = load_kg(kg_path)
                resolved_path = Path(kg_path)
            except Exception as exc:
                click.echo(f"❌  Could not resolve source: {exc}", err=True)
                sys.exit(1)

    if not title:
        title = kg.get("run_id") or kg.get("meta", {}).get("run_id") or ""

    content = plot_message_graph(
        kg, title=title, fmt=fmt, theme=theme, hover=hover,
        time_axis=time_axis, respect_timing=respect_timing,
    )

    if output is None:
        output = _default_output(str(resolved_path), "message-graph", fmt)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(content, encoding="utf-8")
    click.echo(f"✅  Written to {output}")


# ---------------------------------------------------------------------------# context-provenance
# ---------------------------------------------------------------------------

@plot_group.command("context-provenance")
@click.argument("source", metavar="SOURCE")
@click.option(
    "--format", "fmt",
    type=click.Choice(["svg", "html"], case_sensitive=False),
    default="html",
    show_default=True,
    help="Output format.",
)
@click.option(
    "--theme",
    type=click.Choice(["auto", "light", "dark"], case_sensitive=False),
    default="auto",
    show_default=True,
    help="Colour theme.",
)
@click.option(
    "--hover/--no-hover",
    default=True,
    show_default=True,
    help="Attach hover tooltips to SVG elements.",
)
@click.option(
    "--title",
    default="",
    show_default=False,
    help="Diagram title (default: run_id from kg metadata).",
)
@click.option(
    "--output", "-o",
    type=Path,
    default=None,
    metavar="FILE",
    help="Write output to FILE (default: <source-dir>/context-provenance.<ext>).",
)
def context_provenance_cmd(
    source: str,
    fmt: str,
    theme: str,
    hover: bool,
    title: str,
    output: "Path | None",
) -> None:
    """Render a multilevel context-provenance diagram from kg.json.

    Shows, for each LLM call, which agents and tools contributed context
    to its input — with colour-coded contributor chips and context-flow
    arrows between agent lanes.

    SOURCE accepts the same formats as message-graph.

    \b
    Examples:
      mas-lab plot context-provenance path/to/kg.json -o cp.html
      mas-lab plot context-provenance ioc-challenges/c4-smoke --format html
    """
    try:
        from mas.lab.plots.kg_adapter import load_kg
        from mas.lab.plots.multilevel_context_provenance import (
            plot_multilevel_context_provenance,
        )
    except ImportError as exc:
        click.echo(f"\u274c  Could not import context provenance plotter: {exc}", err=True)
        sys.exit(1)

    # --- source resolution (same logic as message-graph) ---
    resolved = _resolve_source(source)
    resolved_path = Path(resolved).expanduser()

    def _load_kg_from_path(p: Path):
        try:
            return load_kg(p)
        except Exception as exc:
            click.echo(f"\u274c  Could not load kg.json: {exc}", err=True)
            sys.exit(1)

    if resolved_path.exists() and resolved_path.suffix == ".json":
        kg = _load_kg_from_path(resolved_path)
    elif resolved_path.is_dir():
        candidates = list(resolved_path.rglob("kg.json"))
        if not candidates:
            click.echo(f"\u274c  No kg.json found under {resolved_path}", err=True)
            sys.exit(1)
        kg_path = candidates[0]
        click.echo(f"\u2139\ufe0f   Using {kg_path}", err=True)
        kg = _load_kg_from_path(kg_path)
        resolved_path = kg_path
    else:
        lab_dir = Path.home() / ".mas-lab" / "labs" / resolved
        if lab_dir.is_dir():
            candidates = list(lab_dir.rglob("kg.json"))
            if not candidates:
                click.echo(f"\u274c  No kg.json found under {lab_dir}", err=True)
                sys.exit(1)
            kg_path = candidates[0]
            click.echo(f"\u2139\ufe0f   Using {kg_path}", err=True)
            kg = _load_kg_from_path(kg_path)
            resolved_path = kg_path
        else:
            try:
                from mas.lab import paths as _paths
                kg_path_str = _paths.resolve_run_artifact(resolved, artifact="kg.json")
                kg = _load_kg_from_path(Path(kg_path_str))
                resolved_path = Path(kg_path_str)
            except Exception as exc:
                click.echo(f"\u274c  Could not resolve source: {exc}", err=True)
                sys.exit(1)

    if not title:
        title = kg.get("run_id") or kg.get("meta", {}).get("run_id") or ""

    content = plot_multilevel_context_provenance(
        kg, title=title, fmt=fmt, theme=theme, hover=hover
    )

    if output is None:
        output = _default_output(str(resolved_path), "context-provenance", fmt)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(content, encoding="utf-8")
    click.echo(f"\u2705  Written to {output}")


# ---------------------------------------------------------------------------# list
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


# ---------------------------------------------------------------------------
# kg — interactive knowledge-graph explorer
# ---------------------------------------------------------------------------

@plot_group.command("kg")
@click.argument("source", metavar="SOURCE")
@click.option(
    "--output", "-o",
    type=Path,
    default=None,
    metavar="FILE",
    help="Write HTML to FILE instead of opening the browser.",
)
@click.option("--title", default="", help="Widget title shown in the toolbar.")
@click.option(
    "--layout",
    type=click.Choice(["dagre", "dagre-lr", "cose-bilkent", "cose"], case_sensitive=False),
    default="dagre",
    show_default=True,
    help="Cytoscape.js layout algorithm.",
)
@click.option(
    "--panel",
    type=click.Choice(["open", "closed"], case_sensitive=False),
    default="open",
    show_default=True,
    help="Initial state of the left filter panel.",
)
@click.option(
    "--max-nodes", type=int, default=300, show_default=True,
    help="Maximum number of nodes to render.",
)
@click.option(
    "--no-open", is_flag=True, default=False,
    help="Write HTML to --output without opening the browser.",
)
def kg_cmd(
    source: str,
    output: "Path | None",
    title: str,
    layout: str,
    panel: str,
    max_nodes: int,
    no_open: bool,
) -> None:
    """Open an interactive knowledge-graph explorer in the browser.

    SOURCE is a kg.json file path, lab shorthand, or run_id.

    \b
    Examples:
      mas-lab plot kg output/kg.json
      mas-lab plot kg output/kg.json --layout cose-bilkent --panel closed
      mas-lab plot kg output/kg.json -o kg_view.html --no-open
      mas-lab plot kg tutorials/t3-analysis/baseline/item1/r1
    """
    try:
        from mas.lab.plots.kg_widget import build_standalone_html, serve_and_open
    except ImportError as exc:
        click.echo(f"❌  Could not import kg_widget: {exc}", err=True)
        sys.exit(1)

    resolved = _resolve_source(source)
    resolved_path = Path(resolved).expanduser()

    if not resolved_path.exists():
        click.echo(f"❌  File not found: {resolved}", err=True)
        sys.exit(1)

    try:
        import json as _json
        kg_data = _json.loads(resolved_path.read_text(encoding="utf-8"))
    except Exception as exc:
        click.echo(f"❌  Could not parse KG JSON: {exc}", err=True)
        sys.exit(1)

    _title = title or resolved_path.stem
    opts = {"panelMode": panel, "layout": layout, "maxNodes": max_nodes, "title": _title}

    if output is not None or no_open:
        if output is None:
            output = _default_output(resolved, "kg", "html")
        output.parent.mkdir(parents=True, exist_ok=True)
        html = build_standalone_html(kg_data, title=_title, opts=opts)
        output.write_text(html, encoding="utf-8")
        click.echo(f"✅  Written to {output}")
    else:
        serve_and_open(kg_data, title=_title, opts=opts)