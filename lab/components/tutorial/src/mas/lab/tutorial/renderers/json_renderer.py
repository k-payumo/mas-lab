"""JSON artifact renderer — syntax-highlighted JSON with optional KG summary."""
from __future__ import annotations

import json
from typing import Any


def _escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def render(content: str, data: Any = None) -> str:
    """Render a JSON artifact with syntax highlighting via highlight.js."""
    try:
        parsed = json.loads(content)
        pretty = json.dumps(parsed, indent=2, ensure_ascii=False)
    except (json.JSONDecodeError, ValueError):
        pretty = content

    safe = _escape(pretty)
    # highlight.js processes <code class="language-json"> at page-load / re-init
    return (
        '<div class="artifact-viewer artifact-json">'
        '<pre><code class="language-json hljs-target">'
        f"{safe}"
        "</code></pre>"
        "<script>if(window.hljs){"
        "document.querySelectorAll('.hljs-target').forEach(el => hljs.highlightElement(el));}"
        "</script>"
        "</div>"
    )


def render_kg(content: str, data: Any = None) -> str:
    """Render a Knowledge-Graph JSON with node/edge summary header."""
    try:
        parsed = json.loads(content)
    except (json.JSONDecodeError, ValueError):
        return render(content, data)

    nodes = parsed.get("nodes", [])
    edges = parsed.get("edges", [])

    # Count by type
    node_types: dict[str, int] = {}
    for n in nodes:
        t = n.get("node_type") or n.get("type", "unknown")
        node_types[t] = node_types.get(t, 0) + 1

    edge_types: dict[str, int] = {}
    for e in edges:
        t = e.get("relation") or e.get("type", "unknown")
        edge_types[t] = edge_types.get(t, 0) + 1

    def _badge(label: str, count: int, color: str) -> str:
        return (
            f'<span class="kg-badge" style="background:{color}">'
            f"{label} <strong>{count}</strong></span>"
        )

    node_badges = " ".join(_badge(t, c, "#1e4d8c") for t, c in sorted(node_types.items()))
    edge_badges = " ".join(_badge(t, c, "#2d6a4f") for t, c in sorted(edge_types.items()))

    summary = (
        '<div class="kg-summary">'
        f'<div class="kg-row"><span class="kg-label">Nodes ({len(nodes)})</span> {node_badges}</div>'
        f'<div class="kg-row"><span class="kg-label">Edges ({len(edges)})</span> {edge_badges}</div>'
        "</div>"
    )

    pretty = json.dumps(parsed, indent=2, ensure_ascii=False)
    safe = _escape(pretty)
    code_html = (
        '<pre><code class="language-json hljs-target">'
        f"{safe}"
        "</code></pre>"
        "<script>if(window.hljs){"
        "document.querySelectorAll('.hljs-target').forEach(el => hljs.highlightElement(el));}"
        "</script>"
    )
    return f'<div class="artifact-viewer artifact-kg">{summary}{code_html}</div>'
