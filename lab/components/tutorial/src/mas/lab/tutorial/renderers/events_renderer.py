"""Event trace renderer — displays MAS events.jsonl as a badge timeline.

Each event is rendered as a coloured row with:
  - kind badge    (colour-coded: execution=green, llm=blue, tool=orange, …)
  - agent badge   (per-agent colour derived from agent_id hash)
  - relative timestamp (ms from trace start)
  - truncated call_id  (first 8 chars)
  - expandable detail panel with all fields

Registered viz names:  ``event-badges``
"""

from __future__ import annotations

import json
from typing import Any


# ── Kind → CSS class (colour category) ─────────────────────────────────────

_KIND_CLASS: dict[str, str] = {
    "execution_start":            "ev-exec",
    "execution_end":              "ev-exec",
    "infrastructure_info":        "ev-infra",
    "governance_checked":         "ev-gov",
    "context_part_contributed":   "ev-ctx",
    "context_assembled":          "ev-ctx",
    "processing_call_start":      "ev-proc",
    "processing_call_end":        "ev-proc",
    "llm_call_start":             "ev-llm",
    "llm_call_end":               "ev-llm",
    "tool_call_start":            "ev-tool",
    "tool_call_end":              "ev-tool",
    "tool_result_injected":       "ev-tool",
    "routing":                    "ev-route",
    "routing_result":             "ev-route",
    "hook_error":                 "ev-err",
    "user_output":                "ev-out",
}

# Palette for per-agent colour (cycled by hash)
_AGENT_PALETTE = [
    "#3b82f6", "#10b981", "#f59e0b", "#8b5cf6",
    "#ef4444", "#06b6d4", "#ec4899", "#84cc16",
]


def _esc(s: str) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _agent_color(agent_id: str) -> str:
    if not agent_id:
        return "#6b7280"
    h = sum(ord(c) for c in agent_id) % len(_AGENT_PALETTE)
    return _AGENT_PALETTE[h]


def _short_kind(kind: str) -> str:
    """Human-readable short label for the kind badge."""
    return kind.replace("_start", "▶").replace("_end", "◀").replace("_", " ")


def render(content: str, data: Any = None, params: dict = {}) -> str:
    """Render events.jsonl as a badge timeline."""
    lines = [l.strip() for l in content.splitlines() if l.strip()]
    events: list[dict] = []
    for line in lines:
        try:
            events.append(json.loads(line))
        except (json.JSONDecodeError, ValueError):
            continue

    if not events:
        return '<div class="artifact-viewer artifact-events"><em>No events found.</em></div>'

    # Compute time origin
    t0 = min(
        (e.get("timestamp", 0) for e in events if e.get("timestamp")),
        default=0,
    )

    # Collect unique agents for the legend
    agents: list[str] = []
    seen_agents: set[str] = set()
    for e in events:
        ag = e.get("agent_id") or ""
        if ag and ag not in seen_agents:
            agents.append(ag)
            seen_agents.add(ag)

    max_show = int(params.get("max_events", 200))
    shown = events[:max_show]
    hidden_count = len(events) - len(shown)

    # ── Agent legend ──────────────────────────────────────────────────────
    legend_parts: list[str] = []
    for ag in agents:
        col = _agent_color(ag)
        legend_parts.append(
            f'<span class="ev-agent-legend" style="border-color:{col};color:{col}">'
            f'{_esc(ag)}</span>'
        )
    legend_html = (
        f'<div class="ev-legend">{"".join(legend_parts)}</div>'
        if legend_parts else ""
    )

    # ── Event rows ────────────────────────────────────────────────────────
    rows: list[str] = []
    for i, ev in enumerate(shown):
        kind = ev.get("kind", "unknown")
        agent = ev.get("agent_id") or ""
        ts = ev.get("timestamp", 0)
        call_id = str(ev.get("call_id") or "")[:8]
        parent_call_id = str(ev.get("parent_call_id") or "")[:8]
        delta_ms = f"{(ts - t0) * 1000:.0f}" if ts else "—"

        kind_cls = _KIND_CLASS.get(kind, "ev-other")
        agent_col = _agent_color(agent)

        # Short detail: key fields (non-verbose)
        detail_fields = {k: v for k, v in ev.items()
                         if k not in ("kind", "agent_id", "timestamp", "call_id",
                                      "parent_call_id", "context", "input")
                         and v is not None}
        detail_safe = _esc(json.dumps(detail_fields, ensure_ascii=False))

        # Input/context truncated
        inp = ev.get("input") or ev.get("context") or ""
        inp_preview = _esc(str(inp)[:120] + ("…" if len(str(inp)) > 120 else ""))

        parent_badge = (
            f'<span class="ev-parent-id" title="parent call_id">{_esc(parent_call_id)}…</span>'
            if parent_call_id and parent_call_id != "None" else ""
        )

        rows.append(
            f'<details class="ev-row">'
            f'<summary class="ev-summary">'
            f'<span class="ev-kind-badge {kind_cls}">{_esc(_short_kind(kind))}</span>'
            f'<span class="ev-agent-badge" style="border-color:{agent_col};color:{agent_col}">'
            f'{_esc(agent) if agent else "—"}</span>'
            f'<span class="ev-ts">+{delta_ms} ms</span>'
            f'<span class="ev-call-id">{_esc(call_id)}…</span>'
            f'{parent_badge}'
            f'<span class="ev-preview">{inp_preview}</span>'
            f'</summary>'
            f'<div class="ev-detail">'
            f'<pre class="ev-detail-json">{detail_safe}</pre>'
            f'</div>'
            f'</details>'
        )

    more_html = (
        f'<div class="ev-more">… {hidden_count} more events (set max_events param to show all)</div>'
        if hidden_count else ""
    )

    return (
        f'<div class="artifact-viewer artifact-events">'
        f'<div class="ev-header">'
        f'<span class="ev-count">{len(events)} events</span>'
        f'{legend_html}'
        f'</div>'
        f'<div class="ev-timeline">{"".join(rows)}</div>'
        f'{more_html}'
        f'</div>'
    )
