"""bench group — trajectory visualization for MAS execution graphs.

Sub-commands
------------
plot [TRAJECTORY_FILE|-]
    Render a trajectory NDJSON dump as an ASCII Gantt chart.

Consume from ``mas-lab graph dump -f trajectory``::

    mas-lab graph dump SESSION_ID -f trajectory -o - | mas-ctl bench plot
    mas-ctl bench plot results/trip-planner-r1.trajectory.ndjson

For full pipeline execution, see ``mas-lab pipe``::

    mas-lab pipe run graph-dump session_id=SESSION_ID ! gantt-plot width=80

Trajectory NDJSON format (version 1)
--------------------------------------
Each line is a JSON object with the following fields::

    {
      "v":          "1",               // format version
      "id":         "abc123",          // unique node id within session
      "node_type":  "AgentCall",       // ontology node type
      "span_level": "agent",           // session | mas | agent | call | tool
      "depth":      1,                 // call-tree depth (0 = session root)
      "parent_id":  "session-trip-…",  // parent node id (null for root)
      "label":      "moderator",       // human-readable name
      "session_id": "trip-planner/…",  // structured session identifier
      "start_time": 1772035854.25,     // UNIX timestamp (float, seconds)
      "end_time":   1772035864.25,     // UNIX timestamp (float, seconds)
      "duration":   10.0               // seconds (end - start, rounded 4dp)
    }

Lines are sorted by ``start_time``.  Nodes without timing are omitted.
"""
from __future__ import annotations

import json
import math
import sys
from typing import Any, Dict, List, Optional, TYPE_CHECKING

import click

if TYPE_CHECKING:
    from typing import TypedDict


# ---------------------------------------------------------------------------
# Trajectory format spec (version 1)
# ---------------------------------------------------------------------------

TRAJECTORY_VERSION = "1"

try:
    from typing import TypedDict as _TypedDict  # type: ignore[assignment]

    class TrajectorySpan(_TypedDict, total=False):
        """One span in a trajectory NDJSON stream (format version 1).

        Required fields
        ~~~~~~~~~~~~~~~
        v           Format version string, always ``"1"``.
        id          Unique node identifier within the session.
        node_type   Ontology node type (Session, MASCall, AgentCall, LLMCall,
                    ToolCall, ProcessingCall, TaskCall).
        start_time  Span start as a UNIX timestamp (float, seconds).
        end_time    Span end as a UNIX timestamp (float, seconds).

        Optional / enrichment fields
        ~~~~~~~~~~~~~~~~~~~~~~~~~~~~
        span_level  Coarse grouping level: session | mas | agent | call | tool.
        depth       Call-tree depth (0 = session root).
        parent_id   Parent node id; None for root spans.
        label       Human-readable name (agent name, tool name, …).
        session_id  Structured session identifier (e.g. ``trip-planner/…``).
        duration    Pre-computed duration in seconds (round(end - start, 4)).
        """

        v:          str
        id:         str
        node_type:  str
        span_level: str
        depth:      int
        parent_id:  Optional[str]
        label:      str
        session_id: str
        start_time: float
        end_time:   float
        duration:   Optional[float]

except Exception:  # pragma: no cover
    pass


# ---------------------------------------------------------------------------
# Rendering helpers
# ---------------------------------------------------------------------------

_FILLED  = "█"
_LIGHT   = "░"
_INDENT  = "  "


def _bar(start: float, end: float, t_min: float, t_max: float, width: int) -> str:
    """Return a proportional bar string of `width` characters."""
    total = t_max - t_min
    if total <= 0:
        return _FILLED * width
    l = int(math.floor((start - t_min) / total * width))
    r = int(math.ceil((end   - t_min) / total * width))
    r = min(r, width)
    l = min(l, width)
    return " " * l + _FILLED * max(r - l, 1) + _LIGHT * (width - r)


def _load_spans(source: Optional[str]) -> List[Dict[str, Any]]:
    """Load NDJSON spans from a file path, stdin ("-"), or stdin (None).

    Skips blank lines and invalid JSON.  Skips non-object JSON values.
    """
    if source and source != "-":
        raw_lines: List[str] = open(source, encoding="utf-8").readlines()
    else:
        raw_lines = sys.stdin.readlines()

    spans: List[Dict[str, Any]] = []
    for raw in raw_lines:
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            spans.append(obj)
    return spans


# ---------------------------------------------------------------------------
# click group + command
# ---------------------------------------------------------------------------

@click.group()
def group() -> None:
    """Trajectory visualization and benchmarking analysis."""


@group.command("plot")
@click.argument("trajectory_file", required=False, default=None,
                metavar="[TRAJECTORY_FILE|-]")
@click.option("--width",  default=60,  show_default=True,
              help="Width of the Gantt bars in characters.")
@click.option("--levels", default=None,
              help="Comma-separated span levels to show, e.g. 'session,agent,call'.")
@click.option("--max-label", default=30, show_default=True,
              help="Max characters for the label column.")
def plot_cmd(
    trajectory_file: Optional[str],
    width: int,
    levels: Optional[str],
    max_label: int,
) -> None:
    """Render a trajectory dump as an ASCII Gantt chart.

    Reads trajectory NDJSON from TRAJECTORY_FILE or stdin (``-`` or omit).

    \b
    Pipe from mas-lab::

        mas-lab graph dump SESSION_ID -f trajectory -o - | mas-ctl bench plot

    From a file::

        mas-ctl bench plot results/trip.trajectory.ndjson --width 80

    For a full pipeline with parameter passing, see::

        mas-lab pipe run graph-dump session_id=SESSION_ID ! gantt-plot width=80
    """
    spans = _load_spans(trajectory_file)
    if not spans:
        click.echo("No spans found.", err=True)
        sys.exit(1)

    # Optional level filter (span_level or node_type)
    level_filter: Optional[set] = None
    if levels:
        level_filter = {s.strip() for s in levels.split(",")}

    # Compute global time bounds
    timed = [
        s for s in spans
        if s.get("start_time") is not None and s.get("end_time") is not None
    ]
    if not timed:
        click.echo("No timed spans found — cannot render Gantt chart.", err=True)
        sys.exit(1)

    t_min = min(s["start_time"] for s in timed)
    t_max = max(s["end_time"]   for s in timed)

    # Sort: shallower spans first, then by start_time
    all_spans = sorted(
        timed,
        key=lambda s: (s.get("depth", 0), s.get("start_time", 0)),
    )

    # Apply level filter
    if level_filter:
        all_spans = [
            s for s in all_spans
            if s.get("span_level", "") in level_filter
            or s.get("node_type", "") in level_filter
        ]

    if not all_spans:
        click.echo("No spans match the level filter.", err=True)
        sys.exit(1)

    # Render
    click.echo()
    label_w = max_label
    total_w = label_w + 2 + width + 2 + 8

    click.echo(f"{'Span':<{label_w}}  {'Timeline':<{width}}  {'Duration':>8}")
    click.echo("─" * total_w)

    for s in all_spans:
        depth     = s.get("depth", 0)
        label_raw = s.get("label", s.get("node_type", "?"))
        start     = s["start_time"]
        end       = s["end_time"]
        duration  = s.get("duration") or (end - start)

        indent = _INDENT * depth
        label  = indent + label_raw
        if len(label) > label_w:
            label = label[: label_w - 1] + "…"

        bar = _bar(start, end, t_min, t_max, width)
        dur = f"{duration:>7.2f}s"
        click.echo(f"{label:<{label_w}}  {bar}  {dur}")

    click.echo("─" * total_w)
    total_dur = t_max - t_min
    click.echo(f"{'Total':<{label_w}}  {' ' * width}  {total_dur:>7.2f}s")
    click.echo()
