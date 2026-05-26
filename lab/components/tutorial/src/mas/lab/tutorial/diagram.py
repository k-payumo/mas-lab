"""Diagram renderer registry.

Supported renderers and their client-side dependencies:
  mermaid   — mermaid@10 (already loaded)
  graphviz  — @viz-js/viz (loaded via CDN)
  latex     — KaTeX auto-render (loaded via CDN)

Usage in scenario YAML (fenced code blocks inside content/slide steps):

    ```mermaid
    flowchart TD
        A["Step 1"] --> B["Step 2"]
    ```

    ```graphviz
    digraph G { A -> B -> C }
    ```

    ```latex
    E = mc^2
    ```

Usage from Python (for auto-generated steps like the outline):

    from mas.lab.tutorial.diagram import build_outline_diagram
    content = build_outline_diagram(sections, renderer="mermaid")
    # returns a markdown string with a fenced code block
"""

from __future__ import annotations

from typing import List


# ---------------------------------------------------------------------------
# Renderer classes
# ---------------------------------------------------------------------------

class MermaidRenderer:
    name = "mermaid"

    def render_html(self, source: str) -> str:
        return f'<div class="mermaid">{source}</div>'

    def fenced_marker(self) -> str:
        return "mermaid"


class GraphvizRenderer:
    name = "graphviz"

    def render_html(self, source: str) -> str:
        escaped = source.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")
        return f'<div class="graphviz" data-dot="{escaped}"></div>'

    def fenced_marker(self) -> str:
        return "graphviz"


class LatexRenderer:
    name = "latex"

    def render_html(self, source: str) -> str:
        # KaTeX auto-render picks up $$...$$ delimiters
        return f'<div class="latex-block">$$\n{source}\n$$</div>'

    def fenced_marker(self) -> str:
        return "latex"


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

_REGISTRY: dict[str, MermaidRenderer | GraphvizRenderer | LatexRenderer] = {
    r.name: r for r in [MermaidRenderer(), GraphvizRenderer(), LatexRenderer()]
}

#: Names of all registered renderers — used by web/article renderers to
#: configure marked.js code-block interception.
RENDERER_NAMES: list[str] = list(_REGISTRY.keys())


def render_diagram(source: str, renderer: str = "mermaid") -> str:
    """Return an HTML snippet for *source* using the named *renderer*.

    Falls back to a syntax-highlighted code block for unknown renderers.
    """
    r = _REGISTRY.get(renderer)
    if r is None:
        return f'<pre><code class="language-{renderer}">{source}</code></pre>'
    return r.render_html(source)


# ---------------------------------------------------------------------------
# Outline diagram builder
# ---------------------------------------------------------------------------

def build_outline_diagram(sections, renderer: str = "mermaid") -> str:
    """Build an outline diagram from a list of Section objects.

    Returns a markdown string containing a fenced code block so it can be
    embedded directly in step.content and rendered by marked.js.
    """
    if renderer == "mermaid":
        source = _outline_mermaid(sections)
    else:
        # Fallback: plain markdown list
        lines = []
        for sec in sections:
            desc = f" — {sec.description}" if sec.description else ""
            lines.append(f"- **{sec.id} · {sec.title}**{desc}")
        source = "\n".join(lines)
        return source

    return f"```mermaid\n{source}\n```"


def _outline_mermaid(sections) -> str:
    """Mermaid flowchart (top-down) listing tutorial sections."""
    nodes: list[str] = []
    edges: list[str] = []
    prev: str | None = None

    for sec in sections:
        nid = "S" + sec.id.replace("-", "_").replace(".", "_")
        # Mermaid v10 backtick strings support markdown inline formatting
        desc = sec.description or ""
        if len(desc) > 55:
            desc = desc[:52] + "..."
        desc_line = f"\n{desc}" if desc else ""
        label = f'"`**{sec.id} · {sec.title}**{desc_line}`"'
        nodes.append(f"    {nid}[{label}]")
        if prev:
            edges.append(f"    {prev} --> {nid}")
        prev = nid

    lines = [
        "%%{init: {'theme': 'dark', 'themeVariables': {"
        "'primaryColor': '#12121a', 'primaryTextColor': '#eaeaf0',"
        "'primaryBorderColor': '#00d4ff', 'lineColor': '#6c63ff',"
        "'fontFamily': 'Inter, sans-serif'}}}%%",
        "flowchart TD",
    ]
    lines += nodes
    lines += edges
    return "\n".join(lines)
