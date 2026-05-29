"""Web server — FastAPI + WebSocket backend for the interactive tutorial."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Optional


def _normalize_output(text: str) -> str:
    """Strip ANSI escape codes and normalize whitespace for output comparison."""
    ansi = re.compile(r'\x1b(?:\[[0-9;]*[@-~]|\][^\x07]*\x07|[^[\\]])')
    clean = ansi.sub('', text)
    lines = [l.rstrip() for l in clean.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    return '\n'.join(lines)


def _compare_output(
    actual: str,
    reference: str | None,
    expected_output: str | None,
) -> str:
    """Return 'exact' | 'partial' | 'none' | 'no_ref'."""
    if not reference and not expected_output:
        return "no_ref"
    actual_norm = _normalize_output(actual)
    if reference is not None:
        ref_norm = _normalize_output(reference)
        if actual_norm == ref_norm:
            return "exact"
    if expected_output and expected_output.strip() in actual_norm:
        return "partial"
    return "none"

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, PlainTextResponse

from mas.lab.tutorial.article_renderer import generate_article_html
from mas.lab.tutorial.engine import StepResult, TutorialEngine
from mas.lab.tutorial.schema import Scenario
from mas.lab.tutorial.web_renderer import generate_index_html, render_step_html

_STATIC_DIR = Path(__file__).parent


def create_app(scenario_path: str, *, live_exec: bool = True, port: int = 8090):
    """Create and return the FastAPI app for a tutorial scenario."""
    scenario_file = Path(scenario_path).resolve()
    scenario = Scenario.from_yaml(scenario_file)
    engine = TutorialEngine(scenario, live_exec=live_exec, scenario_dir=scenario_file.parent)

    app = FastAPI(title=f"Tutorial: {scenario.title}")

    @app.on_event("shutdown")
    async def _on_shutdown():
        """Clean up the per-tutorial temp directory on server exit."""
        engine.close()

    @app.get("/", response_class=HTMLResponse)
    async def index():
        return generate_index_html(engine)

    @app.get("/article", response_class=HTMLResponse)
    async def article():
        """Static article mode — all steps pre-rendered as a scrollable report."""
        return generate_article_html(engine)

    @app.get("/static/notebook.min.js", response_class=PlainTextResponse)
    async def notebook_js():
        """Serve bundled notebookjs to avoid CDN/ORB blocking."""
        js_path = _STATIC_DIR / "notebook.min.js"
        return PlainTextResponse(
            js_path.read_text(encoding="utf-8"),
            media_type="application/javascript",
        )

    @app.get("/api/outline")
    async def outline():
        return engine.outline()

    @app.get("/api/state")
    async def state():
        return {
            "current": engine.state.current_index,
            "total": engine.state.total_steps,
            "paused": engine.state.paused,
            "progress_pct": engine.state.progress_pct,
        }

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket):
        await ws.accept()
        try:
            # Send initial state
            await _send_state(ws, engine)

            while True:
                data = await ws.receive_text()
                await _handle_command(ws, engine, data)
        except WebSocketDisconnect:
            pass

    async def _handle_command(ws: WebSocket, eng: TutorialEngine, cmd: str):
        """Handle a WebSocket command from the frontend."""
        if cmd == "next":
            result = eng.next()
            if result:
                await _send_step_result(ws, eng, result)
            else:
                await _send_state(ws, eng)

        elif cmd == "prev":
            eng.prev()
            await _execute_and_send_current(ws, eng)

        elif cmd == "skip":
            eng.skip()
            await _execute_and_send_current(ws, eng)

        elif cmd == "play":
            eng.resume()
            while eng.current_step() and not eng.state.paused:
                result = eng.next()
                if result:
                    await _send_step_result(ws, eng, result)
                await asyncio.sleep(1.5)

        elif cmd == "run_current":
            # Force re-execute current step (bypass cache, always live)
            current = eng.current_step()
            if current is None:
                await _send_state(ws, eng)
                return
            section, step_idx, step = current
            # Temporarily force online mode
            old_mode = eng.exec_mode
            old_live = eng.live_exec
            eng.exec_mode = "online"
            eng.live_exec = True
            result = eng._execute_step(section, step)
            eng.exec_mode = old_mode
            eng.live_exec = old_live
            await ws.send_json({
                "type": "step_result",
                "title": step.title or step.type.value,
                "section_title": section.title,
                "html": render_step_html(result),
                "step_type": step.type.value,
                "step_command": step.command or "",
                "cmd_output": result.output,
                "exec_mode": "online",
                "state": {
                    "current": eng.state.current_index,
                    "total": eng.state.total_steps,
                    "progress_pct": eng.state.progress_pct,
                    "paused": eng.state.paused,
                    "section_id": section.id,
                },
            })

        elif cmd.startswith("exec_stream:"):
            # Stream a command live: "exec_stream:{step_index}" or
            # "exec_stream:{step_index}:{command_override}"
            rest = cmd[len("exec_stream:"):]
            colon = rest.find(":")
            if colon == -1:
                step_idx_str, cmd_override = rest, None
            else:
                step_idx_str, cmd_override = rest[:colon], rest[colon + 1:] or None
            try:
                step_idx = int(step_idx_str)
            except ValueError:
                return
            await _stream_command_exec(ws, eng, step_idx, cmd_override)

        elif cmd.startswith("mode:"):
            # Switch execution mode: online / cached / offline
            mode = cmd.split(":", 1)[1]
            eng.exec_mode = mode
            if mode == "offline":
                eng.live_exec = False
            else:
                eng.live_exec = True
            # Re-render current step with new mode
            await _execute_and_send_current(ws, eng)

        elif cmd.startswith("goto:"):
            try:
                idx = int(cmd.split(":", 1)[1])
                eng.goto(idx)
                await _execute_and_send_current(ws, eng)
            except (ValueError, IndexError):
                pass

        elif cmd.startswith("section:"):
            section_id = cmd.split(":", 1)[1]
            try:
                eng.goto_section(section_id)
                await _execute_and_send_current(ws, eng)
            except ValueError:
                pass

        elif cmd.startswith("kg_viz:"):
            # Live KG query / filter from the UI filter panel.
            # Payload: FacetQuery-shaped JSON (JS TransformState subset).
            # Flow: FacetQuery → KGSource.stream(query) → plotter → viz_update
            await _handle_kg_viz(ws, eng, cmd[len("kg_viz:"):])

        elif cmd.startswith("trace_viz:"):
            # Live trajectory viz from events.jsonl — same pattern as kg_viz
            await _handle_trace_viz(ws, eng, cmd[len("trace_viz:"):])

    async def _handle_kg_viz(ws: WebSocket, eng: TutorialEngine, payload: str):
        """Handle a ``kg_viz:{json}`` WebSocket command from the UI filter panel.

        This is the **final stage of the live pipeline** — the browser executes
        the D3 rendering while the server runs the data-preparation stage:

        .. code-block:: text

            JS filter panel (FacetBrowser TransformState)
              → WebSocket "kg_viz:{json}"
              → FacetQuery.from_dict(json)
              → KGSource.stream(query)        ← same entry point as pipeline
              → build_trajectory_chart_data_from_kg()   [data-prep stage]
              → WebSocket response            → browser [render stage]

        Two response types:

        ``viz_update`` (first render or ``_has_chart`` absent/false)
            Full self-contained HTML — browser injects it as an
            ``<iframe srcdoc="...">`` in the ``kg-traj`` pane, loading D3.

        ``viz_data`` (subsequent filter changes, ``_has_chart: true`` in payload)
            JSON chart data only — browser calls
            ``iframe.contentWindow.postMessage({type: 'mas_chart_update', data})``
            which triggers ``masUpdateChart(data)`` inside the iframe.
            D3 is **not** reloaded from CDN; only the data changes.

        Payload fields (all optional, any subset of FacetQuery + meta)::

            {
              "session_id":  "...",
              "agent_ids":   ["orchestrator", "analyst"],
              "call_types":  ["LLMCall", "ToolCall"],
              "time_range":  [1716000000.0, 1716000010.0],
              "_has_chart":  true          // browser already has D3 loaded
            }
        """
        import json as _json
        try:
            raw = _json.loads(payload) if payload.strip() else {}
        except _json.JSONDecodeError:
            await ws.send_json({"type": "viz_error", "message": "invalid JSON payload"})
            return

        try:
            from mas.lab.plots.kg_adapter import FacetQuery, KGSource
            from mas.lab.plots.multilevel_trajectory import (
                build_trajectory_chart_data_from_kg,
                _fmt_d3_html,
            )
        except ImportError as exc:
            await ws.send_json({"type": "viz_error", "message": f"mas.lab.plots not available: {exc}"})
            return

        # _has_chart: browser signals it already has D3 loaded — send data only
        has_chart: bool = bool(raw.pop("_has_chart", False))

        query = FacetQuery.from_dict(raw) if raw else None

        # ── Find the most recent KG artifact ─────────────────────────────────
        kg_content: str | None = None
        kg_path: str = ""
        for result in reversed(eng.state.results):
            out_file = getattr(result.step, "output_file", None) or ""
            content  = getattr(result, "output_file_content", "") or ""
            if content and (out_file.endswith(".json") or "kg" in out_file.lower()):
                try:
                    probe = _json.loads(content)
                    if "nodes" in probe:
                        kg_content = content
                        kg_path = out_file
                        break
                except _json.JSONDecodeError:
                    pass

        if kg_content is None:
            current = eng.current_step()
            if current:
                _, _, step = current
                path = eng._resolve_output_file(step)
                if path and path.exists():
                    try:
                        text = path.read_text(encoding="utf-8")
                        probe = _json.loads(text)
                        if "nodes" in probe:
                            kg_content = text
                            kg_path = str(path)
                    except Exception:
                        pass

        if kg_content is None:
            await ws.send_json({
                "type": "viz_error",
                "message": "No KG artifact found. Run a step that produces kg.json first.",
            })
            return

        try:
            kg_dict = _json.loads(kg_content)
            source  = KGSource(kg_dict)

            # ── Data-preparation stage (runs on server) ───────────────────────
            # Consume stream — same interface as the pipeline step
            records: list = []
            events:  list = []
            for chunk in source.stream(query):
                records = chunk["records"]
                events  = chunk["events"]
                if chunk["done"]:
                    break

            # Extract available agents from the KG for the filter panel
            available_agents: list[str] = sorted({
                n.get("agentId") or n.get("agentName", "")
                for n in kg_dict.get("nodes", [])
                if (n.get("agentId") or n.get("agentName", "")) and n.get("node_type") == "AgentCall"
            } - {""})

            if not records:
                # Send a proper no-data HTML so the browser can display it in
                # the iframe (viz_update path, same as first render).
                no_data_html = (
                    "<html><body style='margin:0;background:#0d1117;display:flex;"
                    "align-items:center;justify-content:center;height:100vh;'"
                    "><p style='color:#64748b;font-family:sans-serif;font-size:.9rem'>"
                    "No records match the current filter.</p></body></html>"
                )
                await ws.send_json({
                    "type": "viz_update",
                    "pane_id": "kg-traj",
                    "html": no_data_html,
                    "record_count": 0,
                    "available_agents": available_agents,
                    "query": query.to_dict() if query else {},
                })
                return

            # build_trajectory_chart_data_from_kg() = server-side "data prep"
            chart_data = build_trajectory_chart_data_from_kg(source, query=query)

            # ── Send to browser (render stage runs in the iframe) ─────────────
            if has_chart:
                # Browser already has D3 loaded — send data JSON only.
                # Browser JS: iframe.contentWindow.postMessage(
                #   {type:'mas_chart_update', data: msg.data}, '*')
                await ws.send_json({
                    "type": "viz_data",
                    "pane_id": "kg-traj",
                    "data": chart_data,
                    "record_count": len(records),
                    "kg_path": kg_path,
                    "available_agents": available_agents,
                    "query": query.to_dict() if query else {},
                })
            else:
                # First render — send full self-contained HTML.
                # Browser injects <iframe srcdoc="..."> which loads D3 and
                # renders the chart.  Subsequent kg_viz calls should include
                # "_has_chart": true to use the lighter viz_data path.
                html = _fmt_d3_html(chart_data)
                await ws.send_json({
                    "type": "viz_update",
                    "pane_id": "kg-traj",
                    "html": html,
                    "record_count": len(records),
                    "kg_path": kg_path,
                    "available_agents": available_agents,
                    "query": query.to_dict() if query else {},
                })

        except Exception as exc:
            await ws.send_json({"type": "viz_error", "message": str(exc)})

    async def _stream_command_exec(
        ws: WebSocket, eng: TutorialEngine, step_idx: int, cmd_override: str | None
    ):
        """Run a command as an async subprocess, stream stdout chunks, then validate output."""
        import os as _os
        if step_idx < 0 or step_idx >= len(eng._flat):
            return
        _, _, step = eng._flat[step_idx]
        command = (cmd_override or step.command or "").strip()
        if not command:
            return
        output_lines: list[str] = []
        try:
            proc = await asyncio.create_subprocess_shell(
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                cwd=str(eng.working_dir),
                env={**_os.environ, **(eng.env or {})},
            )
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                decoded = line.decode("utf-8", errors="replace")
                output_lines.append(decoded)
                await ws.send_json({
                    "type": "cmd_chunk",
                    "step_index": step_idx,
                    "data": decoded,
                })
            exit_code = await proc.wait()
        except Exception as exc:
            error_line = f"[error] {exc}\n"
            output_lines.append(error_line)
            await ws.send_json({
                "type": "cmd_chunk",
                "step_index": step_idx,
                "data": error_line,
            })
            exit_code = 1
        actual_output = "".join(output_lines)
        reference = eng._read_cache(step.cache_key) if step.cache_key else None
        ref_match = _compare_output(actual_output, reference, step.expected_output)

        # ── Output-file artifact (live path) ────────────────────────────────
        # After a successful live run, resolve step.output_file and render it
        # as an HTML artifact panel sent alongside cmd_done.
        # The frontend replaces / appends the inline-artifact panel so the
        # visualization reflects the just-produced file rather than the
        # offline-seeded fixture.
        # Future: stream large files incrementally over WS (ws_artifact).
        artifact_html = ""
        if step.output_file and exit_code == step.expected_exit_code:
            try:
                path = eng._resolve_output_file(step)
                if path:
                    content = path.read_text(encoding="utf-8")
                    from mas.lab.tutorial.web_renderer import (
                        _infer_artifact_type,
                        _render_file_pane_inner,
                        _render_file_tab_btn,
                        _viz_tabs_for_type,
                    )
                    art_type = step.output_file_type or _infer_artifact_type(step.output_file)
                    filename = step.output_file.split("/")[-1]
                    view = "file-0"
                    pane_id = f"vterm-out-{step_idx}-{view}"
                    output_id = f"vterm-out-{step_idx}"
                    vtabs = _viz_tabs_for_type(art_type)
                    tab_html = _render_file_tab_btn(filename, pane_id, output_id, view, vtabs)
                    inner = _render_file_pane_inner(pane_id, content, art_type, viz_config=step.viz)
                    # Wrap in vterm-live-file marker containing a <template> for
                    # the split-button tab so the JS can inject it without
                    # eval-ing any HTML strings.
                    artifact_html = (
                        f'<div class="vterm-live-file" data-view="{view}"'
                        f' data-pane-id="{pane_id}">'
                        f'<template class="vterm-live-tab">{tab_html}</template>'
                        + inner
                        + "</div>"
                    )
            except Exception:
                pass

        await ws.send_json({
            "type": "cmd_done",
            "step_index": step_idx,
            "exit_code": exit_code,
            "reference_match": ref_match,
            "artifact_html": artifact_html,
        })

    async def _execute_and_send_current(ws: WebSocket, eng: TutorialEngine):
        """Execute the current step and send the result without advancing."""
        current = eng.current_step()
        if current is None:
            await _send_state(ws, eng)
            return
        section, step_idx, step = current
        result = eng._execute_step(section, step)
        await ws.send_json({
            "type": "step_result",
            "title": step.title or step.type.value,
            "section_title": section.title,
            "html": render_step_html(result),
            "step_type": step.type.value,
            "step_command": step.command or "",
            "cmd_output": result.output,
            "exec_mode": eng.exec_mode,
            "state": {
                "current": eng.state.current_index,
                "total": eng.state.total_steps,
                "progress_pct": eng.state.progress_pct,
                "paused": eng.state.paused,
                "section_id": section.id,
            },
        })

    async def _send_state(ws: WebSocket, eng: TutorialEngine):
        current = eng.current_step()
        section_id = current[0].id if current else ""
        await ws.send_json({
            "type": "state",
            "current": eng.state.current_index,
            "total": eng.state.total_steps,
            "progress_pct": eng.state.progress_pct,
            "paused": eng.state.paused,
            "section_id": section_id,
        })

    async def _send_step_result(ws: WebSocket, eng: TutorialEngine, result: StepResult):
        current = eng.current_step()
        section_title = current[0].title if current else ""
        section_id = current[0].id if current else result.section_id
        await ws.send_json({
            "type": "step_result",
            "title": result.step.title or result.step.type.value,
            "section_title": section_title,
            "html": render_step_html(result),
            "step_type": result.step.type.value,
            "step_command": result.step.command or "",
            "cmd_output": result.output,
            "exec_mode": eng.exec_mode,
            "state": {
                "current": eng.state.current_index,
                "total": eng.state.total_steps,
                "progress_pct": eng.state.progress_pct,
                "paused": eng.state.paused,
                "section_id": section_id,
            },
        })
        # Auto-trigger KG viz if the step produced a kg.json artifact
        await _maybe_auto_kg_viz(ws, eng, result)

    async def _maybe_auto_kg_viz(ws: WebSocket, eng: TutorialEngine, result: StepResult):
        """If *result* produced a KG artifact, automatically send an initial viz_update.

        This lets the trajectory panel appear immediately after a normalize/dump
        step without the user needing to open the filter panel manually.
        """
        import json as _j
        out_file = getattr(result.step, "output_file", None) or ""
        content  = getattr(result, "output_file_content", "") or ""
        if not content:
            return
        if not (out_file.endswith(".json") or "kg" in out_file.lower()):
            return
        try:
            probe = _j.loads(content)
            if "nodes" not in probe:
                return
        except Exception:
            return
        # Trigger with empty FacetQuery (full KG, no filter, first render)
        await _handle_kg_viz(ws, eng, "{}")

    async def _handle_trace_viz(ws: WebSocket, eng: TutorialEngine, payload: str):
        """Handle a ``trace_viz:{json}`` WebSocket command.

        Same pattern as :func:`_handle_kg_viz` but for ``events.jsonl`` /
        ``normalized_trace.jsonl`` artifacts instead of ``kg.json``.

        Payload keys (all optional):

        .. code-block:: json

            {"title": "My Trace", "_has_chart": true}
        """
        import json as _j
        try:
            raw = _j.loads(payload) if payload.strip() else {}
        except _j.JSONDecodeError:
            await ws.send_json({"type": "viz_error", "message": "invalid JSON payload"})
            return

        try:
            from mas.lab.plots.multilevel_trajectory import (
                build_trajectory_chart_data,
                _fmt_d3_html,
            )
            from mas.lab.plots.trajectory import load_trace
        except ImportError as exc:
            await ws.send_json({"type": "viz_error", "message": f"mas.lab.plots not available: {exc}"})
            return

        has_chart: bool = bool(raw.pop("_has_chart", False))
        title: str = raw.pop("title", "MAS Multilevel Trajectory")

        # Find the most recent events.jsonl / normalized_trace.jsonl artifact
        trace_content: str | None = None
        _trace_exts = (".jsonl", ".ndjson")
        _trace_names = ("events", "trace", "normalized")
        for result in reversed(eng.state.results):
            out_file = getattr(result.step, "output_file", None) or ""
            content  = getattr(result, "output_file_content", "") or ""
            if not content:
                continue
            fname = out_file.lower()
            if any(fname.endswith(ext) for ext in _trace_exts) or any(k in fname for k in _trace_names):
                trace_content = content
                break

        if trace_content is None:
            await ws.send_json({
                "type": "viz_error",
                "message": "No events.jsonl / trace artifact found. Run a step that produces one first.",
            })
            return

        try:
            events = load_trace(trace_content.splitlines())
            chart_data = build_trajectory_chart_data(events, title=title)
            if not chart_data:
                await ws.send_json({
                    "type": "viz_error",
                    "message": "Trace produced no renderable records.",
                })
                return

            if has_chart:
                await ws.send_json({
                    "type": "viz_data",
                    "pane_id": "trace-traj",
                    "data": chart_data,
                })
            else:
                html = _fmt_d3_html(chart_data)
                await ws.send_json({
                    "type": "viz_update",
                    "pane_id": "trace-traj",
                    "html": html,
                })
        except Exception as exc:
            await ws.send_json({"type": "viz_error", "message": str(exc)})

    return app


def serve(scenario_path: str, *, host: str = "127.0.0.1", port: int = 8090, live_exec: bool = True, dev: bool = False):
    """Launch the tutorial web server.

    Args:
        dev: Enable auto-reload on source file changes (watches tutorial component src).
    """
    import uvicorn

    if dev:
        # Use uvicorn's reload with a factory — it reimports on every change
        import os
        os.environ["_TUTORIAL_SCENARIO"] = str(Path(scenario_path).resolve())
        os.environ["_TUTORIAL_LIVE_EXEC"] = "1" if live_exec else "0"
        os.environ["_TUTORIAL_PORT"] = str(port)

        src_dir = str(Path(__file__).parent)
        print(f"\n  Tutorial DEV server at http://{host}:{port}")
        print(f"  Watching: {src_dir}\n")
        uvicorn.run(
            "mas.lab.tutorial.web_server:_dev_app_factory",
            factory=True,
            host=host,
            port=port,
            log_level="info",
            reload=True,
            reload_dirs=[src_dir],
        )
    else:
        app = create_app(scenario_path, live_exec=live_exec, port=port)
        print(f"\n  Tutorial server running at http://{host}:{port}\n")
        uvicorn.run(app, host=host, port=port, log_level="warning")


def _dev_app_factory():
    """Factory function for uvicorn reload mode."""
    import os
    scenario_path = os.environ["_TUTORIAL_SCENARIO"]
    live_exec = os.environ.get("_TUTORIAL_LIVE_EXEC", "1") == "1"
    port = int(os.environ.get("_TUTORIAL_PORT", "8090"))
    return create_app(scenario_path, live_exec=live_exec, port=port)
