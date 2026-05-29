"""KG graph renderer — renders a Knowledge Graph using the KGWidget or KGComposer component.

Embeds the standalone KGWidget JS/CSS (from mas.lab.plots.kg_widget) so the
panel renders identically whether viewed inside a tutorial page or exported as
a standalone HTML file via ``mas-lab plot kg``.

Features (via KGWidget / KGComposer):
  - Collapsible left filter panel (matrix icon-toggles, layered checkboxes, or flat)
  - Cytoscape.js graph (dagre / dagre-LR / cose-bilkent / cose)
  - Click-to-inspect details panel (slides in from the right)
  - Latent-space scatter view, aggregate statistics view
  - SVG export button
  - Live-update via ``el._kgWidget.setData(newKg)`` when the WS delivers
    a fresh file via the ``artifact_ready`` message

Viz params (via YAML ``viz:`` block or inline ``params:``):
  component      widget | graph | composer          (default: composer when filter_panel=matrix)
  filter_panel   matrix | layered | flat | false    (default: matrix)
  panel_mode     open | closed                      (default: open)
  layout         dagre | dagre-lr | cose-bilkent    (default: dagre)
  maxNodes       integer                            (default: 300)
  kg_view        true | false                       (default: true)
  latent_view    true | false                       (default: false)
  aggregate_view true | false                       (default: false)
  compare_view   true | false                       (default: false)
  filter_schema  true | false                       (default: true)
  preset         string preset id                   (default: none)
  title          string                             (default: '')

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


def _composer_assets() -> tuple[str, str]:
    """Return (js_source, css_source) for KGComposer."""
    try:
        from mas.lab.plots.kg_widget import get_composer_js, get_composer_css  # type: ignore[import]
        return get_composer_js(), get_composer_css()
    except Exception:
        return "", ""


def render(content: str, data: Any = None, params: dict = {}) -> str:
    """Render KG JSON as an interactive KGWidget / KGComposer panel."""
    try:
        kg = json.loads(content) if isinstance(content, str) else (data or {})
    except (json.JSONDecodeError, ValueError):
        return '<div class="artifact-viewer artifact-kg-graph"><em>Invalid KG JSON.</em></div>'

    # ── Params ─────────────────────────────────────────────────────────────
    layout         = params.get("layout",        "dagre")
    panel_mode     = params.get("panelMode",     params.get("panel_mode",     "open"))
    max_nodes      = int(params.get("maxNodes",  params.get("max_nodes",      300)))
    title          = params.get("title",         "")
    filter_panel   = params.get("filterPanel",   params.get("filter_panel",   "matrix"))
    filter_schema  = params.get("filterSchema",  params.get("filter_schema",  True))
    kg_view        = params.get("kgView",        params.get("kg_view",        True))
    latent_view    = params.get("latentView",    params.get("latent_view",    False))
    aggregate_view = params.get("aggregateView", params.get("aggregate_view", False))
    compare_view   = params.get("compareView",   params.get("compare_view",   False))
    preset         = params.get("preset",        None)

    # Determine constructor
    component = params.get("component", "")
    if component == "graph":
        js_constructor = "KGGraph"
        use_composer   = False
    elif component == "widget" or filter_panel in ("layered", "flat"):
        js_constructor = "KGWidget"
        use_composer   = False
    else:
        # Default: use KGComposer (matrix filter panel)
        js_constructor = "KGComposer"
        use_composer   = True

    node_count = len(kg.get("nodes", []))
    edge_count = len(kg.get("edges", []))
    uid        = hashlib.md5(content[:256].encode(), usedforsecurity=False).hexdigest()[:8]

    kg_json = json.dumps(kg, ensure_ascii=False)

    if use_composer:
        opts_json = json.dumps({
            "layout":        layout,
            "panelMode":     panel_mode,
            "panel_mode":    panel_mode,
            "maxNodes":      max_nodes,
            "title":         title,
            "filter_panel":  filter_panel,
            "filter_schema": filter_schema,
            "kg_view":       kg_view,
            "latent_view":   latent_view,
            "aggregate_view": aggregate_view,
            "compare_view":  compare_view,
            "preset":        preset,
        }, ensure_ascii=False)
    else:
        opts_json = json.dumps({
            "panelMode":   panel_mode,
            "layout":      layout,
            "maxNodes":    max_nodes,
            "title":       title,
            "filterStyle": filter_panel if filter_panel in ("flat", "layered") else "layered",
        }, ensure_ascii=False)

    # ── Asset injection (once per page via guard flag) ──────────────────────
    widget_js,   widget_css   = _widget_assets()
    composer_js, composer_css = _composer_assets() if use_composer else ("", "")

    if widget_js:
        # Inject widget assets (CSS + KGGraph / KGWidget)
        extra_css = json.dumps(widget_css + (composer_css if use_composer else ""))
        extra_js  = json.dumps(widget_js  + "\n" + (composer_js if use_composer else ""))
        assets_guard = (
            "<script>"
            "(function(){"
            "if(window.__kgWidgetLoaded)return;"
            "window.__kgWidgetLoaded=true;"
            f"var _ks=document.createElement('style');"
            f"_ks.textContent={extra_css};"
            f"document.head.appendChild(_ks);"
            f"var _kj=document.createElement('script');"
            f"_kj.textContent={extra_js};"
            f"document.head.appendChild(_kj);"
            "})();"
            "</script>"
        )
    else:
        assets_guard = ""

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
        f'<div id="kgw-{uid}" style="height:580px;border-radius:4px;overflow:hidden"></div>'
        f'<script>'
        f'(function(){{'
        f'  function _boot(){{'
        f'    var el=document.getElementById("kgw-{uid}");'
        f'    if(!el||!window.{js_constructor}){{setTimeout(_boot,60);return;}}'
        f'    var kg={kg_json};'
        f'    var opts={opts_json};'
        f'    el._kgWidget=new {js_constructor}(el,kg,opts);'
        f'  }}'
        f'  _boot();'
        f'}})();'
        f'</script>'
        f'</div>'
    )
