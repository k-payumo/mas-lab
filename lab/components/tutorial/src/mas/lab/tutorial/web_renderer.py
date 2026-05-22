"""Web renderer — Outshift-branded interactive tutorial frontend.

Design inspired by:
- ccunpacked.dev (numbered sections, interactive flow, progressive reveal)
- Outshift brand (dark bg, cyan accent, clean typography, geometric accents)
- Duolingo/Flutter (spring animations, celebration, progressive engagement)

Animations use CSS @keyframes + transitions. Lottie support via step type.
"""

from __future__ import annotations

from mas.lab.tutorial.engine import StepResult, TutorialEngine
from mas.lab.tutorial.schema import StepType


# ---------------------------------------------------------------------------
# HTML Templates (inlined for zero external dependencies)
# ---------------------------------------------------------------------------

_CSS = """
:root {
    --bg: #1a1a2e; --surface: #16213e; --surface2: #0f3460;
    --text: #e8e8e8; --text-dim: #8888aa; --accent: #00d4ff;
    --green: #4caf50; --yellow: #ff9800; --red: #f44336;
    --magenta: #e040fb; --mono: 'JetBrains Mono', 'Fira Code', monospace;
    --visited: #2d5a3d;
}
* { box-sizing: border-box; margin: 0; padding: 0; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
       background: var(--bg); color: var(--text); height: 100vh; display: flex; }

/* Sidebar */
.sidebar { width: 300px; background: var(--surface); border-right: 1px solid var(--surface2);
           display: flex; flex-direction: column; flex-shrink: 0; }
.sidebar-scroll { flex: 1; overflow-y: auto; padding: 0.8rem 0; }
.sidebar-header { padding: 0.8rem 1rem 0.5rem; border-bottom: 1px solid var(--surface2); margin-bottom: 0.5rem; }
.sidebar-header h2 { font-size: 0.75rem; color: var(--accent); text-transform: uppercase;
                     letter-spacing: 0.05em; }

/* Nav sections */
.nav-section { margin-bottom: 0.3rem; }
.nav-section-header { padding: 0.35rem 1rem; cursor: pointer; font-size: 0.8rem;
                      font-weight: 700; color: var(--text); display: flex; align-items: center; gap: 0.4rem; }
.nav-section-header:hover { background: var(--surface2); }
.nav-section-header .sec-num { color: var(--accent); font-size: 0.7rem; min-width: 1.2rem; }
.nav-section-header.visited .sec-num { color: var(--green); }
.nav-section-header.active { color: var(--accent); }

/* Nav steps (sub-items) */
.nav-step { padding: 0.2rem 1rem 0.2rem 2.2rem; cursor: pointer; font-size: 0.73rem;
            color: var(--text-dim); display: flex; align-items: center; gap: 0.4rem;
            border-left: 2px solid transparent; margin-left: 1rem; }
.nav-step:hover { background: var(--surface2); color: var(--text); }
.nav-step.active { border-left-color: var(--accent); color: var(--accent); background: var(--surface2); }
.nav-step.visited { color: var(--green); }
.nav-step .step-icon { font-size: 0.65rem; opacity: 0.7; }

/* Progress bar in sidebar */
.sidebar-progress { padding: 0.5rem 1rem; border-top: 1px solid var(--surface2); }
.sidebar-progress .bar { height: 3px; background: var(--surface2); border-radius: 2px; }
.sidebar-progress .bar .fill { height: 100%; background: var(--accent); border-radius: 2px;
                                transition: width 0.3s; }
.sidebar-progress .label { font-size: 0.65rem; color: var(--text-dim); margin-top: 0.2rem; text-align: center; }

/* Controls at bottom of sidebar */
.sidebar-controls { padding: 0.6rem 1rem; border-top: 1px solid var(--surface2);
                    display: flex; align-items: center; justify-content: center; gap: 0.5rem; }
.sidebar-controls button { background: var(--surface2); border: 1px solid var(--surface2);
                           color: var(--text); width: 2rem; height: 2rem; border-radius: 4px;
                           cursor: pointer; font-size: 0.9rem; display: flex;
                           align-items: center; justify-content: center; }
.sidebar-controls button:hover { border-color: var(--accent); color: var(--accent); }

/* Main content */
.main { flex: 1; display: flex; flex-direction: column; overflow: hidden; }

/* Title bar (always visible) */
.title-bar { background: linear-gradient(135deg, var(--surface), var(--surface2));
             padding: 1rem 2.5rem; border-bottom: 1px solid var(--surface2);
             display: flex; align-items: center; gap: 1.5rem; }
.title-bar h1 { font-size: 1.3rem; color: var(--text); font-weight: 700; }
.title-bar .tag { font-size: 0.65rem; background: var(--accent); color: var(--bg);
                  padding: 0.1rem 0.5rem; border-radius: 3px; font-weight: 600; }

/* Content area */
.content { flex: 1; overflow-y: auto; padding: 2rem 3rem; }
.content .section-label { color: var(--accent); font-size: 0.8rem;
                          text-transform: uppercase; margin-bottom: 0.3rem; letter-spacing: 0.03em; }
.content .step-title { font-size: 1.4rem; margin-bottom: 1rem; font-weight: 600; }

/* Step cards */
.step-card { background: var(--surface); border-radius: 8px; padding: 1.5rem;
             margin-bottom: 1.5rem; border: 1px solid var(--surface2); }
.step-card .badge { display: inline-block; padding: 0.15rem 0.5rem; border-radius: 4px;
                    font-size: 0.7rem; font-weight: 600; text-transform: uppercase; margin-bottom: 0.5rem; }
.badge-narrative { background: #1e3a5f; color: #5fa8ff; }
.badge-slide { background: #3a1e5f; color: #bf7fff; }
.badge-command { background: #1e3f2a; color: #4caf50; }
.badge-artifact { background: #3f3a1e; color: #ff9800; }
.badge-code { background: #1e3f3f; color: #00bcd4; }

/* Terminal block */
.terminal { background: #0d1117; border-radius: 6px; padding: 1rem; margin-top: 0.5rem;
            font-family: var(--mono); font-size: 0.82rem; line-height: 1.5;
            overflow-x: auto; white-space: pre-wrap; color: #c9d1d9; max-height: 400px; overflow-y: auto; }
.terminal .prompt { color: var(--green); }
.terminal .cached { color: var(--text-dim); font-style: italic; }

/* Artifact viewer */
.artifact-viewer { background: #0d1117; border-radius: 6px; padding: 1rem; margin-top: 0.5rem;
                   max-height: 500px; overflow: auto; }
.artifact-viewer pre { font-family: var(--mono); font-size: 0.8rem; color: #c9d1d9; }

/* Slide */
.slide-frame { background: linear-gradient(135deg, var(--surface2), var(--surface));
               border-radius: 8px; padding: 2rem 3rem; margin-top: 0.5rem;
               border: 1px solid var(--accent); min-height: 200px; }
.slide-frame h2 { color: var(--accent); margin-bottom: 1rem; }

/* Markdown content */
.markdown { line-height: 1.7; }
.markdown p { margin-bottom: 0.8rem; }
.markdown code { background: var(--surface2); padding: 0.15rem 0.4rem; border-radius: 3px;
                 font-family: var(--mono); font-size: 0.85em; }
.markdown pre { background: #0d1117; padding: 1rem; border-radius: 6px; overflow-x: auto; }
.markdown pre code { background: none; padding: 0; }
.markdown ul, .markdown ol { padding-left: 1.5rem; margin-bottom: 0.8rem; }
.markdown h1 { margin: 0 0 0.8rem; color: var(--accent); font-size: 1.6rem; }
.markdown h2 { margin: 1.5rem 0 0.5rem; color: var(--accent); }
.markdown h3 { margin: 1rem 0 0.3rem; }

/* Welcome screen */
.welcome { display: flex; flex-direction: column; align-items: center; justify-content: center;
           height: 100%; text-align: center; padding: 3rem; }
.welcome h1 { font-size: 2.2rem; margin-bottom: 0.5rem; }
.welcome .desc { color: var(--text-dim); margin-bottom: 2rem; max-width: 500px; line-height: 1.6; }
.welcome .meta { font-size: 0.8rem; color: var(--text-dim); }
.welcome .start-btn { margin-top: 2rem; background: var(--accent); color: var(--bg);
                      border: none; padding: 0.7rem 2rem; border-radius: 6px;
                      font-size: 1rem; font-weight: 600; cursor: pointer; }
.welcome .start-btn:hover { opacity: 0.9; }

/* KG summary bar */
.kg-summary { background: var(--surface); border-radius: 6px; padding: 0.6rem 0.8rem;
              margin-bottom: 0.5rem; border: 1px solid var(--surface2); }
.kg-row { display: flex; align-items: center; gap: 0.5rem; margin-bottom: 0.25rem; }
.kg-label { font-size: 0.75rem; color: var(--text-dim); min-width: 90px; }
.kg-badge { font-size: 0.7rem; padding: 0.1rem 0.4rem; border-radius: 3px; color: #fff; }

/* OTel spans */
.otel-summary { font-size: 0.75rem; color: var(--text-dim); margin-bottom: 0.5rem; }
.otel-spans { display: flex; flex-wrap: wrap; gap: 0.4rem; }
.otel-span-card { background: var(--surface); border: 1px solid var(--surface2);
                  border-radius: 5px; padding: 0.35rem 0.6rem; min-width: 160px; }
.otel-span-name { font-size: 0.78rem; font-weight: 600; color: var(--accent); word-break: break-all; }
.otel-span-meta { font-size: 0.68rem; color: var(--text-dim); margin-top: 0.2rem;
                  display: flex; gap: 0.5rem; }

/* JSONL viewer */
.jsonl-summary { font-size: 0.75rem; color: var(--text-dim); margin-bottom: 0.5rem; }
.jsonl-entry { background: var(--surface); border: 1px solid var(--surface2);
               border-radius: 4px; margin-bottom: 0.3rem; }
.jsonl-entry summary { padding: 0.3rem 0.6rem; cursor: pointer; font-size: 0.78rem;
                       color: var(--text-dim); list-style: none; }
.jsonl-entry summary:hover { color: var(--text); }
.jsonl-entry pre { margin: 0; max-height: 200px; overflow: auto;
                   padding: 0.5rem 0.8rem; font-size: 0.75rem; }
.jsonl-more { font-size: 0.72rem; color: var(--text-dim); padding: 0.3rem 0; }

/* Table */
.table-wrap { overflow-x: auto; }
.data-table { border-collapse: collapse; width: 100%; font-size: 0.8rem; }
.data-table th, .data-table td { padding: 0.4rem 0.7rem; text-align: left;
                                   border-bottom: 1px solid var(--surface2); }
.data-table th { background: var(--surface2); color: var(--accent); font-weight: 600; }
.data-table tr:hover td { background: var(--surface2); }

/* HTML iframe embed */
.html-iframe { width: 100%; height: 500px; border: none; border-radius: 6px; }

/* Pipeline Mermaid */
.artifact-pipeline .mermaid { text-align: center; padding: 0.5rem; }
"""

_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>{css}</style>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/highlight.js@11.9.0/styles/github-dark.min.css">
<script src="https://cdn.jsdelivr.net/npm/marked/marked.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/highlight.js@11.9.0/lib/highlight.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>
<script>if(window.mermaid) mermaid.initialize({{startOnLoad: false, theme: 'dark'}});</script>
</head>
<body>
<div class="sidebar">
  <div class="sidebar-header">
    <h2>{scenario_name}</h2>
  </div>
  <div class="sidebar-scroll" id="outline">{outline_html}</div>
  <div class="sidebar-progress">
    <div class="bar"><div class="fill" id="progress-fill" style="width:0%"></div></div>
    <div class="label" id="progress-text">0 / {total_steps}</div>
  </div>
  <div class="sidebar-controls">
    <button onclick="send('prev')" title="Previous (←)">◀</button>
    <button onclick="send('play')" id="btn-play" title="Play (p)">▶</button>
    <button onclick="send('next')" title="Next (→)">▶▶</button>
    <button onclick="send('skip')" title="Skip (s)">⏭</button>
  </div>
</div>
<div class="main">
  <div class="title-bar">
    <h1>{title}</h1>
    <span class="tag">{duration} min</span>
  </div>
  <div class="content" id="content">
    <div class="welcome" id="welcome">
      <h1>{title}</h1>
      <div class="desc">{description}</div>
      <div class="meta">{total_steps} steps &middot; ~{duration} min</div>
      <button class="start-btn" onclick="send('next')">Start Tutorial →</button>
    </div>
  </div>
</div>
<script>
let ws;
let currentIndex = -1;
const visited = new Set();

function connect() {{
  ws = new WebSocket(`ws://${{location.host}}/ws`);
  ws.onmessage = (e) => {{
    const msg = JSON.parse(e.data);
    if (msg.type === 'state') updateState(msg);
    else if (msg.type === 'step_result') renderStep(msg);
  }};
  ws.onclose = () => setTimeout(connect, 1000);
}}
function send(action) {{ if (ws && ws.readyState === 1) ws.send(action); }}

function updateState(msg) {{
  currentIndex = msg.current;
  document.getElementById('progress-text').textContent = `${{msg.current + 1}} / ${{msg.total}}`;
  document.getElementById('progress-fill').style.width = msg.progress_pct + '%';
  highlightOutline(msg.current, msg.section_id);
}}

function highlightOutline(idx, sectionId) {{
  // Mark visited
  for (let i = 0; i < idx; i++) visited.add(i);
  // Update step items
  document.querySelectorAll('.nav-step').forEach(el => {{
    const stepIdx = parseInt(el.dataset.index);
    el.classList.remove('active', 'visited');
    if (stepIdx === idx) el.classList.add('active');
    else if (visited.has(stepIdx)) el.classList.add('visited');
  }});
  // Update section headers
  document.querySelectorAll('.nav-section-header').forEach(el => {{
    const secStart = parseInt(el.dataset.start);
    const secEnd = parseInt(el.dataset.end);
    el.classList.remove('active', 'visited');
    if (idx >= secStart && idx <= secEnd) el.classList.add('active');
    else if (visited.has(secEnd)) el.classList.add('visited');
  }});
  // Scroll active into view
  const active = document.querySelector('.nav-step.active');
  if (active) active.scrollIntoView({{ block: 'nearest', behavior: 'smooth' }});
}}

function renderStep(msg) {{
  // Hide welcome screen
  const welcome = document.getElementById('welcome');
  if (welcome) welcome.style.display = 'none';
  // Show step content
  const content = document.getElementById('content');
  content.innerHTML = `<div class="section-label">${{msg.section_title || ''}}</div>
    <div class="step-title">${{msg.title || ''}}</div>
    <div id="step-body">${{msg.html}}</div>`;
  // Run any inline scripts (for marked.js rendering)
  content.querySelectorAll('script').forEach(s => {{
    const ns = document.createElement('script');
    ns.textContent = s.textContent;
    s.replaceWith(ns);
  }});
  updateState(msg.state);
}}

connect();
// Keyboard shortcuts
document.addEventListener('keydown', (e) => {{
  if (e.key === 'ArrowRight' || e.key === ' ') {{ e.preventDefault(); send('next'); }}
  else if (e.key === 'ArrowLeft') {{ e.preventDefault(); send('prev'); }}
  else if (e.key === 'p') send('play');
  else if (e.key === 's') send('skip');
}});
</script>
</body>
</html>"""


_STEP_ICONS = {
    "narrative": "📝",
    "slide": "🎞",
    "command": "⚡",
    "artifact": "📊",
    "code": "💻",
    "quiz": "❓",
    "checkpoint": "⏸",
}


def build_outline_html(engine: TutorialEngine) -> str:
    """Build sidebar navigation HTML with full section + step outline."""
    parts = []
    for sec in engine.outline():
        end_idx = sec["start_index"] + sec["step_count"] - 1
        parts.append(
            f'<div class="nav-section">'
            f'<div class="nav-section-header" data-start="{sec["start_index"]}" '
            f'data-end="{end_idx}" onclick="send(\'section:{sec["id"]}\')">'
            f'<span class="sec-num">§{sec["id"]}</span> {sec["title"]}</div>'
        )
        for step in sec["steps"]:
            icon = _STEP_ICONS.get(step["type"], "•")
            parts.append(
                f'<div class="nav-step" data-index="{step["index"]}" '
                f'onclick="send(\'goto:{step["index"]}\')">'
                f'<span class="step-icon">{icon}</span> {step["title"]}</div>'
            )
        parts.append('</div>')
    return "\n".join(parts)


def render_step_html(result: StepResult) -> str:
    """Render a step result as HTML."""
    step = result.step
    badge_cls = f"badge-{step.type.value}"

    parts = [f'<div class="step-card">']
    parts.append(f'<span class="badge {badge_cls}">{step.type.value}</span>')

    if step.type == StepType.NARRATIVE:
        escaped = result.output.replace("`", "\\`").replace("${", "\\${")
        parts.append(f'<div class="markdown" id="md-content"></div>')
        parts.append(f'<script>document.getElementById("md-content").innerHTML = marked.parse(`{escaped}`);</script>')

    elif step.type == StepType.SLIDE:
        escaped = result.output.replace("`", "\\`").replace("${", "\\${")
        parts.append(f'<div class="slide-frame"><div class="markdown" id="md-content"></div></div>')
        parts.append(f'<script>document.getElementById("md-content").innerHTML = marked.parse(`{escaped}`);</script>')

    elif step.type == StepType.COMMAND:
        cached_label = ' <span class="cached">(cached)</span>' if result.cached else ""
        parts.append(f'<div class="terminal">')
        parts.append(f'<span class="prompt">$ </span>{step.command}{cached_label}\n')
        if result.output:
            safe_output = result.output.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            parts.append(safe_output)
        if result.error:
            parts.append(f'\n<span style="color:var(--red)">ERROR: {result.error}</span>')
        parts.append(f'</div>')

    elif step.type == StepType.ARTIFACT:
        artifact_html = render_artifact(
            step.artifact_type or "text",
            result.output or "",
            result.artifact_data,
        )
        parts.append(artifact_html)

    elif step.type == StepType.CODE:
        parts.append(f'<div class="terminal"><pre>{step.content}</pre></div>')

    elif step.type == StepType.CHECKPOINT:
        parts.append(f'<div style="text-align:center;padding:2rem;">')
        parts.append(f'<span style="font-size:2rem;">⏸</span><br>')
        parts.append(f'<strong>Checkpoint</strong><br><span style="color:var(--text-dim)">{step.content or "Ready to continue?"}</span>')
        parts.append(f'</div>')

    parts.append(f'</div>')
    return "\n".join(parts)


def generate_index_html(engine: TutorialEngine) -> str:
    """Generate the full index.html for the tutorial."""
    return _HTML_TEMPLATE.format(
        title=engine.scenario.title,
        css=_CSS,
        scenario_name=engine.scenario.name,
        description=engine.scenario.description or "",
        outline_html=build_outline_html(engine),
        total_steps=engine.state.total_steps,
        duration=engine.scenario.estimated_duration_min,
    )
