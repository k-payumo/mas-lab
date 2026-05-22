"""Artifact renderer plugin registry.

Each renderer module exposes one or more ``render(content, data)`` functions.
Add a new renderer by creating a module in this package and registering it here.

Example::

    from mas.lab.tutorial.renderers import render_artifact

    html = render_artifact("kg", kg_json_text)
"""
from __future__ import annotations

from typing import Any

from mas.lab.tutorial.renderers import (
    html_embed_renderer,
    ipynb_renderer,
    json_renderer,
    jsonl_renderer,
    pipeline_renderer,
    svg_renderer,
    table_renderer,
)


def _render_text(content: str, data: Any = None) -> str:
    safe = (
        content.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    )
    return f'<div class="artifact-viewer"><pre class="artifact-text">{safe}</pre></div>'


_REGISTRY: dict[str, Any] = {
    # JSON variants
    "json": json_renderer.render,
    "kg": json_renderer.render_kg,          # Knowledge-graph with node/edge summary
    # JSONL variants
    "jsonl": jsonl_renderer.render,
    "otel": jsonl_renderer.render_otel,     # OTel spans with name/duration cards
    # Tabular
    "table": table_renderer.render,
    "csv": table_renderer.render,
    "dataframe": table_renderer.render,
    # Visual
    "svg": svg_renderer.render,
    "html": html_embed_renderer.render,
    "html-embed": html_embed_renderer.render,
    # Structural
    "pipeline": pipeline_renderer.render,   # Pipeline YAML → Mermaid flowchart
    # Notebooks
    "ipynb": ipynb_renderer.render,         # Jupyter notebook via notebookjs
    # Fallback
    "text": _render_text,
}


def render_artifact(artifact_type: str, content: str, artifact_data: Any = None) -> str:
    """Dispatch to the appropriate renderer for *artifact_type*."""
    fn = _REGISTRY.get(artifact_type, _render_text)
    return fn(content, artifact_data)
