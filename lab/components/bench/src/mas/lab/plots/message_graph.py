"""MessageGraphPlotter — whole-run agent message-flow diagram.

Each LLM call is rendered as a numbered, coloured rectangle on its agent's
swim-lane.  Rectangles are ordered left-to-right by ``startTime``.  Elbow-
routed arrows connect consecutive LLM calls, showing the chronological flow
of control through the system.

Diagram elements
----------------
* **Agent swim-lanes** — one horizontal row per agent, labelled on the left.
  Lanes are ordered by the agent's first LLM call.
* **Iteration bands** — vertical stripe groups defined by the root-agent's
  own LLM call boundaries (each root LLM call starts a new iteration).
* **LLM-call boxes** — numbered rectangles, coloured per agent, fixed width.
* **Chronological-flow arrows** — elbow paths from box *i* → box *i+1*:

  - **same lane**: plain horizontal segment.
  - **going down**: horizontal to target centre-x, then vertical ↓ into box top.
  - **going up**: 2 px jog right, then vertical ↑ to target lane, then
    horizontal → left edge of target box.

* **Tool-call squares** — small grey squares below any LLM-call box that
  spawned tool calls.

Input
-----
``kg.json`` loaded as a Python dict (via :func:`~mas.lab.plots.kg_adapter.load_kg`).

Output
------
A self-contained SVG string, or an HTML page wrapping that SVG with zoom /
download controls.

Usage
-----
Direct Python API::

    from mas.lab.plots.message_graph import plot_message_graph
    from mas.lab.plots.kg_adapter import load_kg

    kg   = load_kg("path/to/kg.json")
    svg  = plot_message_graph(kg, title="SRE Triage — Baseline")
    html = plot_message_graph(kg, title="SRE Triage — Baseline", fmt="html")

``mas-lab`` CLI::

    mas-lab plot message-graph path/to/kg.json -o flow.svg
    mas-lab plot message-graph ioc-challenges/c4-smoke --format html

Pipeline YAML::

    - name: message-graph
      type: plot_message_graph
      depends_on: [normalize]
      config:
        output: reports/message-graph.svg
        title: "C4 Baseline — Message Graph"
"""
from __future__ import annotations

import bisect
import html as _html
from pathlib import Path
from typing import Any

from mas.lab.plots.kg_adapter import KGView
from mas.lab.processor import Processor, register
from mas.lab.artifacts import Trajectory, PlotFile

# ---------------------------------------------------------------------------
# Layout constants  (px, matching the reference /tmp/agent-flow.svg)
# ---------------------------------------------------------------------------

_MARGIN_LEFT   = 130   # room for agent lane labels
_MARGIN_RIGHT  = 24    # right padding
_MARGIN_TOP    = 52    # room for title and iteration labels
_MARGIN_BOTTOM = 44    # room for tool squares below the bottom lane

_LANE_STEP = 44        # px between lane centres
_SLOT_W    = 46        # px per LLM-call x-slot (equal width)
_BOX_H     = 22        # px height of each LLM-call rectangle
_BOX_PAD   = 5         # px between box edge and slot edge on each side
_BOX_W     = _SLOT_W - 2 * _BOX_PAD   # = 36 px

_TOOL_TICK_H = 5       # px tick from box bottom to tool-square row
_TOOL_SIZE   = 8       # px side of each tool-call square
_TOOL_GAP    = 2       # px gap between consecutive tool squares

_LEGEND_SWATCH = 12    # px side of legend color swatch
_LEGEND_STEP   = 90    # px per legend item (swatch + gap + text + spacing)
_LEGEND_H      = 28    # px reserved at the bottom for the inline legend
_TIME_AXIS_H   = 28    # px reserved for the time axis row (when time_axis=True)
_BOX_W_MIN     = 20    # minimum box width in respect_timing mode

# ---------------------------------------------------------------------------
# Colours
# ---------------------------------------------------------------------------

_AGENT_PALETTE = [
    "#CFA84B",  # golden
    "#A6C972",  # green
    "#DE895E",  # orange
    "#2CC3D4",  # cyan
    "#84C1F7",  # light blue
    "#9C95E9",  # purple
    "#D692D6",  # pink
    "#46B991",  # teal
    "#F06B6B",  # red
    "#FFB347",  # peach
]


def _agent_color(idx: int) -> str:
    return _AGENT_PALETTE[idx % len(_AGENT_PALETTE)]


def _dur_str(start: float, end: float | None) -> str:
    """Human-readable call duration (ms or s)."""
    if end is None or end <= start:
        return "\u2014"
    d = end - start
    return f"{d * 1000:.0f} ms" if d < 1.0 else f"{d:.2f} s"


def _preview(text: Any, n: int = 350) -> str:
    """Truncate text for tooltip display."""
    if not text:
        return "(empty)"
    t = str(text).strip()
    return t if len(t) <= n else t[:n] + "\u2026"


def _tip_attrs(label: str, body: str) -> str:
    """Return data-tip-label + data-tip-body attribute string for SVG elements."""
    le = _html.escape(label, quote=True)
    be = _html.escape(body, quote=True).replace("\n", "&#10;")
    return f' data-tip-label="{le}" data-tip-body="{be}"'


# ---------------------------------------------------------------------------
# Theme system — CSS custom properties
# ---------------------------------------------------------------------------

# Light theme token values
_LIGHT: dict[str, str] = {
    "mg-bg":         "#ffffff",
    "mg-band":       "#f0f4ff",
    "mg-band-alt":   "#e8ecfa",
    "mg-band-lbl":   "#888",
    "mg-lane":       "#ccc",
    "mg-lane-lbl":   "#444",
    "mg-edge":       "#888",
    "mg-arrow":      "#888",
    "mg-tool-sq":    "#ccc",
    "mg-tool-tick":  "#aaa",
    "mg-title":      "#333",
    "mg-legend-sep": "#e0e4ef",
    "mg-legend-lbl": "#555",
}

# Dark theme token values  (Catppuccin Mocha palette)
_DARK: dict[str, str] = {
    "mg-bg":         "#181825",
    "mg-band":       "#1e1e2e",
    "mg-band-alt":   "#24273a",
    "mg-band-lbl":   "#6c7086",
    "mg-lane":       "#313244",
    "mg-lane-lbl":   "#cdd6f4",
    "mg-edge":       "#585b70",
    "mg-arrow":      "#585b70",
    "mg-tool-sq":    "#45475a",
    "mg-tool-tick":  "#45475a",
    "mg-title":      "#cdd6f4",
    "mg-legend-sep": "#313244",
    "mg-legend-lbl": "#a6adc8",
}


def _vars_block(tokens: dict[str, str], indent: str = "  ") -> str:
    """Render a theme dict as CSS custom property declarations."""
    return "".join(f"{indent}--{k}: {v};\n" for k, v in tokens.items())


# Static CSS class rules — all colours via var()
_SVG_CLASS_STYLES = """\
  .mg-bg           { fill: var(--mg-bg); }
  .iteration-band  { fill: var(--mg-band); }
  .iteration-band--alt { fill: var(--mg-band-alt); }
  .iteration-label { font: bold 10px sans-serif; text-anchor: middle;
                     fill: var(--mg-band-lbl); }
  .lane-line       { stroke: var(--mg-lane); stroke-width: 1; fill: none; }
  .lane-label      { font: 12px sans-serif; text-anchor: end;
                     dominant-baseline: middle; fill: var(--mg-lane-lbl); }
  .graph-edge      { fill: none; stroke: var(--mg-edge); stroke-width: 1.5; }
  .mg-arrow-path   { fill: var(--mg-arrow); }
  .turn-rect       { }
  .turn-label      { font: bold 10px sans-serif; text-anchor: middle;
                     dominant-baseline: middle; fill: white; }
  .tool-tick       { stroke: var(--mg-tool-tick); stroke-width: 1; }
  .tool-square     { fill: var(--mg-tool-sq); }
  .graph-title     { font: bold 13px sans-serif; text-anchor: middle;
                     fill: var(--mg-title); }
  .legend-sep      { stroke: var(--mg-legend-sep); stroke-width: 1; }
  .legend-label    { font: 11px sans-serif; dominant-baseline: middle;
                     fill: var(--mg-legend-lbl); }
  .time-axis-line  { stroke: var(--mg-lane); stroke-width: 1; fill: none; }
  .time-tick       { stroke: var(--mg-lane); stroke-width: 1; }
  .time-label      { font: 9px sans-serif; text-anchor: middle;
                     fill: var(--mg-band-lbl); }
"""


def _build_svg_css(theme: str, standalone: bool = True) -> str:
    """Return the full CSS to embed in the SVG ``<style>`` block.

    ``standalone=True`` (SVG file): embed theme variables directly, including
    a ``@media (prefers-color-scheme: dark)`` rule when *theme* is ``"auto"``.

    ``standalone=False`` (SVG inside HTML): only emit light defaults — the HTML
    wrapper injects dark overrides via ``html[data-theme="dark"]``.
    """
    light = _vars_block(_LIGHT)
    dark  = _vars_block(_DARK)

    if not standalone:
        # HTML wrapper handles dark mode; just supply light defaults
        var_css = f":root {{\n{light}}}\n"
    elif theme == "dark":
        var_css = f":root {{\n{dark}}}\n"
    elif theme == "light":
        var_css = f":root {{\n{light}}}\n"
    else:  # "auto"
        var_css = (
            f":root {{\n{light}}}\n"
            f"@media (prefers-color-scheme: dark) {{\n"
            f"  :root {{\n{_vars_block(_DARK, '    ')}  }}\n"
            f"}}\n"
        )
    return var_css + _SVG_CLASS_STYLES

_HTML_WRAPPER = """\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"/>
<title>{title}</title>
<script>
/* Anti-FOUC: apply theme before first paint */
(function() {{
  var t = localStorage.getItem('mg-theme') || '{initial_theme}';
  var eff = t === 'auto'
    ? (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')
    : t;
  document.documentElement.setAttribute('data-theme', eff);
}})();
</script>
<style>
  /* ── Chrome custom properties ── */
  :root {{
    --ch-bg: #f3f4f6; --ch-header: #ffffff; --ch-border: #e5e7eb;
    --ch-text: #111827; --ch-ctrl: #e5e7eb; --ch-ctrl-hover: #d1d5db;
    --ch-shadow: rgba(0,0,0,.12);
  }}
  /* ── Dark overrides — chrome + SVG tokens ── */
  html[data-theme="dark"] {{
    --ch-bg: #1e1e2e; --ch-header: #181825; --ch-border: #313244;
    --ch-text: #cdd6f4; --ch-ctrl: #313244; --ch-ctrl-hover: #45475a;
    --ch-shadow: rgba(0,0,0,.4);
    --mg-bg: #181825; --mg-band: #1e1e2e; --mg-band-alt: #24273a;
    --mg-band-lbl: #6c7086; --mg-lane: #313244; --mg-lane-lbl: #cdd6f4;
    --mg-edge: #585b70; --mg-arrow: #585b70;
    --mg-tool-sq: #45475a; --mg-tool-tick: #45475a;
    --mg-title: #cdd6f4; --mg-legend-sep: #313244; --mg-legend-lbl: #a6adc8;
  }}
  /* ── Layout ── */
  *, *::before, *::after {{ box-sizing: border-box; }}
  body {{ background: var(--ch-bg); color: var(--ch-text);
          font-family: system-ui, sans-serif; margin: 0;
          transition: background .2s, color .2s; }}
  header {{ padding: 8px 12px; background: var(--ch-header);
            border-bottom: 1px solid var(--ch-border);
            display: flex; align-items: center; gap: 8px; }}
  header h1 {{ font-size: 14px; margin: 0; flex: 1; color: var(--ch-text); }}
  .ctrl {{ background: var(--ch-ctrl); border: 1px solid var(--ch-border);
           color: var(--ch-text); padding: 4px 10px; border-radius: 4px;
           cursor: pointer; font-size: 13px; transition: background .15s; }}
  .ctrl:hover {{ background: var(--ch-ctrl-hover); }}
  #container {{ overflow: auto; padding: 20px; }}
  #container svg {{ border-radius: 6px; box-shadow: 0 2px 12px var(--ch-shadow); }}
  .legend {{ display: flex; gap: 18px; font-size: 11px; padding: 6px 12px;
             background: var(--ch-header); border-top: 1px solid var(--ch-border);
             flex-wrap: wrap; color: var(--ch-text); }}
  .legend-item {{ display: flex; align-items: center; gap: 5px; }}
  .legend-swatch {{ width: 14px; height: 14px; border-radius: 2px; flex-shrink: 0; }}
  /* ── Tooltip panel ── */
  #mg-tip {{
    position: fixed; display: none; pointer-events: none; z-index: 9999;
    background: var(--ch-header); color: var(--ch-text);
    border: 1px solid var(--ch-border); border-radius: 6px;
    box-shadow: 0 4px 16px var(--ch-shadow);
    max-width: 440px; max-height: 380px; overflow-y: auto;
  }}
  #mg-tip-hd {{
    font-weight: 700; font-size: 12px; padding: 6px 10px 5px;
    border-bottom: 1px solid var(--ch-border);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }}
  #mg-tip-bd {{
    padding: 6px 10px; white-space: pre-wrap;
    font-family: ui-monospace, 'Cascadia Code', monospace;
    font-size: 11px; opacity: 0.9; line-height: 1.5;
  }}
  [data-tip-label] {{ cursor: pointer; }}
</style>
</head>
<body>
<header>
  <h1>{title}</h1>
  <button class="ctrl" id="theme-toggle" onclick="cycleTheme()" title="Toggle theme">⚙ Auto</button>
  <button class="ctrl" onclick="zoom(1.25)">&#43;</button>
  <button class="ctrl" onclick="zoom(0.8)">&minus;</button>
  <button class="ctrl" onclick="resetZoom()">Reset</button>
  <button class="ctrl" onclick="downloadSvg()">&#8595; SVG</button>
</header>
<div id="container">{svg}</div>
<div class="legend" id="legend"></div>
<div id="mg-tip"><div id="mg-tip-hd"></div><div id="mg-tip-bd"></div></div>
<script>
const THEMES = ['auto', 'light', 'dark'];
const ICONS  = {{'auto': '⚙ Auto', 'light': '☀ Light', 'dark': '☾ Dark'}};
const KEY    = 'mg-theme';
let scale    = 1;
const svgEl  = document.querySelector('#container svg');

function getStored() {{ return localStorage.getItem(KEY) || '{initial_theme}'; }}

function applyTheme(t) {{
  const eff = t === 'auto'
    ? (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')
    : t;
  document.documentElement.setAttribute('data-theme', eff);
  const btn = document.getElementById('theme-toggle');
  if (btn) btn.textContent = ICONS[t] || t;
}}

function cycleTheme() {{
  const next = THEMES[(THEMES.indexOf(getStored()) + 1) % THEMES.length];
  localStorage.setItem(KEY, next);
  applyTheme(next);
}}

applyTheme(getStored());
window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {{
  if (getStored() === 'auto') applyTheme('auto');
}});

function zoom(f) {{
  scale *= f;
  svgEl.style.transform = 'scale(' + scale + ')';
  svgEl.style.transformOrigin = 'top left';
}}
function resetZoom() {{ scale = 1; svgEl.style.transform = ''; }}
function downloadSvg() {{
  const blob = new Blob([svgEl.outerHTML], {{type: 'image/svg+xml'}});
  const a = document.createElement('a'); a.href = URL.createObjectURL(blob);
  a.download = 'message-graph.svg'; a.click();
}}

const swatches = {{}};
svgEl.querySelectorAll('[data-agent]').forEach(el => {{
  const agent = el.getAttribute('data-agent');
  const color = el.getAttribute('data-color');
  if (agent && color) swatches[agent] = color;
}});
const legend = document.getElementById('legend');
Object.entries(swatches).forEach(([agent, color]) => {{
  const item = document.createElement('div'); item.className = 'legend-item';
  item.innerHTML = '<div class="legend-swatch" style="background:' + color + '"></div>' + agent;
  legend.appendChild(item);
}});

// ── Tooltips ───────────────────────────────────────────────────────
const _tip = document.getElementById('mg-tip');
const _tipHd = document.getElementById('mg-tip-hd');
const _tipBd = document.getElementById('mg-tip-bd');

function _posTip(e) {{
  const m = 16, tw = _tip.offsetWidth || 440, th = _tip.offsetHeight || 200;
  let l = e.clientX + m, t = e.clientY - 30;
  if (l + tw > window.innerWidth)  l = e.clientX - tw - m;
  if (t + th > window.innerHeight) t = window.innerHeight - th - 4;
  _tip.style.left = Math.max(4, l) + 'px';
  _tip.style.top  = Math.max(4, t) + 'px';
}}

svgEl.addEventListener('mousemove', function(e) {{
  let el = e.target;
  while (el && el !== svgEl) {{
    if (el.dataset && el.dataset.tipLabel) {{
      _tipHd.textContent = el.dataset.tipLabel;
      _tipBd.textContent = el.dataset.tipBody || '';
      _tip.style.display = 'block';
      _posTip(e);
      return;
    }}
    el = el.parentElement;
  }}
  _tip.style.display = 'none';
}});

svgEl.addEventListener('mouseleave', () => {{ _tip.style.display = 'none'; }});
</script>
</body>
</html>"""


# ---------------------------------------------------------------------------
# Data extraction helpers
# ---------------------------------------------------------------------------

def _extract(view: KGView) -> tuple[list[dict], dict[str, list[dict]]]:
    """Return (llm_calls sorted by start_ts, tool_calls keyed by associated LLM call_id).

    Uses :class:`~mas.lab.plots.kg_adapter.KGView` for normalized field access.
    ToolCalls have ``parent_call_id`` pointing to AgentCalls (not LLMCalls);
    each top-level ToolCall is associated with the most recent LLM call from
    the **same agent** whose ``start_ts`` is ≤ the tool call's ``start_ts``.
    """
    llm_calls: list[dict] = view.query("LLMCall")  # already sorted by start_ts

    # Build per-agent sorted list of (start_ts, call_id) for binary search
    llm_times_by_agent: dict[str, list[tuple[float, str]]] = {}
    for c in llm_calls:
        agent = c["agent_id"]
        llm_times_by_agent.setdefault(agent, []).append((c["start_ts"], c["call_id"]))
    # Lists already in order (records sorted by start_ts), but sort to be safe
    for lst in llm_times_by_agent.values():
        lst.sort()

    tool_by_llm: dict[str, list[dict]] = {}
    for n in view.query("ToolCall"):
        # Only top-level tool calls: parent is an AgentCall, not a ToolCall
        parent = view.get(n["parent_call_id"])
        if parent and parent["call_type"] == "ToolCall":
            continue  # skip nested / chained tool calls

        agent = n["agent_id"]
        t_tool = n["start_ts"]
        times = llm_times_by_agent.get(agent, [])
        if not times:
            continue

        # Find the most recent LLM call with start_ts <= t_tool
        idx = bisect.bisect_right(times, (t_tool, "\uffff")) - 1
        if idx >= 0:
            tool_by_llm.setdefault(times[idx][1], []).append(n)

    return llm_calls, tool_by_llm


def _find_root_agent_id(view: KGView) -> str | None:
    """Return the agent_id of the root AgentCall (the one with no parent_call_id)."""
    for ac in view.query("AgentCall", parent_call_id=None):
        return ac["agent_id"]
    return None


def _assign_iterations(
    llm_calls: list[dict],
    root_agent_id: str | None,
) -> list[int]:
    """Assign an iteration index to each LLM call.

    Each LLM call made by the root agent starts a new iteration.
    All other LLM calls inherit the iteration of the most recent root LLM call
    that began at or before their own ``startTime``.

    For SRE triage (root = sre, 8 sre calls):
    - Iter 0: sre#1 + telemetry#1-4
    - Iter 1: sre#2 + backend#1-4
    - Iter 2: sre#3 + db#1-2
    - etc.
    """
    if not root_agent_id or not llm_calls:
        return [0] * len(llm_calls)

    root_start_times: list[float] = sorted(
        c["start_ts"]
        for c in llm_calls
        if c["agent_id"] == root_agent_id
    )
    if not root_start_times:
        return [0] * len(llm_calls)

    result: list[int] = []
    for c in llm_calls:
        idx = bisect.bisect_right(root_start_times, c["start_ts"]) - 1
        result.append(max(0, idx))
    return result


# ---------------------------------------------------------------------------
# SVG geometry helpers
# ---------------------------------------------------------------------------

def _lane_y(agent_idx_map: dict[str, int], agent_id: str) -> float:
    return _MARGIN_TOP + (agent_idx_map.get(agent_id, 0) + 0.5) * _LANE_STEP


def _slot_cx(slot_index: int) -> float:
    return _MARGIN_LEFT + (slot_index + 0.5) * _SLOT_W


def _box_left(slot_index: int) -> float:
    return _slot_cx(slot_index) - _BOX_W / 2


def _box_right(slot_index: int) -> float:
    return _slot_cx(slot_index) + _BOX_W / 2


def _box_top(agent_idx_map: dict[str, int], agent_id: str) -> float:
    return _lane_y(agent_idx_map, agent_id) - _BOX_H / 2


def _fmt_time_s(t: float) -> str:
    """Format elapsed seconds as a compact human-readable string."""
    if t < 60:
        return f"{t:.0f}s"
    m = int(t // 60)
    s = int(t % 60)
    return f"{m}m{s:02d}s" if s else f"{m}m"


def _nice_time_interval(span: float, max_ticks: int = 10) -> float:
    """Return a human-readable tick interval for a time span (seconds)."""
    candidates = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600]
    raw = span / max(max_ticks, 1)
    for c in candidates:
        if c >= raw:
            return c
    return candidates[-1]


# ---------------------------------------------------------------------------
# Main render function
# ---------------------------------------------------------------------------

def plot_message_graph(
    kg: dict,
    title: str = "Message Graph",
    fmt: str = "svg",
    theme: str = "auto",
    hover: bool = True,
    time_axis: bool = True,
    respect_timing: bool = True,
) -> str:
    """Render a message-flow diagram and return SVG or HTML string.

    Args:
        kg:              Knowledge-graph dict.
        title:           Diagram title.
        fmt:             ``"svg"`` (default) or ``"html"``.
        theme:           ``"auto"`` (default), ``"light"``, or ``"dark"``.
        hover:           When ``True`` (default) attach tooltip data to boxes
                         and tool squares, and include the floating tooltip
                         panel in HTML output.
        time_axis:       When ``True`` (default) draw a horizontal time axis
                         below the diagram lanes showing elapsed seconds.
        respect_timing:  When ``True`` (default) set box widths and x-positions
                         proportional to actual LLM call durations.  Falls back
                         to equal-slot layout when timing data is unavailable.
    """
    standalone = (fmt != "html")  # True → pure SVG file; False → embedded in HTML
    view = KGView.from_kg(kg)
    llm_calls, tool_by_llm = _extract(view)

    if not llm_calls:
        return (
            '<svg viewBox="0 0 320 60" xmlns="http://www.w3.org/2000/svg">'
            '<text x="160" y="35" text-anchor="middle" font-family="sans-serif"'
            ' font-size="13" fill="#666">No LLM calls found in this run.</text>'
            "</svg>"
        )

    root_agent_id = _find_root_agent_id(view)
    iterations = _assign_iterations(llm_calls, root_agent_id)

    # Build ordered agent list (first appearance order)
    agent_order: list[str] = []
    seen_agents: set[str] = set()
    for c in llm_calls:
        aid = c["agent_id"] or "?"
        if aid not in seen_agents:
            seen_agents.add(aid)
            agent_order.append(aid)

    agent_idx_map: dict[str, int] = {a: i for i, a in enumerate(agent_order)}
    n_lanes = len(agent_order)
    n_calls = len(llm_calls)

    # ── Per-call geometry ──────────────────────────────────────────────────
    # respect_timing=True : box x and width are proportional to actual duration.
    # Fallback to equal-width slots when timing data is absent.
    _use_timing = (
        respect_timing
        and all(c.get("start_ts") is not None for c in llm_calls)
    )
    if _use_timing:
        t_min_ts = min(c["start_ts"] for c in llm_calls)
        t_max_ts = max((c.get("end_ts") or c["start_ts"]) for c in llm_calls)
        t_span   = max(t_max_ts - t_min_ts, 0.5)
        # px/s: target ~30 px per average call slot, 4 px/s min, 80 px/s max
        _pps = min(max(max(n_calls * 30, 600) / t_span, 4.0), 80.0)
        call_bx: list[float] = []
        call_bw: list[float] = []
        for c in llm_calls:
            bx  = _MARGIN_LEFT + (c["start_ts"] - t_min_ts) * _pps
            dur = max((c.get("end_ts") or c["start_ts"]) - c["start_ts"], 0.0)
            bw  = max(_BOX_W_MIN, dur * _pps)
            call_bx.append(bx)
            call_bw.append(bw)
        call_cx: list[float] = [call_bx[i] + call_bw[i] / 2 for i in range(n_calls)]
        call_rx: list[float] = [call_bx[i] + call_bw[i]     for i in range(n_calls)]
        canvas_w = int(max(call_rx)) + _MARGIN_RIGHT + 4
    else:
        t_min_ts = 0.0
        t_span   = 1.0
        _pps     = 1.0
        call_bx  = [_box_left(i)  for i in range(n_calls)]
        call_bw  = [float(_BOX_W) for _ in range(n_calls)]
        call_cx  = [_slot_cx(i)   for i in range(n_calls)]
        call_rx  = [_box_right(i) for i in range(n_calls)]
        canvas_w = _MARGIN_LEFT + n_calls * _SLOT_W + _MARGIN_RIGHT

    _axis_extra = _TIME_AXIS_H if time_axis else 0
    canvas_h  = _MARGIN_TOP + n_lanes * _LANE_STEP + _MARGIN_BOTTOM + _axis_extra + _LEGEND_H
    diagram_h = canvas_h - _LEGEND_H  # boundary between diagram and legend area

    parts: list[str] = []

    # ── background rect (picks up --mg-bg via CSS) ──────────────────────────
    parts.append('<rect class="mg-bg" width="100%" height="100%"/>')

    # ── defs (arrow marker) ────────────────────────────────────────────────
    parts.append(
        '<defs>'
        '<marker id="mg-arrow" viewBox="0 -5 10 10" refX="10" refY="0"'
        ' markerUnits="userSpaceOnUse" markerWidth="6" markerHeight="6"'
        ' orient="auto">'
        '<path class="mg-arrow-path" d="M0,-5 L10,0 L0,5 Z"/>'
        '</marker>'
        '</defs>'
    )

    # ── iteration bands ────────────────────────────────────────────────────
    iter_groups: dict[int, list[int]] = {}
    for slot_i, it in enumerate(iterations):
        iter_groups.setdefault(it, []).append(slot_i)

    band_y = _MARGIN_TOP
    band_h = n_lanes * _LANE_STEP
    band_parts: list[str] = []
    for it in sorted(iter_groups):
        indices = iter_groups[it]
        x_min = min(call_bx[s] for s in indices)
        x_max = max(call_rx[s] for s in indices)
        w = x_max - x_min
        alt_cls = " iteration-band--alt" if it % 2 == 1 else ""
        band_parts.append(
            f'<rect class="iteration-band{alt_cls}"'
            f' x="{x_min:.2f}" y="{band_y}" width="{w:.2f}" height="{band_h}"/>'
        )
        lx = (x_min + x_max) / 2
        band_parts.append(
            f'<text class="iteration-label" x="{lx:.2f}" y="{_MARGIN_TOP - 6}">'
            f'Iter {it}</text>'
        )
    parts.append('<g class="band-layer">' + "".join(band_parts) + "</g>")

    # ── lane lines and labels ──────────────────────────────────────────────
    line_x1 = _MARGIN_LEFT - 10
    line_x2 = float(canvas_w - _MARGIN_RIGHT)
    lane_parts: list[str] = []
    for agent in agent_order:
        y = _lane_y(agent_idx_map, agent)
        label = _html.escape(agent)
        lane_parts.append(
            f'<line class="lane-line"'
            f' x1="{line_x1}" y1="{y}" x2="{line_x2:.1f}" y2="{y}"/>'
        )
        lane_parts.append(
            f'<text class="lane-label" x="{_MARGIN_LEFT - 14}" y="{y}">'
            f'{label}</text>'
        )
    parts.append('<g class="lane-layer">' + "".join(lane_parts) + "</g>")

    # ── chronological flow edges ───────────────────────────────────────────
    edge_parts: list[str] = []

    for i in range(n_calls - 1):
        c_i = llm_calls[i]
        c_j = llm_calls[i + 1]

        aid_i = c_i["agent_id"] or ""
        aid_j = c_j["agent_id"] or ""

        cy_i = _lane_y(agent_idx_map, aid_i)
        cy_j = _lane_y(agent_idx_map, aid_j)

        right_i = call_rx[i]
        left_j  = call_bx[i + 1]
        cx_j    = call_cx[i + 1]
        top_j   = cy_j - _BOX_H / 2

        if cy_i == cy_j:
            # Same lane — simple horizontal segment (no arrowhead)
            edge_parts.append(
                f'<path class="graph-edge"'
                f' d="M {right_i:.3f} {cy_i} L {left_j:.3f} {cy_i}"/>'
            )

        elif cy_j > cy_i:
            # Going DOWN (target lane lower on screen, y increases)
            # Step 1: horizontal from right_i to cx_j on source lane
            edge_parts.append(
                f'<path class="graph-edge"'
                f' d="M {right_i:.3f} {cy_i} L {cx_j:.3f} {cy_i}"/>'
            )
            # Step 2: vertical drop with arrowhead — stops at top of target box
            edge_parts.append(
                f'<path class="graph-edge" marker-end="url(#mg-arrow)"'
                f' d="M {cx_j:.3f} {cy_i} L {cx_j:.3f} {top_j - 1:.3f}"/>'
            )

        else:
            # Going UP (target lane higher on screen, y decreases)
            # Step 1: 2 px jog right, then vertical up with arrowhead to target lane
            bend_x = right_i + 2.0
            edge_parts.append(
                f'<path class="graph-edge" marker-end="url(#mg-arrow)"'
                f' d="M {right_i:.3f} {cy_i}'
                f' L {bend_x:.3f} {cy_i}'
                f' L {bend_x:.3f} {cy_j:.3f}"/>'
            )
            # Step 2: horizontal entry from bend_x to left edge of target box
            edge_parts.append(
                f'<path class="graph-edge"'
                f' d="M {bend_x:.3f} {cy_j} L {left_j:.3f} {cy_j}"/>'
            )

    parts.append('<g class="edge-layer">' + "".join(edge_parts) + "</g>")

    # ── tool-call squares ──────────────────────────────────────────────────
    tool_parts: list[str] = []
    for i, c in enumerate(llm_calls):
        cid = c["call_id"]
        tools = tool_by_llm.get(cid, [])
        if not tools:
            continue

        n_tools = len(tools)
        cx = call_cx[i]
        cy = _lane_y(agent_idx_map, c["agent_id"] or "")
        tick_y1 = cy + _BOX_H / 2
        tick_y2 = tick_y1 + _TOOL_TICK_H

        tool_parts.append(
            f'<line class="tool-tick"'
            f' x1="{cx:.3f}" y1="{tick_y1}" x2="{cx:.3f}" y2="{tick_y2}"/>'
        )

        total_w = n_tools * _TOOL_SIZE + (n_tools - 1) * _TOOL_GAP
        start_x = cx - total_w / 2
        for j, t in enumerate(tools):
            tx = start_x + j * (_TOOL_SIZE + _TOOL_GAP)
            _tname = t.get("tool_name") or t.get("label") or f"tool-{j + 1}"
            _tdur  = _dur_str(t["start_ts"], t.get("end_ts"))
            _tbody = (
                f"Agent: {t.get('agent_id', '')}\n"
                f"Duration: {_tdur}\n"
                f"\nInput:\n{_preview(t.get('input'), 220)}\n"
                f"\nOutput:\n{_preview(t.get('output'), 220)}"
            )
            _ta    = _tip_attrs(_tname, _tbody) if hover else ""
            _ttitle = (
                f'<title>{_html.escape(_tname)} \u00b7 {_tdur}</title>'
                if standalone and hover else ''
            )
            tool_parts.append(
                f'<g{_ta}>{_ttitle}'
                f'<rect class="tool-square"'
                f' x="{tx:.3f}" y="{tick_y2}"'
                f' width="{_TOOL_SIZE}" height="{_TOOL_SIZE}"/>'
                f'</g>'
            )

    parts.append('<g class="tool-layer">' + "".join(tool_parts) + "</g>")

    # ── LLM-call boxes (turn nodes) ────────────────────────────────────────
    node_parts: list[str] = []
    for i, c in enumerate(llm_calls):
        aid = c["agent_id"] or ""
        a_idx = agent_idx_map.get(aid, 0)
        color = _agent_color(a_idx)

        bx = call_bx[i]
        bw = call_bw[i]
        cy = _lane_y(agent_idx_map, aid)
        by = cy - _BOX_H / 2
        cx = call_cx[i]
        label = str(i + 1)

        _dur    = _dur_str(c["start_ts"], c.get("end_ts"))
        _model  = c.get("model") or "\u2014"
        _tlabel = f"{aid} \u2014 Turn {i + 1}"
        _tbody  = (
            f"Model:    {_model}\n"
            f"Duration: {_dur}\n"
            f"Call:     {(c.get('call_id') or '')[:36]}\n"
            f"\nInput:\n{_preview(c.get('input'), 350)}\n"
            f"\nOutput:\n{_preview(c.get('output'), 350)}"
        )
        _ta     = _tip_attrs(_tlabel, _tbody) if hover else ""
        _ttitle = (
            f'<title>{_html.escape(_tlabel)} \u00b7 {_dur}</title>'
            if standalone and hover else ''
        )
        node_parts.append(
            f'<g class="turn-node"{_ta}'
            f' data-agent="{_html.escape(aid)}" data-color="{color}">'
            f'{_ttitle}'
            f'<rect class="turn-rect"'
            f' x="{bx:.3f}" y="{by:.3f}"'
            f' width="{bw:.2f}" height="{_BOX_H}"'
            f' rx="3" fill="{color}"/>'
            f'<text class="turn-label" x="{cx:.3f}" y="{cy + 0.5:.3f}">{label}</text>'
            f'</g>'
        )
    parts.append('<g class="node-layer">' + "".join(node_parts) + "</g>")

    # ── time axis ──────────────────────────────────────────────────────────
    if time_axis:
        # Axis baseline: sits _TIME_AXIS_H/2 below the last lane bottom (tool area)
        axis_y = _MARGIN_TOP + n_lanes * _LANE_STEP + _MARGIN_BOTTOM + _axis_extra // 2
        ax_x1  = float(_MARGIN_LEFT)
        ax_x2  = float(canvas_w - _MARGIN_RIGHT)

        axis_parts: list[str] = []
        axis_parts.append(
            f'<line class="time-axis-line"'
            f' x1="{ax_x1:.1f}" y1="{axis_y}" x2="{ax_x2:.1f}" y2="{axis_y}"/>'
        )

        if _use_timing:
            tick_interval = _nice_time_interval(t_span)
            tick_t = 0.0
            while tick_t <= t_span + tick_interval * 0.01:
                tx = _MARGIN_LEFT + tick_t * _pps
                if tx > ax_x2 + 1:
                    break
                lbl = _fmt_time_s(tick_t)
                axis_parts.append(
                    f'<line class="time-tick"'
                    f' x1="{tx:.2f}" y1="{axis_y}" x2="{tx:.2f}" y2="{axis_y + 5}"/>'
                )
                axis_parts.append(
                    f'<text class="time-label"'
                    f' x="{tx:.2f}" y="{axis_y + 15}">{lbl}</text>'
                )
                tick_t += tick_interval
        else:
            # Equal-slot mode: one small tick per call centre showing start time
            t_run_min = min(c["start_ts"] for c in llm_calls) if llm_calls else 0.0
            for i, c in enumerate(llm_calls):
                tx  = call_cx[i]
                lbl = _fmt_time_s(c["start_ts"] - t_run_min)
                axis_parts.append(
                    f'<line class="time-tick"'
                    f' x1="{tx:.2f}" y1="{axis_y}" x2="{tx:.2f}" y2="{axis_y + 4}"/>'
                )
                axis_parts.append(
                    f'<text class="time-label"'
                    f' x="{tx:.2f}" y="{axis_y + 14}">{lbl}</text>'
                )
        parts.append('<g class="time-axis-layer">' + "".join(axis_parts) + "</g>")

    # ── title ──────────────────────────────────────────────────────────────
    title_esc = _html.escape(title)
    parts.append(
        f'<text class="graph-title" x="{canvas_w / 2:.0f}" y="14">'
        f'{title_esc}</text>'
    )

    # ── inline legend ──────────────────────────────────────────────────────
    legend_parts: list[str] = []
    legend_parts.append(
        f'<line class="legend-sep"'
        f' x1="0" y1="{diagram_h}" x2="{canvas_w}" y2="{diagram_h}"/>'
    )
    swatch_y = diagram_h + (_LEGEND_H - _LEGEND_SWATCH) // 2
    lx = float(_MARGIN_LEFT)
    for agent in agent_order:
        a_idx = agent_idx_map[agent]
        color = _agent_color(a_idx)
        label_text = _html.escape(agent)
        legend_parts.append(
            f'<rect class="legend-swatch"'
            f' x="{lx:.1f}" y="{swatch_y}"'
            f' width="{_LEGEND_SWATCH}" height="{_LEGEND_SWATCH}" rx="2"'
            f' fill="{color}"/>'
            f'<text class="legend-label"'
            f' x="{lx + _LEGEND_SWATCH + 4:.1f}" y="{swatch_y + _LEGEND_SWATCH / 2:.1f}">'
            f'{label_text}</text>'
        )
        lx += _LEGEND_STEP
    parts.append('<g class="legend-layer">' + "".join(legend_parts) + "</g>")

    # ── assemble SVG ───────────────────────────────────────────────────────
    svg_css = _build_svg_css(theme, standalone=standalone)
    inner = "".join(parts)
    svg = (
        f'<svg viewBox="0 0 {canvas_w} {canvas_h}"'
        f' preserveAspectRatio="xMidYMid meet"'
        f' role="img" aria-label="{title_esc}"'
        f' xmlns="http://www.w3.org/2000/svg">'
        f'<style>{svg_css}</style>'
        f'{inner}'
        f'</svg>'
    )

    if fmt == "html":
        return _HTML_WRAPPER.format(title=title_esc, svg=svg, initial_theme=theme)
    return svg


# ---------------------------------------------------------------------------
# Processor integration
# ---------------------------------------------------------------------------


@register
class MessageGraphPlotter(Processor):
    """Render a whole-run agent message-flow diagram (SVG or HTML).

    Accepts a :class:`~mas.lab.artifacts.Trajectory` and returns a
    :class:`~mas.lab.artifacts.PlotFile`.

    KWarg options
    -------------
    fmt : str
        ``"svg"`` (default) or ``"html"``.
    title : str
        Diagram title.  Default: run_id extracted from kg metadata.
    output : str | Path, optional
        Write output to this path.  When absent, content is returned in-memory.
    """

    name        = "message-graph-plotter"
    input_kind  = "trajectory"
    output_kind = "plot_file"
    description = "Renders a whole-run agent message-flow swimlane diagram (SVG/HTML)"
    priority    = 1

    def process(self, artifact: Any, **kwargs: Any) -> PlotFile:  # type: ignore[override]
        from mas.lab.plots.kg_adapter import load_kg

        fmt: str   = kwargs.get("fmt", "svg").lower()
        title: str = kwargs.get("title", "")
        output: Path | None = Path(kwargs["output"]) if kwargs.get("output") else None

        # ── resolve input path ────────────────────────────────────────────
        if isinstance(artifact, Trajectory):
            kg_path = artifact.path
            if kg_path is None or not Path(kg_path).exists():
                from mas.lab import paths as _paths
                kg_path = _paths.resolve_run_artifact(
                    str(artifact.run_id), artifact="kg.json"
                )
        else:
            kg_path = Path(str(artifact))

        kg = load_kg(kg_path)
        if not title:
            title = kg.get("run_id") or kg.get("meta", {}).get("run_id") or ""

        content = plot_message_graph(kg, title=title, fmt=fmt)

        if output:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(content, encoding="utf-8")

        return PlotFile(data=content, path=output, format=fmt)
