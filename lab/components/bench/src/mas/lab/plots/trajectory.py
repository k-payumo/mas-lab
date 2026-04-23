"""Trajectory visualisation from MAS event traces.

Functions
---------
load_trace(source)
    Load events from a ``.jsonl`` file path **or** a run_id
    (auto-resolves via ``MAS_RUNS_ROOT`` / ``MAS_DATA_ROOT`` / ``~/.mas-lab/runs``).

plot_trajectory(trace, fmt, include_prompts)
    Generate a trajectory diagram.  ``fmt`` is one of:

    * ``"mermaid"``  — sequence diagram (default)
    * ``"table"``    — plain-text ASCII table
    * ``"html"``     — self-contained HTML page with embedded Mermaid diagram

Usage::

    from mas.lab.plots.trajectory import load_trace, plot_trajectory

    events = load_trace("cognitive-mas/examples/sre-triage/logs/incident_baseline_events.jsonl")
    print(plot_trajectory(events, fmt="mermaid"))

    # Or by run_id
    events = load_trace("20260224-062142-baseline-673d6359")
    print(plot_trajectory(events, fmt="table", include_prompts=True))
"""
from __future__ import annotations

import json
import os
import textwrap
from pathlib import Path
from typing import Union


# ---------------------------------------------------------------------------
# Loading helpers
# ---------------------------------------------------------------------------

def _find_trace_by_run_id(run_id: str) -> Path:
    """Search the runs root for a run directory whose name contains *run_id*.

    The runs root is resolved via :func:`mas.lab.paths.runs_root`:
    ``MAS_RUNS_ROOT`` > ``MAS_DATA_ROOT/runs`` > ``~/.mas-lab/runs``.
    """
    from mas.lab import paths as _paths
    runs_root = _paths.runs_root()
    if not runs_root.exists():
        raise FileNotFoundError(f"{runs_root} not found; cannot resolve run_id '{run_id}'")
    # walk one level deep: {runs_root}/<mas_name>/<run_dir>/traces/events.jsonl
    for mas_dir in runs_root.iterdir():
        if not mas_dir.is_dir():
            continue
        for run_dir in mas_dir.iterdir():
            if run_id in run_dir.name:
                candidate = run_dir / "traces" / "events.jsonl"
                if candidate.exists():
                    return candidate
    raise FileNotFoundError(f"No trace found for run_id '{run_id}' under {runs_root}")


def load_trace(source: Union[str, Path]) -> list[dict]:
    """Load events from a ``.jsonl`` trace file, a ``kg.json`` file, or a run_id.

    Parameters
    ----------
    source:
        * Absolute or relative path to a ``.jsonl`` file, **or**
        * Absolute or relative path to a ``kg.json`` file (auto-detected by
          extension; converted to synthetic events via :func:`kg_to_events`), **or**
        * A run_id string (e.g. ``"20260224-062142-baseline-673d6359"``); the
          function will search the runs root (``MAS_RUNS_ROOT`` /
          ``MAS_DATA_ROOT/runs`` / ``~/.mas-lab/runs``) for matching directories.

    Returns
    -------
    list[dict]
        Parsed event dicts, with invalid/blank lines silently skipped.
    """
    path = Path(source).expanduser()
    if not path.exists():
        # Try run_id resolution
        path = _find_trace_by_run_id(str(source))

    # Auto-detect kg.json and convert to events
    if path.suffix == ".json":
        from mas.lab.plots.kg_adapter import load_kg, kg_to_events
        kg = load_kg(path)
        return kg_to_events(kg)

    events: list[dict] = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return events


# ---------------------------------------------------------------------------
# Internal analysis
# ---------------------------------------------------------------------------

def _parse_llm_content(raw: str) -> str | None:
    """Extract human-readable content from an LLM response string.

    Handles three cases:
    * Plain prose text → returned as-is.
    * JSON block (``{"type": "tool", ...}``) → skipped (tool call frame).
    * JSON block (``{"type": "next_step"|"final"|"answer", "content": "..."}``
      or similar) → inner ``content`` field extracted.
    """
    raw = raw.strip()
    if not raw:
        return None

    # Try to unwrap ```json ... ``` fence
    body = raw
    if raw.startswith("```json"):
        body = raw[7:].strip()
        if body.endswith("```"):
            body = body[:-3].strip()

    if body.startswith("{") or body.startswith("["):
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            # Python repr format (single quotes) — check for known skip patterns
            if any(f"'type': '{t}'" in body for t in ("tool", "plan")):
                return None
            # Check standard JSON format strings too
            if any(f'"type": "{t}"' in body for t in ("tool", "plan")):
                return None
        else:
            t = parsed.get("type", "")
            if t in ("tool", "plan"):
                return None  # pure tool call / planning frame — skip
            # next_step / final / answer / reasoning / etc. — extract content
            content = parsed.get("content") or parsed.get("answer") or parsed.get("reasoning", "")
            return str(content).strip() if content else None
        # Could not parse or identify — fall through to treat as prose

    # Plain prose — return if it looks like a real output (not planning noise)
    _SKIP_PREFIXES = ("Internal Step", "Step ", "Plan generated", "Proceeding to step")
    if any(raw.startswith(p) for p in _SKIP_PREFIXES):
        return None
    return raw if len(raw.split()) > 3 else None


def _extract_agent_output(events: list[dict], agent_id: str,
                          ts_start: float, ts_end: float) -> str:
    """Return the last LLM response content from *agent_id* in the delegation window."""
    best = ""
    best_ts = 0.0
    for e in events:
        if e.get("agent_id") != agent_id:
            continue
        if e.get("kind") != "llm_call_end":
            continue
        ts = e.get("timestamp", 0.0)
        if ts <= ts_start or (ts_end > 0 and ts > ts_end):
            continue
        if ts >= best_ts:
            resp = e.get("response", {})
            raw = resp.get("content", "") if isinstance(resp, dict) else str(resp)
            content = _parse_llm_content(raw)
            if content:
                best = content
                best_ts = ts
    return best


def _extract_delegations(events: list[dict]) -> list[dict]:
    """Extract ordered delegation pairs (routing + routing_result) from events,
    enriched with the target agent's output text."""
    routing_by_cid: dict[str, dict] = {}
    result_by_cid: dict[str, dict] = {}

    for e in events:
        kind = e.get("kind", "")
        cid = e.get("correlation_id") or e.get("request_id") or ""
        if kind == "routing":
            routing_by_cid[cid] = e
        elif kind == "routing_result":
            result_by_cid[cid] = e

    # Merge pairs ordered by the routing timestamp
    pairs: list[dict] = []
    for cid, route_evt in routing_by_cid.items():
        result_evt = result_by_cid.get(cid, {})
        ts_start = route_evt.get("timestamp", 0)
        ts_end = result_evt.get("timestamp", 0)
        target = route_evt.get("target_agent_id", "?")
        output = _extract_agent_output(events, target, ts_start, ts_end)
        pairs.append({
            "source": route_evt.get("source_agent_id", "?"),
            "target": target,
            "task": route_evt.get("task", ""),
            "output": output,
            "status": result_evt.get("status", "unknown"),
            "correlation_id": cid,
            "ts_start": ts_start,
            "ts_end": ts_end,
        })

    pairs.sort(key=lambda p: p["ts_start"])
    return pairs


def _extract_user_frame(events: list[dict]) -> dict | None:
    """Return a synthetic User→entry-agent delegation from execution_start/end.

    Looks for the *first* ``execution_start`` event that carries an ``input``
    field (the user prompt) and the matching ``execution_end`` whose context
    marks ``is_entry_agent: True``.  Returns ``None`` when neither is present.
    """
    # --- find entry-agent execution_start (first one with an input field) ---
    entry_start: dict | None = None
    for e in events:
        if e.get("kind") == "execution_start" and e.get("input"):
            ctx = e.get("context", {})
            if isinstance(ctx, str):
                try:
                    import ast
                    ctx = ast.literal_eval(ctx)
                except Exception:
                    ctx = {}
            # Prefer an explicit is_entry_agent flag, but fall back to the
            # very first execution_start with input as a sensible default.
            if ctx.get("is_entry_agent", False) or entry_start is None:
                entry_start = e
            if ctx.get("is_entry_agent", False):
                break  # definitive match found

    if entry_start is None:
        return None

    entry_agent = entry_start.get("agent_id", "?")
    prompt = entry_start.get("input", "")
    ts_start = float(entry_start.get("timestamp", 0))

    # --- find matching execution_end for the entry agent ---
    final_output = ""
    ts_end = 0.0
    for e in reversed(events):
        if e.get("kind") != "execution_end":
            continue
        if e.get("agent_id") != entry_agent:
            continue
        ctx = e.get("context", {})
        if isinstance(ctx, str):
            try:
                import ast
                ctx = ast.literal_eval(ctx)
            except Exception:
                ctx = {}
        if ctx.get("is_entry_agent", False) or True:  # take any end for this agent
            final_output = e.get("output", "")
            ts_end = float(e.get("timestamp", 0))
            break

    return {
        "source": "User",
        "target": entry_agent,
        "task": prompt,
        "output": final_output,
        "status": "success",
        "correlation_id": "user",
        "ts_start": ts_start,
        "ts_end": ts_end,
    }


def _extract_agent_order(events: list[dict]) -> list[str]:
    """Return agents in first-appearance order (for Mermaid participant list)."""
    seen: list[str] = []
    for e in events:
        for key in ("source_agent_id", "target_agent_id", "agent_id"):
            aid = e.get(key)
            if aid and aid not in seen:
                seen.append(aid)
    return seen


def _short_task(task: str, max_chars: int = 80) -> str:
    """Truncate and sanitise a task string for inline diagram labels."""
    import re
    if not task:
        return ""
    # Collapse whitespace / strip Markdown headers and bold/italic markers
    text = task.strip()
    text = re.sub(r"^#+\s*", "", text, flags=re.MULTILINE)   # ## headers
    text = re.sub(r"\*{1,3}([^*]+)\*{1,3}", r"\1", text)     # **bold** / *italic*
    text = re.sub(r"_{1,3}([^_]+)_{1,3}", r"\1", text)       # __bold__
    text = re.sub(r"\s+", " ", text).strip()
    # keep first sentence or first N chars
    first_sentence = text.split(".")[0].strip()
    label = first_sentence[:max_chars]
    if len(first_sentence) > max_chars:
        label += "…"
    # escape Mermaid special chars
    label = label.replace('"', "'").replace(":", " -").replace("\n", " ").replace("#", "")
    return label


# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Highlight helpers
# ---------------------------------------------------------------------------

def _resolve_highlights(
    delegations: list[dict],
    highlights: list[str] | None,
) -> set[int]:
    """Return 0-based indices into *delegations* that match *highlights*.

    Each entry in *highlights* is either:
    - A numeric string ("1", "3") → 1-based index into the list.
    - A non-numeric string          → prefix-match against correlation_id.
    """
    if not highlights:
        return set()
    result: set[int] = set()
    for h in highlights:
        h = str(h).strip()
        if h.isdigit():
            idx = int(h) - 1
            if 0 <= idx < len(delegations):
                result.add(idx)
        else:
            for i, d in enumerate(delegations):
                cid = d.get("correlation_id") or ""
                if cid.startswith(h):
                    result.add(i)
    return result


def _resolve_keyword_highlights(
    delegations: list[dict],
    keywords: list[str] | None,
) -> set[int]:
    """Return 0-based indices into *delegations* whose task or output contains
    any of *keywords* (case-insensitive)."""
    if not keywords:
        return set()
    kws = [k.lower() for k in keywords]
    result: set[int] = set()
    for i, d in enumerate(delegations):
        text = (d.get("task", "") + " " + d.get("output", "")).lower()
        if any(kw in text for kw in kws):
            result.add(i)
    return result


# Formatters
# ---------------------------------------------------------------------------

def _fmt_mermaid(delegations: list[dict], agents: list[str], include_prompts: bool) -> str:
    """Render a Mermaid sequenceDiagram."""
    lines = ["sequenceDiagram"]
    for agent in agents:
        if agent == "User":
            lines.append(f"    actor {agent}")
        else:
            lines.append(f"    participant {agent}")
    lines.append("")

    for i, d in enumerate(delegations, 1):
        src = d["source"]
        tgt = d["target"]
        status = d["status"]
        cid_short = d["correlation_id"][:8] if d["correlation_id"] else f"#{i}"

        if d.get("fwd_only"):
            # User → entry-agent: only the forward request arrow
            label = _short_task(d["task"]) if include_prompts and d["task"] else f"[{cid_short}]"
            lines.append(f"    {src}->>{tgt}: {label}")
            continue

        if d.get("ret_only"):
            # entry-agent → User: only the return answer arrow, placed last
            label = (_short_task(d["output"], max_chars=80)
                     if include_prompts and d.get("output") else "response")
            lines.append(f"    {src}-->>{tgt}: {label}")
            continue

        hl = d.get("highlighted", False)

        if include_prompts and d["task"]:
            label = _short_task(d["task"])
            lines.append(f"    {src}->>+{tgt}: [{cid_short}] {label}")
        else:
            lines.append(f"    {src}->>+{tgt}: delegate [{cid_short}]")

        if hl:
            lines.append(f"    Note over {src},{tgt}: ⚠️ highlighted")

        result_arrow = "-->>" if status == "success" else "--x"
        if include_prompts and d.get("output"):
            out_label = _short_task(d["output"], max_chars=70)
            lines.append(f"    {tgt}{result_arrow}-{src}: {out_label}")
        else:
            lines.append(f"    {tgt}{result_arrow}-{src}: {status} [{cid_short}]")

    return "\n".join(lines)


def _fmt_table(delegations: list[dict], include_prompts: bool) -> str:
    """Render a plain-text table."""
    if not delegations:
        return "(no delegation events found)"

    col_w = {"#": 3, "from": 14, "to": 14, "status": 8, "dur_ms": 7, "corr": 10}
    if include_prompts:
        col_w["task"] = 50
        col_w["output"] = 55

    # header
    hdr_parts = {k: k.center(v) for k, v in col_w.items()}
    sep = "+" + "+".join("-" * (v + 2) for v in col_w.values()) + "+"
    hdr = "|" + "|".join(f" {v} " for v in hdr_parts.values()) + "|"

    rows = [sep, hdr, sep]
    for i, d in enumerate(delegations, 1):
        dur = int((d["ts_end"] - d["ts_start"]) * 1000) if d["ts_end"] else 0
        row: dict[str, str] = {
            "#": str(i).center(col_w["#"]),
            "from": d["source"].ljust(col_w["from"])[:col_w["from"]],
            "to": d["target"].ljust(col_w["to"])[:col_w["to"]],
            "status": d["status"].ljust(col_w["status"])[:col_w["status"]],
            "dur_ms": str(dur).rjust(col_w["dur_ms"]),
            "corr": d["correlation_id"][:col_w["corr"]].ljust(col_w["corr"]),
        }
        if include_prompts:
            task_short = (_short_task(d["task"], col_w["task"] - 2)
                          if d["task"] else "")
            row["task"] = task_short.ljust(col_w["task"])[:col_w["task"]]
            out_short = (_short_task(d.get("output", ""), col_w["output"] - 2)
                         if d.get("output") else "")
            row["output"] = out_short.ljust(col_w["output"])[:col_w["output"]]
        rows.append("|" + "|".join(f" {v} " for v in row.values()) + "|")

    rows.append(sep)
    return "\n".join(rows)


# ---------------------------------------------------------------------------
# SVG sequence diagram renderer
# ---------------------------------------------------------------------------

_SVG_COLORS = {
    "bg": "#f8fafc",
    "lifeline": "#94a3b8",
    "box_fill": "#1e40af",
    "box_stroke": "#1e3a8a",
    "box_text": "#ffffff",
    "arrow_fwd": "#0f172a",
    "arrow_ret": "#64748b",
    "label_bg": "#eff6ff",
    "label_stroke": "#bfdbfe",
    "label_text": "#1e293b",
    "success": "#16a34a",
    "failure": "#dc2626",
    "title": "#0f172a",
}


def _svg_escape(text: str) -> str:
    return (text.replace("&", "&amp;")
               .replace("<", "&lt;")
               .replace(">", "&gt;")
               .replace('"', "&quot;"))


def _wrap_label(text: str, max_chars: int = 38) -> list[str]:
    """Wrap text into lines of at most max_chars characters."""
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        if current and len(current) + 1 + len(word) > max_chars:
            lines.append(current)
            current = word
        else:
            current = (current + " " + word).lstrip()
    if current:
        lines.append(current)
    return lines or [""]


def _fmt_svg_mermaid(delegations: list[dict], agents: list[str], include_prompts: bool) -> str:
    """Render a Mermaid sequence diagram to SVG via headless Chromium (playwright).

    Falls back to :func:`_fmt_svg_native` on any failure.
    """
    import os, tempfile

    diagram = _fmt_mermaid(delegations, agents, include_prompts)
    html = (
        "<!DOCTYPE html><html><head>"
        '<script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>'
        "<style>body{margin:0;padding:16px;background:white;}"
        ".mermaid{display:inline-block;}</style></head><body>"
        f'<div class="mermaid">\n{diagram}\n</div>'
        "<script>mermaid.initialize({startOnLoad:true,theme:'default'});</script>"
        "</body></html>"
    )
    tmp = tempfile.NamedTemporaryFile(mode="w", suffix=".html", delete=False, encoding="utf-8")
    try:
        tmp.write(html)
        tmp.close()
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page()
            page.goto(f"file://{tmp.name}")
            page.wait_for_selector(".mermaid svg", timeout=15_000)
            svg_content: str = page.evaluate(
                "() => document.querySelector('.mermaid svg').outerHTML"
            )
            browser.close()
        return svg_content
    except Exception:
        return _fmt_svg_native(delegations, agents, include_prompts)
    finally:
        os.unlink(tmp.name)


def _fmt_svg_native(
    delegations: list[dict],
    agents: list[str],
    include_prompts: bool,
    highlight_agents: list[str] | None = None,
) -> str:
    """Render a standalone hand-drawn SVG sequence diagram (no external dependencies)."""
    # Layout constants
    PAD_LEFT = 60
    AGENT_W = 110
    AGENT_H = 32
    AGENT_GAP = 50          # gap between agent boxes (column spacing = AGENT_W + AGENT_GAP)
    COL_STEP = AGENT_W + AGENT_GAP
    ROW_START = 80          # y of first delegation row (below agent boxes)
    ROW_H = 95              # vertical space per arrow slot
    LABEL_H_LINE = 14       # height per label text line
    LABEL_PAD = 6
    LIFELINE_EXTRA = 40     # extra lifeline below last row

    n_agents = len(agents)
    agent_idx = {a: i for i, a in enumerate(agents)}

    total_width = PAD_LEFT * 2 + n_agents * COL_STEP - AGENT_GAP
    total_height = 600  # placeholder — patched after arrow layout

    parts: list[str] = []

    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'width="{total_width}" height="{total_height}" '
        f'viewBox="0 0 {total_width} {total_height}" '
        f'font-family="ui-monospace,SFMono-Regular,Consolas,monospace" '
        f'font-size="11">'
    )
    # background
    parts.append(
        f'<rect width="{total_width}" height="{total_height}" '
        f'fill="{_SVG_COLORS["bg"]}"/>'
    )
    # title
    parts.append(
        f'<text x="{total_width // 2}" y="20" text-anchor="middle" '
        f'font-size="13" font-weight="bold" fill="{_SVG_COLORS["title"]}">'
        f'MAS Agent Trajectory</text>'
    )

    # ── agent boxes ──
    box_y = 40
    center_x = [PAD_LEFT + i * COL_STEP + AGENT_W // 2 for i in range(n_agents)]

    _HL_BOX        = "#d97706"
    _HL_BOX_STROKE = "#b45309"
    for i, agent in enumerate(agents):
        cx = center_x[i]
        bx = cx - AGENT_W // 2
        hl_a = bool(highlight_agents and agent in highlight_agents)
        abox_fill   = _HL_BOX        if hl_a else _SVG_COLORS["box_fill"]
        abox_stroke = _HL_BOX_STROKE if hl_a else _SVG_COLORS["box_stroke"]
        parts.append(
            f'<rect x="{bx}" y="{box_y}" width="{AGENT_W}" height="{AGENT_H}" '
            f'rx="6" fill="{abox_fill}" stroke="{abox_stroke}" stroke-width="1.5"/>'
        )
        a_label = ("⚠ " + agent) if hl_a else agent
        parts.append(
            f'<text x="{cx}" y="{box_y + AGENT_H // 2 + 5}" text-anchor="middle" '
            f'font-weight="bold" fill="{_SVG_COLORS["box_text"]}">{_svg_escape(a_label)}</text>'
        )

    # ── lifelines ──
    lifeline_top = box_y + AGENT_H
    lifeline_bot = total_height - LIFELINE_EXTRA + 10
    for i in range(n_agents):
        cx = center_x[i]
        parts.append(
            f'<line x1="{cx}" y1="{lifeline_top}" x2="{cx}" y2="{lifeline_bot}" '
            f'stroke="{_SVG_COLORS["lifeline"]}" stroke-width="1" stroke-dasharray="4,3"/>'
        )

    # ── defs: arrowheads ──
    parts.append(
        '<defs>'
        f'<marker id="arr-fwd" markerWidth="8" markerHeight="6" refX="8" refY="3" orient="auto">'
        f'<path d="M0,0 L8,3 L0,6 Z" fill="{_SVG_COLORS["arrow_fwd"]}"/></marker>'
        f'<marker id="arr-ret" markerWidth="8" markerHeight="6" refX="8" refY="3" orient="auto">'
        f'<path d="M0,0 L8,3 L0,6 Z" fill="{_SVG_COLORS["arrow_ret"]}"/></marker>'
        '</defs>'
    )

    # ── expand delegations into individual timestamped arrows, sort by ts ──
    arrows: list[dict] = []
    for idx, d in enumerate(delegations):
        arrows.append({**d, "_kind": "fwd", "_ts": d["ts_start"], "_orig_idx": idx})
        arrows.append({**d, "_kind": "ret", "_ts": d["ts_end"],   "_orig_idx": idx})
    arrows.sort(key=lambda a: (a["_ts"], 0 if a["_kind"] == "fwd" else 1))

    def _arrow_extra(a: dict) -> int:
        if a["_kind"] == "fwd":
            fwd_lines = len(_wrap_label(_short_task(a["task"]))) if (include_prompts and a["task"]) else 1
            return (fwd_lines - 1) * LABEL_H_LINE
        else:
            ret_lines = len(_wrap_label(a["output"][:160], max_chars=40)) if (include_prompts and a.get("output")) else 1
            return (ret_lines - 1) * LABEL_H_LINE

    _arrow_extras = [_arrow_extra(a) for a in arrows]
    total_height = (ROW_START + AGENT_H + box_y
                    + sum(ROW_H // 2 + e for e in _arrow_extras)
                    + LIFELINE_EXTRA + 20)
    parts[0] = (
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'width="{total_width}" height="{total_height}" '
        f'viewBox="0 0 {total_width} {total_height}" '
        f'font-family="ui-monospace,SFMono-Regular,Consolas,monospace" '
        f'font-size="11">'
    )
    parts[1] = (
        f'<rect width="{total_width}" height="{total_height}" '
        f'fill="{_SVG_COLORS["bg"]}"/>'
    )
    for i, p in enumerate(parts):
        if 'stroke-dasharray="4,3"' in p and 'line' in p:
            parts[i] = p.replace(f'y2="{lifeline_bot}"',
                                  f'y2="{total_height - LIFELINE_EXTRA + 10}"')

    _HL = {
        "arrow": "#d97706",
        "label_bg": "#fef3c7",
        "label_stroke": "#f59e0b",
        "label_text": "#92400e",
    }

    y_cursor = ROW_START + AGENT_H + box_y
    ARROW_H = ROW_H // 2

    for arrow in arrows:
        src_i = agent_idx.get(arrow["source"], 0)
        tgt_i = agent_idx.get(arrow["target"], 0)
        src_x = center_x[src_i]
        tgt_x = center_x[tgt_i]
        extra = _arrow_extra(arrow)
        slot_h = ARROW_H + extra
        arrow_y = y_cursor + slot_h // 2
        going_right = tgt_i >= src_i
        hl = arrow.get("highlighted", False)
        cid = arrow["correlation_id"][:8] if arrow["correlation_id"] else "#?"

        if arrow["_kind"] == "fwd":
            fwd_stroke = _HL["arrow"] if hl else _SVG_COLORS["arrow_fwd"]
            fwd_sw = "2.5" if hl else "1.5"
            ax1 = src_x + (5 if going_right else -5)
            ax2 = tgt_x - (8 if going_right else -8)
            parts.append(
                f'<line x1="{ax1}" y1="{arrow_y}" x2="{ax2}" y2="{arrow_y}" '
                f'stroke="{fwd_stroke}" stroke-width="{fwd_sw}" '
                f'marker-end="url(#arr-fwd)"/>'
            )
            if hl:
                bx = min(ax1, ax2) - 16
                parts.append(
                    f'<text x="{bx}" y="{arrow_y + 4}" text-anchor="middle" '
                    f'font-size="13">⚠️</text>'
                )
            if include_prompts and arrow["task"]:
                lines = _wrap_label(_short_task(arrow["task"]))
            else:
                lines = [f"[{cid}] delegate"]
            lbl_w = min(abs(tgt_x - src_x) - 16, 200)
            lbl_h = LABEL_PAD * 2 + len(lines) * LABEL_H_LINE
            lbl_cx = (src_x + tgt_x) // 2
            lbl_x = lbl_cx - lbl_w // 2
            lbl_y = arrow_y - lbl_h - 2
            lbl_bg     = _HL["label_bg"]     if hl else _SVG_COLORS["label_bg"]
            lbl_stroke_c = _HL["label_stroke"] if hl else _SVG_COLORS["label_stroke"]
            lbl_text_c   = _HL["label_text"]   if hl else _SVG_COLORS["label_text"]
            lbl_sw2 = "1.5" if hl else "1"
            parts.append(
                f'<rect x="{lbl_x}" y="{lbl_y}" width="{lbl_w}" height="{lbl_h}" '
                f'rx="3" fill="{lbl_bg}" stroke="{lbl_stroke_c}" stroke-width="{lbl_sw2}"/>'
            )
            for li, line in enumerate(lines):
                ty = lbl_y + LABEL_PAD + (li + 1) * LABEL_H_LINE - 2
                parts.append(
                    f'<text x="{lbl_cx}" y="{ty}" text-anchor="middle" '
                    f'fill="{lbl_text_c}">{_svg_escape(line)}</text>'
                )
        else:  # ret
            status_color = (_SVG_COLORS["success"] if arrow["status"] == "success"
                            else _SVG_COLORS["failure"])
            ax1 = tgt_x - (5 if going_right else -5)
            ax2 = src_x + (8 if going_right else -8)
            parts.append(
                f'<line x1="{ax1}" y1="{arrow_y}" x2="{ax2}" y2="{arrow_y}" '
                f'stroke="{status_color}" stroke-width="1.2" stroke-dasharray="5,3" '
                f'marker-end="url(#arr-ret)"/>'
            )
            if include_prompts and arrow.get("output"):
                ret_lines = _wrap_label(arrow["output"][:160], max_chars=40)
            else:
                ret_lines = [arrow["status"]]
            lbl_w = min(abs(tgt_x - src_x) - 16, 200)
            lbl_h = LABEL_PAD * 2 + len(ret_lines) * LABEL_H_LINE
            lbl_cx = (src_x + tgt_x) // 2
            lbl_x = lbl_cx - lbl_w // 2
            lbl_y = arrow_y + 2
            parts.append(
                f'<rect x="{lbl_x}" y="{lbl_y}" width="{lbl_w}" height="{lbl_h}" '
                f'rx="3" fill="#f0fdf4" stroke="#bbf7d0" stroke-width="1"/>'
            )
            for li, rline in enumerate(ret_lines):
                ty = lbl_y + LABEL_PAD + (li + 1) * LABEL_H_LINE - 2
                parts.append(
                    f'<text x="{lbl_cx}" y="{ty}" text-anchor="middle" '
                    f'font-size="10" fill="{status_color}">{_svg_escape(rline)}</text>'
                )

        y_cursor += slot_h

    parts.append("</svg>")
    return "\n".join(parts)


_HTML_TEMPLATE = """\
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <title>MAS Trajectory</title>
  <script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>
  <style>
    body {{ font-family: sans-serif; padding: 2rem; background: #f9fafb; }}
    .mermaid {{ background: white; padding: 1rem; border-radius: 8px;
                box-shadow: 0 1px 4px rgba(0,0,0,.12); }}
    h1 {{ color: #1e293b; font-size: 1.4rem; }}
    p.meta {{ color: #64748b; font-size: .85rem; }}
    .has-tip {{ cursor: help; text-decoration: underline dotted #94a3b8; }}
    .has-hl  {{ cursor: pointer; }}
    .has-agent-hl {{ cursor: default; }}
  </style>
</head>
<body>
  <h1>MAS Agent Trajectory</h1>
  <p class="meta">{n_delegations} delegation(s) · {n_agents} agent(s)</p>
  <div class="mermaid">
{diagram}
  </div>
  <script>
    const _TIPS      = {tooltip_json};
    const _HLABELS   = new Set({highlights_json});
    const _HAGENTS   = new Set({hagents_json});
    mermaid.initialize({{startOnLoad: false, theme: 'default'}});
    document.addEventListener('DOMContentLoaded', () => {{
      mermaid.run({{querySelector: '.mermaid'}}).then(() => {{
        document.querySelectorAll('.mermaid svg text, .mermaid svg tspan').forEach(el => {{
          const key = el.textContent.trim();
          // ── tooltips ──
          if (_TIPS[key]) {{
            const t = document.createElementNS('http://www.w3.org/2000/svg', 'title');
            t.textContent = _TIPS[key];
            el.parentElement.insertBefore(t, el.parentElement.firstChild);
            el.classList.add('has-tip');
          }}
          // ── highlights (amber recolor) ──
          if (_HLABELS.has(key)) {{
            el.style.fill = '#92400e';
            el.style.fontWeight = 'bold';
            el.classList.add('has-hl');
            try {{
              const bbox = el.getBBox();
              const rect = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
              rect.setAttribute('x',      String(bbox.x - 3));
              rect.setAttribute('y',      String(bbox.y));
              rect.setAttribute('width',  String(bbox.width + 6));
              rect.setAttribute('height', String(bbox.height));
              rect.setAttribute('fill',   '#fef3c7');
              rect.setAttribute('rx',     '3');
              rect.setAttribute('stroke', '#f59e0b');
              rect.setAttribute('stroke-width', '1.5');
              el.parentNode.insertBefore(rect, el);
            }} catch (_) {{}}
            // recolor any arrow line in the same message group
            const g = el.closest('g');
            if (g) {{
              g.querySelectorAll('line, path[d]').forEach(arrow => {{
                if (!arrow.getAttribute('d')?.startsWith('M0')) {{
                  arrow.style.stroke = '#d97706';
                  arrow.style.strokeWidth = '2.5';
                }}
              }});
            }}
          }}
          // ── agent node highlights (participant/actor boxes) ──
          if (_HAGENTS.has(key)) {{
            el.style.fill = '#d97706';
            el.style.fontWeight = 'bold';
            el.classList.add('has-agent-hl');
            const g2 = el.closest('g');
            if (g2) {{
              g2.querySelectorAll('rect, polygon').forEach(s => {{
                s.style.fill   = '#451a03';
                s.style.stroke = '#d97706';
                s.style.strokeWidth = '2';
              }});
            }}
          }}
        }});
      }});
    }});
  </script>
</body>
</html>
"""


def _build_tooltip_map(delegations: list[dict], include_prompts: bool) -> dict[str, str]:
    """Map every short label used in the Mermaid diagram to its full text."""
    tips: dict[str, str] = {}
    for i, d in enumerate(delegations, 1):
        cid_short = d["correlation_id"][:8] if d["correlation_id"] else f"#{i}"

        if d.get("fwd_only"):
            if include_prompts and d["task"]:
                short = _short_task(d["task"])
                full = d["task"]
                if short != full:
                    tips[short] = full
            continue

        if d.get("ret_only"):
            if include_prompts and d.get("output"):
                short = _short_task(d["output"], max_chars=80)
                full = d["output"]
                if short != full:
                    tips[short] = full
            continue

        # regular delegation — forward label
        if include_prompts and d["task"]:
            short_task = _short_task(d["task"])
            fwd_label = f"[{cid_short}] {short_task}"
            tips[fwd_label] = d["task"]
            tips[short_task] = d["task"]

        # return label
        if include_prompts and d.get("output"):
            short_out = _short_task(d["output"], max_chars=70)
            if short_out != d["output"]:
                tips[short_out] = d["output"]

    return tips


def _build_highlight_labels(
    delegations: list[dict], include_prompts: bool
) -> list[str]:
    """Return the short labels of highlighted delegations (for JS Set)."""
    labels: list[str] = []
    for i, d in enumerate(delegations, 1):
        if not d.get("highlighted"):
            continue
        if d.get("fwd_only") or d.get("ret_only"):
            continue
        cid_short = d["correlation_id"][:8] if d["correlation_id"] else f"#{i}"
        if include_prompts and d["task"]:
            short_task = _short_task(d["task"])
            labels.append(f"[{cid_short}] {short_task}")
            labels.append(short_task)
        else:
            labels.append(f"delegate [{cid_short}]")
        if include_prompts and d.get("output"):
            labels.append(_short_task(d["output"], max_chars=70))
    return labels


def _fmt_html(
    delegations: list[dict],
    agents: list[str],
    include_prompts: bool,
    highlight_agents: list[str] | None = None,
) -> str:
    """Render a self-contained HTML page with hover tooltips and highlights."""
    import json as _json
    diagram = _fmt_mermaid(delegations, agents, include_prompts)
    indented = textwrap.indent(diagram, "    ")
    tooltip_map = _build_tooltip_map(delegations, include_prompts)
    highlight_labels = _build_highlight_labels(delegations, include_prompts)
    return _HTML_TEMPLATE.format(
        n_delegations=len(delegations),
        n_agents=len(agents),
        diagram=indented,
        tooltip_json=_json.dumps(tooltip_map, ensure_ascii=False),
        highlights_json=_json.dumps(highlight_labels, ensure_ascii=False),
        hagents_json=_json.dumps(list(highlight_agents) if highlight_agents else [], ensure_ascii=False),
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def plot_trajectory(
    trace: Union[str, Path, list[dict]],
    fmt: str = "mermaid",
    include_prompts: bool = True,
    highlights: list[str] | None = None,
    highlight_agents: list[str] | None = None,
    highlight_keywords: list[str] | None = None,
    title: str | None = None,
) -> str:
    """Generate a trajectory diagram from a MAS event trace.

    Parameters
    ----------
    trace:
        A list of event dicts (already loaded), a path to a JSONL file, or a
        run_id string.  Strings / Paths are forwarded to :func:`load_trace`.
    fmt:
        Output format.  One of ``"mermaid"`` (default), ``"table"``, ``"html"``,
        ``"svg"``.
    include_prompts:
        When ``True`` (default), delegation task text is shown on diagram edges.
        Set to ``False`` for compact output.
    highlights:
        List of delegation identifiers to visually flag.  Each entry is either:
        - A correlation-id prefix (e.g. ``"f19445b6"``) — prefix-matched.
        - A 1-based index string (e.g. ``"2"``) — matches delegation #2.
        Highlighted arrows are rendered in amber with a ⚠️ marker.
    highlight_agents:
        List of agent names whose participant/actor nodes to highlight in amber.
        E.g. ``["telemetry", "backend", "db"]`` marks the agents with blind spots.
    highlight_keywords:
        List of keywords (case-insensitive substrings) to auto-detect in
        delegation task/output text.  Matching delegations are highlighted
        exactly like entries in *highlights*.

    Returns
    -------
    str
        Formatted diagram string ready to print or write to a file.
    """
    if not isinstance(trace, list):
        trace = load_trace(trace)

    if not trace:
        return "(empty trace — no events)"

    delegations = _extract_delegations(trace)
    agents = _extract_agent_order(trace)

    # Mark highlighted delegations before inserting the user frame so that
    # user-provided indices refer to real agent-to-agent delegations (1-based).
    hl_idxs = (
        _resolve_highlights(delegations, highlights)
        | _resolve_keyword_highlights(delegations, highlight_keywords)
    )
    for i in hl_idxs:
        delegations[i] = {**delegations[i], "highlighted": True}

    # Split the user frame into fwd-only (first) and ret-only (last) so that
    # all internal agent delegations appear sandwiched between prompt and answer.
    user_frame = _extract_user_frame(trace)
    if user_frame and user_frame["target"] in agents:
        fwd = {**user_frame, "fwd_only": True}
        ret = {
            **user_frame,
            "source": user_frame["target"],   # entry-agent → User
            "target": "User",
            "ret_only": True,
        }
        delegations = [fwd] + delegations + [ret]
        agents = ["User"] + [a for a in agents if a != "User"]

    fmt = fmt.lower()
    if fmt == "mermaid":
        return _fmt_mermaid(delegations, agents, include_prompts)
    elif fmt == "md":
        diagram = _fmt_mermaid(delegations, agents, include_prompts)
        fenced = f"```mermaid\n{diagram}\n```"
        if title:
            return f"## {title}\n\n{fenced}"
        return fenced
    elif fmt == "table":
        return _fmt_table(delegations, include_prompts)
    elif fmt == "html":
        return _fmt_html(delegations, agents, include_prompts, highlight_agents=highlight_agents)
    elif fmt == "svg":
        return _fmt_svg_mermaid(delegations, agents, include_prompts)
    elif fmt == "svg_native":
        return _fmt_svg_native(delegations, agents, include_prompts, highlight_agents=highlight_agents)
    else:
        raise ValueError(f"Unknown format '{fmt}'. Choose: mermaid, md, table, html, svg, svg_native")
