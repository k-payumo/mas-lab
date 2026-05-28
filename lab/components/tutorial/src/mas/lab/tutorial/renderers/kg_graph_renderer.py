"""KG graph renderer — renders a Knowledge Graph using the KGWidget component.

Embeds the standalone KGWidget JS/CSS (from mas.lab.plots.kg_widget) so the
panel renders identically whether viewed inside a tutorial page or exported as
a standalone HTML file via ``mas-lab plot kg``.

Features (via KGWidget):
  - Collapsible left filter panel: node-type and edge-type checkboxes,
    check-all / check-none, layout selector
  - Cytoscape.js graph (dagre / dagre-LR / cose-bilkent / cose)
  - Click-to-inspect details panel (slides in from the right)
  - SVG export button
  - Live-update via ``el._kgWidget.setData(newKg)`` when the WS delivers
    a fresh file via the ``artifact_ready`` message

Viz params (via YAML ``viz:`` block or inline ``params:``):
  layout      dagre | dagre-lr | cose-bilkent | cose   (default: dagre)
  panelMode   open | closed                            (default: open)
  maxNodes    integer                                  (default: 300)

Registered viz names:  ``kg-graph``  (also aliased from ``kg``)
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


# ── CDN scripts required by KGWidget (order matters) ──────────────────────
_CDN_SCRIPTS = [
    "https://cdn.jsdelivr.net/npm/cytoscape@3.30.2/dist/cytoscape.min.js",
    "https://cdn.jsdelivr.net/npm/dagre@0.8.5/dist/dagre.min.js",
    "https://cdn.jsdelivr.net/npm/cytoscape-dagre@2.5.0/cytoscape-dagre.js",
    "https://cdn.jsdelivr.net/npm/layout-base@2.0.1/layout-base.js",
    "https://cdn.jsdelivr.net/npm/cose-base@2.2.0/cose-base.js",
    "https://cdn.jsdelivr.net/npm/cytoscape-cose-bilkent@4.1.0/cytoscape-cose-bilkent.js",
    "https://cdn.jsdelivr.net/npm/cytoscape-svg@0.4.0/cytoscape-svg.js",
]

_CDN_TAGS = "\n".join(f'<script src="{u}"></script>' for u in _CDN_SCRIPTS)


def _widget_assets() -> tuple[str, str]:
    """Return (js_source, css_source) from the kg_widget package."""
    try:
        from mas.lab.plots.kg_widget import get_widget_js, get_widget_css  # type: ignore[import]
        return get_widget_js(), get_widget_css()
    except Exception:
        return "", ""


def render(content: str, data: Any = None, params: dict = {}) -> str:
    """Render KG JSON as an interactive KGWidget panel."""
    try:
        kg = json.loads(content) if isinstance(content, str) else (data or {})
    except (json.JSONDecodeError, ValueError):
        return '<div class="artifact-viewer artifact-kg-graph"><em>Invalid KG JSON.</em></div>'

    layout     = params.get("layout",    "dagre")
    panel_mode = params.get("panelMode", "open")
    max_nodes  = int(params.get("maxNodes", params.get("max_nodes", 300)))
    title      = params.get("title", "")

    node_count = len(kg.get("nodes", []))
    edge_count = len(kg.get("edges", []))
    uid        = hashlib.md5(content[:256].encode(), usedforsecurity=False).hexdigest()[:8]

    kg_json   = json.dumps(kg, ensure_ascii=False)
    opts_json = json.dumps({
        "panelMode": panel_mode,
        "layout":    layout,
        "maxNodes":  max_nodes,
        "title":     title,
    }, ensure_ascii=False)

    widget_js, widget_css = _widget_assets()

    # Inject CDN + widget assets once per page using a guard flag.
    # The <script> tag appends both a <style> and the KGWidget <script>
    # to <head> the first time any kg renderer renders on this page.
    if widget_js:
        assets_guard = (
            "<script>"
            "if(!window.__kgWidgetLoaded){window.__kgWidgetLoaded=true;"
            + _CDN_TAGS
            + f"var _ks=document.createElement('style');"
            f"_ks.textContent={json.dumps(widget_css)};"
            f"document.head.appendChild(_ks);"
            f"var _kj=document.createElement('script');"
            f"_kj.textContent={json.dumps(widget_js)};"
            f"document.head.appendChild(_kj);"
            "}"
            "</script>"
        )
    else:
        assets_guard = _CDN_TAGS  # fallback: CDN only, KGWidget won't load

    truncated_note = (
        f'<div style="font-size:10px;color:#64748b;padding:2px 6px">'
        f'Showing first {max_nodes} of {node_count} nodes — '
        f'set <code>params.maxNodes</code> in step YAML to increase.</div>'
        if node_count > max_nodes else ""
    )

    return (
        f'<div class="artifact-viewer artifact-kg-graph">'
        f'{assets_guard}'
        f'<div style="font-size:10px;color:#64748b;padding:2px 6px">'
        f'{node_count} nodes · {edge_count} edges</div>'
        f'{truncated_note}'
        f'<div id="kgw-{uid}" style="height:520px;border-radius:4px;overflow:hidden"></div>'
        f'<script>'
        f'(function(){{'
        f'  function _boot(){{'
        f'    var el=document.getElementById("kgw-{uid}");'
        f'    if(!el||!window.KGWidget){{setTimeout(_boot,60);return;}}'
        f'    var kg={kg_json};'
        f'    var opts={opts_json};'
        f'    el._kgWidget=new KGWidget(el,kg,opts);'
        f'  }}'
        f'  _boot();'
        f'}})();'
        f'</script>'
        f'</div>'
    )
