"""Artifact renderer plugin registry.

All artifact types register one or more *viz plugins* here.  Types inherit
plugins from their parent type (e.g. ``kg`` inherits the ``json`` viz so a
Knowledge-Graph can always be viewed as raw JSON in addition to its own
``kg-graph`` and ``summary`` vizzes).

Public API::

    from mas.lab.tutorial.renderers import render_artifact

    html = render_artifact("kg", content, data)
    # → tabbed viz panel: Graph | Summary | JSON

    # With a VizConfig from the YAML step:
    html = render_artifact("kg", content, data, viz_config=step.viz)
"""
from __future__ import annotations

from typing import Any

from mas.lab.tutorial.renderers import (
    events_renderer,
    html_embed_renderer,
    ipynb_renderer,
    json_renderer,
    jsonl_renderer,
    kg_graph_renderer,
    pipeline_renderer,
    svg_renderer,
    table_renderer,
)
from mas.lab.tutorial.renderers.viz_registry import (
    register,
    render_viz_panel,
)


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

# -- JSON ---------------------------------------------------------------------
def _json_pretty(content: str, data: Any = None, params: dict = {}) -> str:
    return json_renderer.render(content, data)


register("json", "json", "JSON", _json_pretty)

# -- KG -----------------------------------------------------------------------
def _kg_graph(content: str, data: Any = None, params: dict = {}) -> str:
    return kg_graph_renderer.render(content, data, params)


def _kg_summary(content: str, data: Any = None, params: dict = {}) -> str:
    return json_renderer.render_kg(content, data)


register("kg", "kg-graph", "Graph", _kg_graph)
register("kg", "summary",  "Summary", _kg_summary)
# kg inherits json via _INHERIT -> "JSON" tab appears automatically

# -- JSONL --------------------------------------------------------------------
def _jsonl_list(content: str, data: Any = None, params: dict = {}) -> str:
    return jsonl_renderer.render(content, data)


register("jsonl", "jsonl", "JSONL", _jsonl_list)

# -- OTel ---------------------------------------------------------------------
def _otel_tree(content: str, data: Any = None, params: dict = {}) -> str:
    return jsonl_renderer.render_otel(content, data)


register("otel", "otel-tree", "Span Tree", _otel_tree)
# otel inherits jsonl -> "JSONL" tab appears automatically

# -- Events -------------------------------------------------------------------
def _events_badges(content: str, data: Any = None, params: dict = {}) -> str:
    return events_renderer.render(content, data, params)


register("events", "event-badges", "Events", _events_badges)
# events inherits jsonl -> "JSONL" tab appears automatically

# -- SVG ----------------------------------------------------------------------
def _svg_embed(content: str, data: Any = None, params: dict = {}) -> str:
    return svg_renderer.render(content, data)


register("svg", "svg", "SVG", _svg_embed)

# -- HTML embed ---------------------------------------------------------------
def _html_embed(content: str, data: Any = None, params: dict = {}) -> str:
    return html_embed_renderer.render(content, data)


register("html-embed", "html-embed", "HTML", _html_embed)
register("html",       "html-embed", "HTML", _html_embed)

# -- Pipeline -----------------------------------------------------------------
def _pipeline_flow(content: str, data: Any = None, params: dict = {}) -> str:
    return pipeline_renderer.render(content, data)


register("pipeline", "pipeline", "Pipeline", _pipeline_flow)

# -- Notebook -----------------------------------------------------------------
def _ipynb_render(content: str, data: Any = None, params: dict = {}) -> str:
    return ipynb_renderer.render(content, data)


register("ipynb", "notebook", "Notebook", _ipynb_render)

# -- Table / CSV --------------------------------------------------------------
def _table(content: str, data: Any = None, params: dict = {}) -> str:
    return table_renderer.render(content, data)


register(["table", "csv", "dataframe"], "table", "Table", _table)

# -- Text fallback ------------------------------------------------------------
def _render_text(content: str, data: Any = None, params: dict = {}) -> str:
    safe = (
        content.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    )
    return f'<div class="artifact-viewer"><pre class="artifact-text">{safe}</pre></div>'


register("text", "text", "Text", _render_text)


# ---------------------------------------------------------------------------
# Public API -- backwards-compatible
# ---------------------------------------------------------------------------

def render_artifact(
    artifact_type: str,
    content: str,
    artifact_data: Any = None,
    viz_config: Any = None,   # VizConfig | None
) -> str:
    """Render *content* for *artifact_type* as a (possibly tabbed) viz panel.

    *viz_config* is an optional ``VizConfig`` from the YAML step that controls
    which vizzes are shown, their order, and per-viz parameters.
    When *viz_config* is None all registered vizzes for the type are shown.
    """
    return render_viz_panel(artifact_type, content, artifact_data, viz_config)
