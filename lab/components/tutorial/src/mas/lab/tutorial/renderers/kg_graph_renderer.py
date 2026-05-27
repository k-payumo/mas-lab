"""KG graph renderer — renders a Knowledge Graph as an interactive Cytoscape.js
network.

Node types are colour-coded and sized by importance.  Edges use the ``relation``
field when available.  The graph is fully interactive: pan, zoom, click a node
to inspect its properties in a side-panel.

Registered viz names:  ``kg-graph``

The renderer generates a ``<div class="cy-container">`` that contains:
  - A ``<div id="cy-{uid}">`` div consumed by Cytoscape.js
  - An embedded ``<script>`` that calls ``_initCy(id, elements, layout)``

``_initCy`` is defined in ``web_renderer.py``'s JS bundle and is called by
``_postRender()`` whenever a ``.cy-container`` appears in the DOM.
"""

from __future__ import annotations

import json
import hashlib
from typing import Any


# ── Node type → colour / size ───────────────────────────────────────────────

_NODE_STYLE: dict[str, dict] = {
    "Session":              {"bg": "#334155", "color": "#94a3b8", "size": 36},
    "Run":                  {"bg": "#1e3a5f", "color": "#60a5fa", "size": 28},
    "Agent":                {"bg": "#3b0764", "color": "#c084fc", "size": 32},
    "Worker":               {"bg": "#4c1d95", "color": "#ddd6fe", "size": 26},
    "MASCall":              {"bg": "#1e4d8c", "color": "#93c5fd", "size": 22},
    "AgentCall":            {"bg": "#1d4ed8", "color": "#bfdbfe", "size": 22},
    "LLMCall":              {"bg": "#0c4a6e", "color": "#7dd3fc", "size": 20},
    "ToolCall":             {"bg": "#78350f", "color": "#fde68a", "size": 20},
    "ProcessingCall":       {"bg": "#1e3a5f", "color": "#a5b4fc", "size": 18},
    "GovernanceEvent":      {"bg": "#422006", "color": "#fbbf24", "size": 18},
    "ContextContribution":  {"bg": "#1e3a5f", "color": "#67e8f9", "size": 14},
    "CallAnnotation":       {"bg": "#1c1917", "color": "#a8a29e", "size": 14},
    "State":                {"bg": "#064e3b", "color": "#34d399", "size": 16},
    "Transition":           {"bg": "#14532d", "color": "#86efac", "size": 14},
    "Tool":                 {"bg": "#451a03", "color": "#fb923c", "size": 24},
    "LLM":                  {"bg": "#0c4a6e", "color": "#38bdf8", "size": 24},
    "Skill":                {"bg": "#2d1b69", "color": "#a78bfa", "size": 24},
}

_DEFAULT_STYLE: dict = {"bg": "#1e293b", "color": "#94a3b8", "size": 18}


def _short_label(node: dict) -> str:
    """Derive a concise display label for a node."""
    t = node.get("node_type", "")
    for key in ("agentId", "agentName", "name", "toolName", "llmName",
                "modelName", "processingName", "callId", "id"):
        val = node.get(key)
        if val and str(val) != node.get("id", ""):
            s = str(val)
            return s[:24] + ("…" if len(s) > 24 else "")
    return (node.get("id") or t or "?")[:24]


def render(content: str, data: Any = None, params: dict = {}) -> str:
    """Render KG JSON as an interactive Cytoscape.js force graph."""
    try:
        kg = json.loads(content) if isinstance(content, str) else (data or {})
    except (json.JSONDecodeError, ValueError):
        return '<div class="artifact-viewer artifact-kg-graph"><em>Invalid KG JSON.</em></div>'

    nodes_raw: list[dict] = kg.get("nodes", [])
    edges_raw: list[dict] = kg.get("edges", [])

    # Limit nodes for performance (can be overridden via params)
    max_nodes = int(params.get("max_nodes", 120))
    if len(nodes_raw) > max_nodes:
        nodes_raw = nodes_raw[:max_nodes]
        node_ids = {n.get("id") for n in nodes_raw}
        edges_raw = [
            e for e in edges_raw
            if (e.get("source") or e.get("from") or e.get("from_id", "")) in node_ids
            and (e.get("target") or e.get("to") or e.get("to_id", "")) in node_ids
        ]

    # Build Cytoscape elements
    cy_elements: list[dict] = []

    for n in nodes_raw:
        nid = n.get("id") or n.get("node_type", "?")
        ntype = n.get("node_type", "")
        style = _NODE_STYLE.get(ntype, _DEFAULT_STYLE)
        label = _short_label(n)

        # Tooltip: all fields except verbose blobs
        tooltip_fields = {k: v for k, v in n.items()
                          if k not in ("content", "prompt", "completion", "inputContent",
                                       "outputContent", "toolArguments", "toolOutput")
                          and v is not None}
        tooltip = json.dumps(tooltip_fields, ensure_ascii=False)

        cy_elements.append({
            "data": {
                "id": nid,
                "label": label,
                "node_type": ntype,
                "bg": style["bg"],
                "color": style["color"],
                "size": style["size"],
                "tooltip": tooltip,
            },
            "classes": f"node-{ntype.lower()}",
        })

    for i, e in enumerate(edges_raw):
        src = (e.get("source") or e.get("from") or e.get("from_id")
               or e.get("source_id") or "")
        tgt = (e.get("target") or e.get("to") or e.get("to_id")
               or e.get("target_id") or "")
        if not src or not tgt:
            continue
        rel = e.get("relation") or e.get("type") or e.get("label") or e.get("edge_type") or ""
        cy_elements.append({
            "data": {
                "id": f"e{i}",
                "source": src,
                "target": tgt,
                "label": rel[:20] if rel else "",
            },
        })

    # Unique container ID (based on content hash)
    uid = hashlib.md5(content[:256].encode(), usedforsecurity=False).hexdigest()[:8]

    elements_json = json.dumps(cy_elements, ensure_ascii=False)
    layout = params.get("layout", "cose")
    legend = _build_legend(nodes_raw)
    node_count = len(nodes_raw)
    edge_count = len(edges_raw)
    truncated_note = (
        f'<div class="cy-note">Showing first {max_nodes} of {len(kg.get("nodes", []))} nodes. '
        f'Set <code>params.graph.max_nodes</code> in YAML to increase.</div>'
        if len(kg.get("nodes", [])) > max_nodes else ""
    )

    return (
        f'<div class="artifact-viewer artifact-kg-graph">'
        f'<div class="cy-header">'
        f'<span class="cy-stat">{node_count} nodes · {edge_count} edges</span>'
        f'{legend}'
        f'</div>'
        f'{truncated_note}'
        f'<div class="cy-container">'
        f'  <div id="cy-{uid}" class="cy-canvas"></div>'
        f'  <div class="cy-detail" id="cy-detail-{uid}">'
        f'    <pre class="cy-detail-pre"></pre>'
        f'  </div>'
        f'</div>'
        f'<script>'
        f'(function(){{'
        f'  var el=document.getElementById("cy-{uid}");'
        f'  if(el && window._initCy) _initCy("{uid}",{elements_json},"{layout}");'
        f'  else if(el) el.dataset.cyPending=JSON.stringify({{uid:"{uid}",elements:{elements_json},layout:"{layout}"}});'
        f'}})();'
        f'</script>'
        f'</div>'
    )


def _build_legend(nodes: list[dict]) -> str:
    from collections import Counter
    counts: Counter = Counter(n.get("node_type", "") for n in nodes)
    parts: list[str] = []
    for ntype, cnt in sorted(counts.items()):
        style = _NODE_STYLE.get(ntype, _DEFAULT_STYLE)
        parts.append(
            f'<span class="cy-legend-item" '
            f'style="background:{style["bg"]};color:{style["color"]}">'
            f'{ntype} <strong>{cnt}</strong>'
            f'</span>'
        )
    return f'<div class="cy-legend">{"".join(parts)}</div>'
