"""VisualizeKGStep — pipeline step that generates a KGWidget HTML explorer.

Reads a KG JSON file (produced by a ``normalize`` or ``graph`` step) and
generates an interactive standalone HTML page using the KGWidget component.

Config keys::

    kg_path:    str   Path to a kg.json file.  If omitted the step looks for
                      ``kg_path`` in a dependency's StepOutput.data.
    output:     str   Output filename (default: "kg.html").
    layout:     str   Cytoscape layout: dagre | dagre-lr | cose-bilkent | cose
                      (default: dagre).
    panel_mode: str   Initial panel state: open | closed  (default: open).
    max_nodes:  int   Maximum nodes to render  (default: 300).
    title:      str   Toolbar title (default: derived from kg_path).
    open:       bool  Open the HTML in the system browser after writing
                      (default: false — pipelines are headless).

Example pipeline YAML::

    - name: kg-view
      type: visualize-kg
      depends_on: [normalize]
      config:
        layout: cose-bilkent
        panel_mode: closed
        title: "Trip Planner KG"
        output: kg.html
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, Optional

from mas.lab.benchmark.pipelines.pipeline import PipelineStep, StepOutput
from mas.lab.benchmark.pipelines.executor import ExecutionContext

logger = logging.getLogger(__name__)


class VisualizeKGStep(PipelineStep):
    """Generate an interactive KGWidget HTML explorer from a kg.json file."""

    type = "visualize-kg"

    async def execute(self, ctx: ExecutionContext) -> StepOutput:
        config: Dict[str, Any] = self.config

        # ── Resolve kg.json path ────────────────────────────────────────────
        kg_path_str: Optional[str] = config.get("kg_path")
        kg_data: Optional[dict] = None

        if kg_path_str:
            kg_path = Path(kg_path_str).expanduser()
            if not kg_path.is_absolute():
                kg_path = ctx.output_dir / kg_path
            try:
                kg_data = json.loads(kg_path.read_text(encoding="utf-8"))
            except Exception as exc:
                logger.error("VisualizeKGStep: could not load %s: %s", kg_path, exc)
                return StepOutput(success=False, error=str(exc))

        if kg_data is None:
            # Look in dependency outputs
            for dep_name in self.depends_on:
                dep_out = ctx.step_outputs.get(dep_name)
                if not dep_out:
                    continue
                if dep_out.data and "kg_path" in dep_out.data:
                    try:
                        p = Path(dep_out.data["kg_path"])
                        kg_data = json.loads(p.read_text(encoding="utf-8"))
                        logger.info("VisualizeKGStep: loaded kg from dep '%s' → %s", dep_name, p)
                        break
                    except Exception as exc:
                        logger.warning("VisualizeKGStep: could not load dep kg: %s", exc)
                elif dep_out.data and "kg" in dep_out.data:
                    kg_data = dep_out.data["kg"]
                    logger.info("VisualizeKGStep: using inline kg data from dep '%s'", dep_name)
                    break

        if kg_data is None:
            msg = "VisualizeKGStep: no kg.json found — set config.kg_path or ensure a dependency produces kg_path"
            logger.error(msg)
            return StepOutput(success=False, error=msg)

        # ── Build HTML ──────────────────────────────────────────────────────
        layout     = config.get("layout",     "dagre")
        panel_mode = config.get("panel_mode", "open")
        max_nodes  = int(config.get("max_nodes", 300))
        title      = config.get("title",  "Knowledge Graph")
        output_fn  = config.get("output", "kg.html")
        do_open    = bool(config.get("open", False))

        try:
            from mas.lab.plots.kg_widget import build_standalone_html
        except ImportError as exc:
            msg = f"VisualizeKGStep: could not import kg_widget: {exc}"
            logger.error(msg)
            return StepOutput(success=False, error=msg)

        opts = {
            "panelMode": panel_mode,
            "layout":    layout,
            "maxNodes":  max_nodes,
            "title":     title,
        }
        html = build_standalone_html(kg_data, title=title, opts=opts)

        out_path = ctx.output_dir / output_fn
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(html, encoding="utf-8")
        logger.info("VisualizeKGStep: wrote %s", out_path)

        if do_open:
            import webbrowser
            webbrowser.open(out_path.as_uri())

        node_count = len(kg_data.get("nodes", []))
        edge_count = len(kg_data.get("edges", []))

        return StepOutput(
            success=True,
            data={
                "kg_html_path": str(out_path),
                "node_count":   node_count,
                "edge_count":   edge_count,
            },
            artifacts={output_fn: out_path},
        )
