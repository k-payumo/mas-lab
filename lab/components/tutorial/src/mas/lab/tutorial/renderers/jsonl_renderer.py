"""JSONL / OTel span artifact renderer."""
from __future__ import annotations

import json
from typing import Any


def _escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def render(content: str, data: Any = None) -> str:
    """Render a JSONL file as a list of syntax-highlighted JSON objects."""
    lines = [l.strip() for l in content.splitlines() if l.strip()]
    total = len(lines)
    shown = lines[:20]   # Show first 20 lines

    parts = [
        f'<div class="artifact-viewer artifact-jsonl">'
        f'<div class="jsonl-summary">{total} lines · showing first {min(total, 20)}</div>'
    ]
    for line in shown:
        try:
            pretty = json.dumps(json.loads(line), indent=2, ensure_ascii=False)
        except (json.JSONDecodeError, ValueError):
            pretty = line
        safe = _escape(pretty)
        parts.append(
            '<details class="jsonl-entry"><summary>▶ line</summary>'
            f'<pre><code class="language-json hljs-target">{safe}</code></pre>'
            "</details>"
        )
    if total > 20:
        parts.append(f'<div class="jsonl-more">… {total - 20} more lines</div>')
    parts.append(
        "<script>if(window.hljs){"
        "document.querySelectorAll('.hljs-target').forEach(el => hljs.highlightElement(el));}"
        "</script>"
    )
    parts.append("</div>")
    return "".join(parts)


def render_otel(content: str, data: Any = None) -> str:
    """Render OTel JSONL as an indented span tree with computed durations and MAS attributes."""
    from datetime import datetime, timezone

    lines = [l.strip() for l in content.splitlines() if l.strip()]

    spans: list[dict] = []
    for line in lines:
        try:
            spans.append(json.loads(line))
        except (json.JSONDecodeError, ValueError):
            continue  # skip malformed lines

    if not spans:
        return '<div class="artifact-viewer artifact-otel"><em>No spans found.</em></div>'

    # Build id → span index and parent map
    def _span_id(s: dict) -> str:
        return s.get("context", {}).get("span_id", "") or s.get("spanId", "")

    id_map: dict[str, dict] = {_span_id(s): s for s in spans if _span_id(s)}
    children: dict[str, list[str]] = {sid: [] for sid in id_map}
    roots: list[str] = []
    for sid, s in id_map.items():
        pid = s.get("parent_id") or s.get("parentSpanId")
        if pid and pid in id_map:
            children[pid].append(sid)
        else:
            roots.append(sid)

    def _dur(s: dict) -> str:
        try:
            t0 = datetime.fromisoformat(s["start_time"].replace("Z", "+00:00"))
            t1 = datetime.fromisoformat(s["end_time"].replace("Z", "+00:00"))
            ms = (t1 - t0).total_seconds() * 1000
            return f"{ms:.0f} ms"
        except Exception:
            ns = s.get("duration", s.get("durationNano", 0))
            try:
                return f"{int(ns) / 1_000_000:.0f} ms"
            except Exception:
                return "—"

    def _mas_hint(s: dict) -> str:
        attrs = s.get("attributes", {})
        hints: list[str] = []
        for key in ("mas.agent.id", "mas.llm.model", "mas.tool.name",
                    "mas.boundary", "mas.agent.name"):
            v = attrs.get(key)
            if v:
                short_key = key.split(".")[-1]
                hints.append(f'{short_key}=<em>{_escape(str(v))}</em>')
        return "  " + "  ".join(hints) if hints else ""

    parts: list[str] = [
        f'<div class="artifact-viewer artifact-otel">'
        f'<div class="otel-summary">{len(spans)} spans — OTel trace</div>'
        '<div class="otel-tree">'
    ]

    def _render_node(sid: str, depth: int) -> None:
        s = id_map[sid]
        name = _escape(str(s.get("name", "(unnamed)")))
        dur = _dur(s)
        attrs = s.get("attributes", {})
        attr_count = len(attrs) if isinstance(attrs, dict) else 0
        hint = _mas_hint(s)
        indent = depth * 20
        connector = "└─ " if depth > 0 else ""
        parts.append(
            f'<div class="otel-row" style="padding-left:{indent}px">'
            f'<span class="otel-connector">{connector}</span>'
            f'<span class="otel-span-name">{name}</span>'
            f'<span class="otel-span-dur">{dur}</span>'
            f'<span class="otel-span-attrs">{attr_count} attrs</span>'
            f'<span class="otel-span-hint">{hint}</span>'
            f'</div>'
        )
        for child_id in children.get(sid, []):
            _render_node(child_id, depth + 1)

    for root_id in roots:
        _render_node(root_id, 0)

    parts.append("</div></div>")
    return "".join(parts)
