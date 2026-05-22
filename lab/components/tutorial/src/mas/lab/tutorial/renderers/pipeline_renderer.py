"""Pipeline YAML renderer — converts a Pipeline spec to a Mermaid flowchart."""
from __future__ import annotations

import re
from typing import Any


def _escape_id(name: str) -> str:
    """Produce a Mermaid-safe node ID from a step name."""
    return re.sub(r"[^a-zA-Z0-9_]", "_", name)


def render(content: str, data: Any = None) -> str:
    """Parse a Pipeline YAML and render as a Mermaid LR flowchart.

    The renderer uses PyYAML (already a project dependency) to parse the YAML
    then builds ``flowchart LR`` edges from ``depends_on`` relationships.
    """
    try:
        import yaml  # type: ignore[import-untyped]
        spec = yaml.safe_load(content)
    except Exception as exc:
        return (
            '<div class="artifact-viewer artifact-pipeline">'
            f'<pre class="artifact-text">Failed to parse pipeline YAML: {exc}</pre>'
            "</div>"
        )

    # Support both top-level steps and nested spec.steps
    steps_raw: list = []
    if isinstance(spec, dict):
        steps_raw = (
            spec.get("steps")
            or spec.get("spec", {}).get("steps", [])
            or []
        )

    if not steps_raw:
        safe_content = content.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return (
            '<div class="artifact-viewer artifact-pipeline">'
            f'<pre class="artifact-text">{safe_content}</pre>'
            "</div>"
        )

    # Build node labels and edge list
    nodes: dict[str, str] = {}      # id → display label
    edges: list[tuple[str, str]] = []

    for step in steps_raw:
        if not isinstance(step, dict):
            continue
        name = step.get("name") or step.get("id", "?")
        kind = step.get("kind") or step.get("type") or step.get("uses", "")
        # Shorten kind for display
        label = name
        if kind:
            short_kind = kind.split(".")[-1].split("/")[-1]
            label = f"{name}\\n({short_kind})"
        node_id = _escape_id(name)
        nodes[node_id] = label
        for dep in step.get("depends_on", []):
            dep_id = _escape_id(dep)
            edges.append((dep_id, node_id))

    lines = ["flowchart LR"]
    for nid, label in nodes.items():
        lines.append(f'    {nid}["{label}"]')
    for src, dst in edges:
        lines.append(f"    {src} --> {dst}")

    mermaid_src = "\n".join(lines)

    return (
        '<div class="artifact-viewer artifact-pipeline">'
        f'<div class="mermaid">{mermaid_src}</div>'
        "<script>"
        "if(window.mermaid){"
        "mermaid.run({nodes: document.querySelectorAll('.artifact-pipeline .mermaid')});"
        "}"
        "</script>"
        "</div>"
    )
