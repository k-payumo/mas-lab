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
    """Render OTel JSONL as span cards showing name, duration, and attributes."""
    lines = [l.strip() for l in content.splitlines() if l.strip()]
    total = len(lines)

    spans = []
    for line in lines:
        try:
            spans.append(json.loads(line))
        except (json.JSONDecodeError, ValueError):
            spans.append({"name": "(parse error)", "_raw": line})

    parts = [
        f'<div class="artifact-viewer artifact-otel">'
        f'<div class="otel-summary">{total} spans</div>'
        '<div class="otel-spans">'
    ]

    for span in spans:
        name = _escape(str(span.get("name", span.get("operationName", "(unnamed)"))))

        # Duration (OTel uses microseconds in duration_ns / 1000 or nanoseconds)
        duration_ns = span.get("duration", span.get("durationNano", 0))
        try:
            duration_ms = int(duration_ns) / 1_000_000
            dur_str = f"{duration_ms:.1f} ms"
        except (TypeError, ValueError):
            dur_str = "—"

        attrs = span.get("attributes", span.get("tags", {}))
        attr_count = len(attrs) if isinstance(attrs, dict) else 0

        parts.append(
            f'<div class="otel-span-card">'
            f'<div class="otel-span-name">{name}</div>'
            f'<div class="otel-span-meta">'
            f'<span class="otel-dur">{dur_str}</span>'
            f'<span class="otel-attrs">{attr_count} attrs</span>'
            f"</div>"
            f"</div>"
        )

    parts.append("</div></div>")
    return "".join(parts)
