"""Visualization plugin registry for tutorial artifact rendering.

Each artifact type can register multiple *viz plugins* — named renderers shown
as tabs in the artifact viewer.  Types can inherit parent-type plugins so that
e.g. ``kg`` (a JSON document) automatically gets the plain-JSON viz in addition
to its own graph and summary vizzes.

Usage::

    from mas.lab.tutorial.renderers.viz_registry import render_viz_panel, register

    # register a custom viz
    register(["mytype"], "my-view", "My View", my_render_fn)

    # render with tabs
    html = render_viz_panel("kg", content, data, viz_config)

YAML viz config (on artifact or command steps)::

    viz:
      default: graph         # first tab to show
      allow: [graph, json]   # whitelist (empty = all)
      deny: []               # blacklist
      params:
        graph:
          max_nodes: 80
      filters:               # named pre-computed sub-views
        - name: "Agent calls only"
          expr: '.nodes[] | select(.node_type == \"AgentCall\")'
          viz: json          # render filtered result with this viz
"""

from __future__ import annotations

from typing import Any, Callable, NamedTuple, Optional


class VizPlugin(NamedTuple):
    """A single named renderer for an artifact type."""

    name: str           # identifier used in YAML allow/deny/default
    label: str          # human-readable tab label
    render: Callable    # fn(content: str, data: Any, params: dict) -> str


# type → ordered list of VizPlugin
_REGISTRY: dict[str, list[VizPlugin]] = {}

# child_type → parent_types (for inheritance)
_INHERIT: dict[str, list[str]] = {
    "kg":         ["json"],
    "otel":       ["jsonl"],
    "events":     ["jsonl"],
    "html-embed": [],
    "svg":        [],
    "pipeline":   [],
    "ipynb":      [],
    "table":      [],
    "csv":        ["table"],
    "dataframe":  ["table"],
    "text":       [],
}


def register(
    types: "list[str] | str",
    name: str,
    label: str,
    render_fn: Callable,
) -> None:
    """Register *render_fn* as viz *name* for one or more artifact types."""
    if isinstance(types, str):
        types = [types]
    for t in types:
        if t not in _REGISTRY:
            _REGISTRY[t] = []
        # Avoid duplicating the same name
        if not any(v.name == name for v in _REGISTRY[t]):
            _REGISTRY[t].append(VizPlugin(name, label, render_fn))


def get_vizzes(
    artifact_type: str,
    allow: Optional[list[str]] = None,
    deny: Optional[list[str]] = None,
) -> list[VizPlugin]:
    """Return ordered viz plugins for *artifact_type*, applying allow/deny."""
    candidates: list[VizPlugin] = []
    seen: set[str] = set()

    def _collect(t: str) -> None:
        for viz in _REGISTRY.get(t, []):
            if viz.name not in seen:
                candidates.append(viz)
                seen.add(viz.name)
        for parent in _INHERIT.get(t, []):
            _collect(parent)

    _collect(artifact_type)

    if allow:
        # Preserve the order of the allow list
        by_name = {v.name: v for v in candidates}
        candidates = [by_name[n] for n in allow if n in by_name]
    if deny:
        candidates = [v for v in candidates if v.name not in deny]

    return candidates


def render_viz_panel(
    artifact_type: str,
    content: str,
    data: Any,
    viz_config: Any = None,   # VizConfig | None
) -> str:
    """Render *content* as a tabbed viz panel (or single view if only one viz).

    *viz_config* is a ``VizConfig`` instance or None (use registered defaults).
    """
    allow = list(viz_config.allow) if viz_config and viz_config.allow else None
    deny = list(viz_config.deny) if viz_config and viz_config.deny else None
    default = (viz_config.default or "") if viz_config else ""
    per_viz_params = dict(viz_config.params) if viz_config and viz_config.params else {}
    filters = list(viz_config.filters) if viz_config and viz_config.filters else []

    vizzes = get_vizzes(artifact_type, allow, deny)

    if not vizzes:
        safe = content.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return f'<div class="artifact-viewer"><pre class="artifact-text">{safe}</pre></div>'

    # Evaluate named filters server-side (jq-style subset: only Python eval for now)
    filter_tabs: list[VizPlugin] = []
    for f in filters:
        if f.content:
            # Pre-computed content provided directly in YAML
            filt_content = f.content
        elif f.expr and artifact_type in ("json", "kg"):
            filt_content = _apply_json_expr(content, f.expr)
        else:
            filt_content = content
        filt_viz_name = f.viz or "json"
        filt_vizzes = get_vizzes(filt_viz_name or artifact_type)
        filt_render = filt_vizzes[0].render if filt_vizzes else _render_text
        filter_tabs.append(VizPlugin(
            name=f"filter:{f.name}",
            label=f"🔍 {f.name}",
            render=lambda c, d, p, _fc=filt_content, _fr=filt_render: _fr(_fc, d, p),
        ))

    all_vizzes = vizzes + filter_tabs

    if len(all_vizzes) == 1:
        v = all_vizzes[0]
        return v.render(content, data, per_viz_params.get(v.name, {}))

    default_name = default or all_vizzes[0].name
    # Normalise: if default not found, fall back to first
    if not any(v.name == default_name for v in all_vizzes):
        default_name = all_vizzes[0].name

    tab_buttons: list[str] = []
    tab_panes: list[str] = []

    for v in all_vizzes:
        is_active = v.name == default_name
        active_cls = " viz-tab-active" if is_active else ""
        hidden = "" if is_active else ' style="display:none"'
        safe_name = v.name.replace(":", "-")

        tab_buttons.append(
            f'<button class="viz-tab{active_cls}" '
            f'data-target="{safe_name}" '
            f'onclick="vizTab(this)">{v.label}</button>'
        )
        rendered = v.render(content, data, per_viz_params.get(v.name, {}))
        tab_panes.append(
            f'<div class="viz-pane{active_cls}" data-viz="{safe_name}"{hidden}>'
            f'{rendered}'
            f'</div>'
        )

    return (
        '<div class="viz-panel">'
        f'<div class="viz-tab-bar">{"".join(tab_buttons)}</div>'
        f'{"".join(tab_panes)}'
        '</div>'
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _render_text(content: str, data: Any = None, params: dict = {}) -> str:
    safe = content.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return f'<div class="artifact-viewer"><pre class="artifact-text">{safe}</pre></div>'


def _apply_json_expr(content: str, expr: str) -> str:
    """Apply a simple Python-based JSON filter expression.

    Supports a limited subset inspired by jq:
      - ``.key``            → extract a top-level key
      - ``.key[]``          → iterate an array key
      - ``select(...)``     → not supported (returns unchanged)

    For complex filtering, pre-compute results in YAML ``filters[].content``.
    """
    import json as _json
    try:
        data = _json.loads(content)
    except Exception:
        return content

    expr = expr.strip()
    if expr == ".":
        return _json.dumps(data, indent=2, ensure_ascii=False)

    # Simple .key accessor
    if expr.startswith(".") and "[]" not in expr and "|" not in expr:
        key = expr[1:]
        val = data.get(key, data) if isinstance(data, dict) else data
        return _json.dumps(val, indent=2, ensure_ascii=False)

    # .key[] — iterate
    if expr.startswith(".") and expr.endswith("[]"):
        key = expr[1:-2]
        val = data.get(key, []) if isinstance(data, dict) else []
        if isinstance(val, list):
            return "\n".join(_json.dumps(item, ensure_ascii=False) for item in val)

    return content
