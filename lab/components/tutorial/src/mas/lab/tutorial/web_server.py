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
                    from mas.lab.tutorial.web_renderer import _infer_artifact_type
                    from mas.lab.tutorial.renderers import render_artifact
                    art_type = step.output_file_type or _infer_artifact_type(step.output_file)
                    label = step.output_file.split("/")[-1]
                    if step.viz and step.viz.label:
                        label = step.viz.label
                    inner = render_artifact(art_type, content, None, viz_config=step.viz)
                    artifact_html = (
                        f'<details class="inline-artifact output-file-artifact" id="output-file-{step_idx}" open>'
                        f'<summary>\U0001f4c4 {label}</summary>'
                        f'<div class="inline-artifact-body">{inner}</div>'
                        f'</details>'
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
