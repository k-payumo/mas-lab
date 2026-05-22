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
# CSS — Outshift brand: near-black bg, cyan accent, geometric shapes
# ---------------------------------------------------------------------------

_CSS = """\
/* ── Non-colour design tokens (theme-independent) ─────────────────────── */
:root {
  --mono: 'JetBrains Mono', 'Fira Code', 'SF Mono', monospace;
  --sans: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
  --radius: 12px;
  --transition: cubic-bezier(0.16, 1, 0.3, 1);
  color-scheme: dark;
}

/* ── Dark theme (default / Outshift brand) ─────────────────────────────── */
[data-theme="dark"] {
  --bg: #0a0a0f;
  --surface: #12121a;
  --surface2: #1a1a28;
  --surface3: #222233;
  --border: #2a2a3d;
  --text: #eaeaf0;
  --text-dim: #7a7a9a;
  --accent: #00d4ff;
  --accent2: #6c63ff;
  --green: #34d399;
  --yellow: #fbbf24;
  --red: #f87171;
  --magenta: #c084fc;
  --code-bg: #0d0d14;
  --code-text: #c9d1d9;
  color-scheme: dark;
}

/* ── Light theme ───────────────────────────────────────────────────────── */
[data-theme="light"] {
  --bg: #f7f7f9;
  --surface: #ffffff;
  --surface2: #f0f0f5;
  --surface3: #e5e5ef;
  --border: #d0d0e0;
  --text: #1a1a2e;
  --text-dim: #6a6a8a;
  --accent: #0066cc;
  --accent2: #5a4fcf;
  --green: #16a34a;
  --yellow: #c97a00;
  --red: #dc2626;
  --magenta: #9333ea;
  --code-bg: #f6f8fa;
  --code-text: #24292e;
  color-scheme: light;
}

* { box-sizing: border-box; margin: 0; padding: 0; }
html, body { height: 100%; }
body { font-family: var(--sans); background: var(--bg); color: var(--text);
       display: grid; grid-template-rows: auto 1fr; grid-template-columns: 280px 1fr;
       overflow: hidden; }

/* === TOP NAVBAR (spans full width) === */
.navbar {
  grid-column: 1 / -1;
  background: var(--surface); border-bottom: 1px solid var(--border);
  display: flex; align-items: center; padding: 0 1.5rem;
  height: 3rem; gap: 1rem;
}
.navbar .title { font-size: 0.95rem; font-weight: 700; color: var(--text); white-space: nowrap; }
.navbar .tag {
  font-size: 0.58rem; background: linear-gradient(135deg, var(--accent), var(--accent2));
  color: #fff; padding: 0.15rem 0.55rem; border-radius: 10px; font-weight: 600;
}
.navbar .spacer { flex: 1; }
.navbar .nav-controls {
  display: flex; align-items: center; gap: 0.3rem;
}
.navbar .nav-controls button {
  background: none; border: 1px solid var(--border); color: var(--text-dim);
  width: 1.8rem; height: 1.8rem; border-radius: 5px; cursor: pointer;
  font-size: 0.75rem; display: flex; align-items: center; justify-content: center;
  transition: all 0.15s;
}
.navbar .nav-controls button:hover {
  border-color: var(--accent); color: var(--accent); background: rgba(0,212,255,0.06);
}
.navbar .mode-toggle {
  display: flex; background: var(--surface2); border-radius: 5px;
  border: 1px solid var(--border); overflow: hidden; margin-left: 0.5rem;
}
.navbar .mode-toggle button {
  background: none; border: none; color: var(--text-dim);
  font-size: 0.62rem; padding: 0.25rem 0.5rem; cursor: pointer;
  font-weight: 600; transition: all 0.15s; white-space: nowrap;
}
.navbar .mode-toggle button:hover { color: var(--text); }
.navbar .mode-toggle button.active {
  background: rgba(0,212,255,0.12); color: var(--accent);
}
.navbar .mode-toggle button.active-cached {
  background: rgba(251,191,36,0.12); color: var(--yellow);
}
.navbar .mode-toggle button.active-offline {
  background: rgba(122,122,154,0.12); color: var(--text-dim);
}
.navbar .progress-mini {
  font-size: 0.65rem; color: var(--text-dim); margin-left: 0.5rem; white-space: nowrap;
}
.theme-toggle {
  background: none; border: 1px solid var(--border); color: var(--text-dim);
  width: 1.8rem; height: 1.8rem; border-radius: 5px; cursor: pointer;
  font-size: 0.85rem; display: flex; align-items: center; justify-content: center;
  transition: all 0.15s; flex-shrink: 0;
}
.theme-toggle:hover { border-color: var(--accent); color: var(--accent); }

/* === ANIMATIONS === */
@keyframes fadeSlideUp {
  from { opacity: 0; transform: translateY(20px); }
  to   { opacity: 1; transform: translateY(0); }
}
@keyframes fadeIn { from { opacity: 0; } to { opacity: 1; } }
@keyframes pulseGlow {
  0%, 100% { box-shadow: 0 0 0 0 rgba(0,212,255,0.3); }
  50%      { box-shadow: 0 0 20px 4px rgba(0,212,255,0.15); }
}
@keyframes slideInLeft {
  from { opacity: 0; transform: translateX(-12px); }
  to   { opacity: 1; transform: translateX(0); }
}
.animate-in { animation: fadeSlideUp 0.5s var(--transition) both; }
.animate-fade { animation: fadeIn 0.4s ease both; }

/* === SIDEBAR === */
.sidebar {
  background: var(--surface); border-right: 1px solid var(--border);
  display: flex; flex-direction: column; overflow: hidden;
}
.sidebar-scroll { flex: 1; overflow-y: auto; padding: 0.6rem 0; }
.sidebar-scroll::-webkit-scrollbar { width: 4px; }
.sidebar-scroll::-webkit-scrollbar-thumb { background: var(--border); border-radius: 2px; }

/* Section nav */
.nav-section { margin-bottom: 0.2rem; }
.nav-section-header {
  padding: 0.5rem 1.2rem; cursor: pointer; font-size: 0.78rem;
  font-weight: 700; color: var(--text-dim); display: flex;
  align-items: center; gap: 0.5rem; transition: all 0.2s;
}
.nav-section-header:hover { color: var(--text); background: var(--surface2); }
.nav-section-header .sec-num {
  font-size: 0.6rem; color: var(--accent); background: rgba(0,212,255,0.1);
  padding: 0.1rem 0.35rem; border-radius: 3px; font-weight: 800;
  font-family: var(--mono);
}
.nav-section-header.active { color: var(--accent); }
.nav-section-header.visited .sec-num { color: var(--green); background: rgba(52,211,153,0.1); }

/* Step nav */
.nav-step {
  padding: 0.25rem 1.2rem 0.25rem 2.6rem; cursor: pointer; font-size: 0.72rem;
  color: var(--text-dim); display: flex; align-items: center; gap: 0.4rem;
  border-left: 2px solid transparent; transition: all 0.15s;
}
.nav-step:hover { color: var(--text); background: var(--surface2); }
.nav-step.active {
  border-left-color: var(--accent); color: var(--accent);
  background: rgba(0,212,255,0.05);
}
.nav-step.visited { color: var(--green); }
.nav-step .ico { opacity: 0.6; font-size: 0.65rem; }

/* Progress */
.sidebar-progress {
  padding: 0.6rem 1.2rem; border-top: 1px solid var(--border);
}
.progress-track { height: 3px; background: var(--surface3); border-radius: 2px; overflow: hidden; }
.progress-track .fill {
  height: 100%; background: linear-gradient(90deg, var(--accent), var(--accent2));
  border-radius: 2px; transition: width 0.4s var(--transition);
}
.progress-label { font-size: 0.65rem; color: var(--text-dim); margin-top: 0.3rem; text-align: center; }

/* Exec mode toggle — now in navbar, keep legacy class for compat */
.exec-mode { display: none; }
.exec-mode-label { display: none; }
.exec-mode-toggle { display: none; }

/* Controls — now in navbar */
.sidebar-controls { display: none; }

/* === TERMINAL SHELL (xterm.js-backed) === */
.terminal-shell {
  background: #0d0d14; border-radius: 10px; margin-top: 0.8rem;
  border: 1px solid var(--border); overflow: hidden;
  box-shadow: 0 4px 20px rgba(0,0,0,0.4);
}
.terminal-titlebar {
  background: #1a1a22; padding: 0.55rem 0.9rem;
  display: flex; align-items: center; gap: 0.5rem;
  border-bottom: 1px solid var(--border);
  user-select: none;
}
.term-dot {
  width: 11px; height: 11px; border-radius: 50%; flex-shrink: 0;
}
.term-dot.red    { background: #ff5f57; }
.term-dot.yellow { background: #febc2e; }
.term-dot.green  { background: #28c840; }
.terminal-title-text {
  font-size: 0.7rem; color: var(--text-dim); font-family: var(--mono);
  margin-left: 0.4rem; flex: 1; text-align: center;
}
.terminal-prompt {
  padding: 0.6rem 0.9rem 0; display: flex; align-items: baseline; gap: 0.5rem;
  font-family: var(--mono); font-size: 0.82rem;
}
.terminal-prompt .ps1 { color: var(--green); font-weight: 600; white-space: nowrap; }
.terminal-cmd {
  color: #e2e4e8; outline: none; flex: 1; white-space: pre;
  min-height: 1.2em; caret-color: var(--accent);
}
.terminal-cmd[contenteditable="true"] { cursor: text; }
.terminal-cmd[contenteditable="true"]:focus {
  outline: none;
  border-bottom: 1px dashed rgba(0,212,255,0.35);
}
.terminal-actions {
  padding: 0.45rem 0.9rem; display: flex; align-items: center; gap: 0.6rem;
}
.run-btn {
  display: inline-flex; align-items: center; gap: 0.4rem;
  background: rgba(40,200,64,0.12); border: 1px solid rgba(40,200,64,0.45);
  color: #28c840; padding: 0.3rem 0.8rem; border-radius: 5px;
  font-size: 0.73rem; font-weight: 600; cursor: pointer;
  transition: all 0.18s; font-family: var(--sans); letter-spacing: 0.02em;
}
.run-btn:hover {
  background: rgba(40,200,64,0.22); box-shadow: 0 1px 6px rgba(40,200,64,0.25);
}
.run-btn.running { opacity: 0.55; pointer-events: none; }
.run-btn .run-spinner {
  display: none; width: 11px; height: 11px;
  border: 1.5px solid transparent; border-top-color: #28c840;
  border-radius: 50%; animation: spin 0.55s linear infinite;
}
.run-btn.running .run-spinner { display: inline-block; }
.exit-badge {
  font-size: 0.68rem; font-family: var(--mono); padding: 0.15rem 0.4rem;
  border-radius: 3px; display: none;
}
.exit-badge.ok  { background: rgba(40,200,64,0.15); color: #28c840; }
.exit-badge.err { background: rgba(248,113,113,0.15); color: var(--red); }
.xterm-container {
  display: none; /* revealed when Run is clicked */
  padding: 0.4rem 0.2rem 0.4rem 0.6rem; min-height: 120px;
  border-top: 1px solid var(--border);
}
/* Shrink xterm internal padding for density */
.xterm-container .xterm-screen canvas { image-rendering: auto; }

/* === CODE BLOCKS WITH LINE NUMBERS === */
pre.with-lines {
  display: flex !important; overflow: hidden; padding: 0 !important;
  background: var(--code-bg); border: 1px solid var(--border);
  border-radius: 8px; margin: 1rem 0;
}
pre.with-lines .line-numbers-col {
  padding: 0.85rem 0.6rem;
  text-align: right; color: var(--text-dim); background: rgba(0,0,0,0.25);
  border-right: 1px solid var(--border); font-size: 0.76rem;
  font-family: var(--mono); line-height: 1.65; user-select: none;
  white-space: pre; flex-shrink: 0; min-width: 2.4rem;
}
pre.with-lines code { overflow-x: auto; flex: 1; padding: 0.85rem 1rem; background: none !important; }
@keyframes spin { to { transform: rotate(360deg); } }

/* === MAIN AREA === */
.main { display: flex; flex-direction: column; overflow: hidden; }

/* Content */
.content { flex: 1; overflow-y: auto; padding: 2.5rem 3.5rem; }
.content::-webkit-scrollbar { width: 6px; }
.content::-webkit-scrollbar-thumb { background: var(--border); border-radius: 3px; }
.section-label {
  font-size: 0.7rem; color: var(--accent); text-transform: uppercase;
  letter-spacing: 0.06em; margin-bottom: 0.4rem; font-weight: 600;
}
.step-title { font-size: 1.5rem; font-weight: 700; margin-bottom: 1.2rem; }

/* === WELCOME === */
.welcome {
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  height: 100%; text-align: center; padding: 3rem; animation: fadeIn 0.8s ease;
}
.welcome h1 { font-size: 2.4rem; font-weight: 800; margin-bottom: 0.8rem;
              background: linear-gradient(135deg, var(--text), var(--accent));
              -webkit-background-clip: text; -webkit-text-fill-color: transparent; }
.welcome .desc { color: var(--text-dim); margin-bottom: 1.5rem; max-width: 520px;
                 line-height: 1.7; font-size: 1rem; }
.welcome .meta { font-size: 0.8rem; color: var(--text-dim); margin-bottom: 2rem; }
.welcome .start-btn {
  background: linear-gradient(135deg, var(--accent), var(--accent2));
  color: #fff; border: none; padding: 0.85rem 2.5rem; border-radius: 10px;
  font-size: 1rem; font-weight: 700; cursor: pointer;
  transition: transform 0.2s, box-shadow 0.2s;
  box-shadow: 0 4px 20px rgba(0,212,255,0.3);
}
.welcome .start-btn:hover { transform: translateY(-2px); box-shadow: 0 8px 30px rgba(0,212,255,0.4); }

/* === STEP CONTENT === */
.step-content { animation: fadeSlideUp 0.4s var(--transition) both; }

/* Terminal */
.terminal {
  background: var(--code-bg); border-radius: 8px; padding: 1.2rem 1.4rem;
  margin-top: 0.8rem; font-family: var(--mono); font-size: 0.8rem;
  line-height: 1.6; color: var(--code-text); overflow-x: auto; white-space: pre-wrap;
  max-height: 400px; overflow-y: auto; border: 1px solid var(--border);
}
.terminal .prompt { color: var(--green); font-weight: 600; }
.terminal .cached { color: var(--text-dim); font-style: italic; font-size: 0.7rem; }

/* Slide — just markdown with accent heading color */
.slide-content .markdown h1,
.slide-content .markdown h2 { color: var(--accent); }

/* Artifact viewer */
.artifact-viewer {
  background: var(--code-bg); border-radius: 8px; padding: 1.2rem;
  margin-top: 0.8rem; max-height: 500px; overflow: auto;
}
.artifact-viewer pre { font-family: var(--mono); font-size: 0.78rem; color: var(--code-text); }

/* Animation container */
.animation-container {
  margin-top: 0.8rem; min-height: 200px; display: flex;
  align-items: center; justify-content: center;
  overflow: hidden;
}

/* Markdown */
.markdown { line-height: 1.8; font-size: 0.95rem; }
.markdown p { margin-bottom: 1rem; }
.markdown code { background: var(--surface3); padding: 0.15rem 0.5rem; border-radius: 4px;
                 font-family: var(--mono); font-size: 0.85em; }
.markdown pre { background: var(--code-bg); padding: 1.2rem; border-radius: 8px;
                overflow-x: auto; border: 1px solid var(--border); margin: 1rem 0; }
.markdown pre code { background: none; padding: 0; font-size: 0.82rem; }
.markdown ul, .markdown ol { padding-left: 1.5rem; margin-bottom: 1rem; }
.markdown li { margin-bottom: 0.3rem; }
.markdown h1 { font-size: 1.8rem; color: var(--accent); margin-bottom: 1rem;
               background: linear-gradient(135deg, var(--accent), var(--accent2));
               -webkit-background-clip: text; -webkit-text-fill-color: transparent; }
.markdown h2 { font-size: 1.3rem; margin: 1.5rem 0 0.6rem; color: var(--accent); }
.markdown h3 { font-size: 1.1rem; margin: 1rem 0 0.4rem; }
.markdown strong { color: var(--text); }
.markdown blockquote { border-left: 3px solid var(--accent); padding-left: 1rem;
                       color: var(--text-dim); margin: 1rem 0; }

/* KG summary bar */
.kg-summary { background: var(--surface); border-radius: 6px; padding: 0.6rem 0.8rem;
              margin-bottom: 0.5rem; border: 1px solid var(--border); }
.kg-row { display: flex; align-items: center; gap: 0.5rem; margin-bottom: 0.25rem; }
.kg-label { font-size: 0.75rem; color: var(--text-dim); min-width: 90px; }
.kg-badge { font-size: 0.7rem; padding: 0.1rem 0.4rem; border-radius: 3px; color: #fff; }

/* OTel spans */
.otel-summary { font-size: 0.75rem; color: var(--text-dim); margin-bottom: 0.5rem; }
.otel-spans { display: flex; flex-wrap: wrap; gap: 0.4rem; }
.otel-span-card { background: var(--surface); border: 1px solid var(--border);
                  border-radius: 5px; padding: 0.35rem 0.6rem; min-width: 160px; }
.otel-span-name { font-size: 0.78rem; font-weight: 600; color: var(--accent); word-break: break-all; }
.otel-span-meta { font-size: 0.68rem; color: var(--text-dim); margin-top: 0.2rem;
                  display: flex; gap: 0.5rem; }

/* JSONL viewer */
.jsonl-summary { font-size: 0.75rem; color: var(--text-dim); margin-bottom: 0.5rem; }
.jsonl-entry { background: var(--surface); border: 1px solid var(--border);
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
                                   border-bottom: 1px solid var(--border); }
.data-table th { background: var(--surface2); color: var(--accent); font-weight: 600; }
.data-table tr:hover td { background: var(--surface2); }

/* HTML iframe embed */
.html-iframe { width: 100%; height: 500px; border: none; border-radius: 6px; }

/* Pipeline Mermaid */
.artifact-pipeline .mermaid { text-align: center; padding: 0.5rem; }

/* ── Jupyter notebook viewer (notebookjs) ── */
.nb-viewer { background: var(--code-bg); border-radius: 8px; overflow: auto;
             max-height: 640px; border: 1px solid var(--border); }
.nb-viewer-meta { display: flex; gap: 0.5rem; padding: 0.5rem 0.8rem;
                  border-bottom: 1px solid var(--border); }
.nb-badge { font-size: 0.68rem; padding: 0.15rem 0.5rem; border-radius: 3px;
            background: var(--surface2); color: var(--text-dim); }
.nb-loading { padding: 1.5rem; color: var(--text-dim); font-size: 0.85rem; }
.nb-error   { padding: 1rem; color: #e05; font-size: 0.8rem; }
/* Scope notebookjs default styles inside .nb-viewer */
.nb-viewer-body { padding: 0; }
.nb-viewer-body .cell { padding: 0.6rem 1rem; border-bottom: 1px solid var(--border); }
.nb-viewer-body .input_area,
.nb-viewer-body .input  { background: var(--code-bg); border-radius: 4px;
                           font-family: var(--mono); font-size: 0.78rem; }
.nb-viewer-body .output { background: var(--surface); border-left: 3px solid var(--accent2);
                           padding: 0.4rem 0.8rem; font-size: 0.8rem; }
.nb-viewer-body .output img { max-width: 100%; height: auto; }
.nb-viewer-body .text_cell_render { font-size: 0.88rem; line-height: 1.7;
                                     padding: 0.6rem 0; }
.nb-viewer-body h1,.nb-viewer-body h2,.nb-viewer-body h3 { color: var(--accent); }
.nb-viewer-body table { border-collapse: collapse; font-size: 0.78rem; width: 100%; }
.nb-viewer-body th, .nb-viewer-body td { padding: 0.3rem 0.6rem;
                                          border: 1px solid var(--border); }
.nb-viewer-body th { background: var(--surface2); font-weight: 600; }
"""

# ---------------------------------------------------------------------------
# HTML Template
# ---------------------------------------------------------------------------

_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<script>(function(){{const t=localStorage.getItem('tutorial-theme')||(window.matchMedia('(prefers-color-scheme:dark)').matches?'dark':'light');document.documentElement.setAttribute('data-theme',t);}})();</script>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>{css}</style>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700;800&family=JetBrains+Mono:wght@400;600&display=swap" rel="stylesheet">
<link id="hljs-dark" rel="stylesheet" href="https://cdn.jsdelivr.net/npm/highlight.js@11.9.0/styles/github-dark.min.css">
<link id="hljs-light" rel="stylesheet" href="https://cdn.jsdelivr.net/npm/highlight.js@11.9.0/styles/github.min.css" disabled>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16/dist/katex.min.css">
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@xterm/xterm@5.5.0/css/xterm.css">
<script src="https://cdn.jsdelivr.net/npm/marked/marked.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/highlight.js@11.9.0/lib/highlight.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>
<script>if(window.mermaid) mermaid.initialize({{startOnLoad: false, theme: document.documentElement.getAttribute('data-theme')==='light'?'default':'dark'}});</script>
<script src="https://cdn.jsdelivr.net/npm/@viz-js/viz@3.11.0/lib/viz-standalone.js"></script>
<script src="https://cdn.jsdelivr.net/npm/katex@0.16/dist/katex.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/katex@0.16/dist/contrib/auto-render.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/@xterm/xterm@5.5.0/lib/xterm.js"></script>
<script src="https://cdn.jsdelivr.net/npm/@xterm/addon-fit@0.10.0/lib/addon-fit.js"></script>
<script src="https://cdn.jsdelivr.net/npm/lottie-web@5/build/player/lottie.min.js"></script>
<script src="https://unpkg.com/notebookjs@0.6.5/build/notebook.min.js"></script>
<script>
// Configure marked.js to route diagram fenced code blocks to their renderers
if (window.marked) {{
  marked.use({{
    renderer: {{
      code(token) {{
        const text = token.text || '';
        const lang = (token.lang || '').toLowerCase();
        if (lang === 'mermaid') return `<div class="mermaid">${{text}}</div>`;
        if (lang === 'graphviz' || lang === 'dot') {{
          const esc = text.replace(/&/g,'&amp;').replace(/"/g,'&quot;');
          return `<div class="graphviz" data-dot="${{esc}}"></div>`;
        }}
        if (lang === 'latex' || lang === 'math') {{
          return `<div class="latex-block">$$\n${{text}}\n$$</div>`;
        }}
        return false;
      }}
    }}
  }});
}}
</script>
</head>
<body>
<nav class="navbar">
  <span class="title">{title}</span>
  <span class="tag">~{duration} min</span>
  <span class="spacer"></span>
  <div class="nav-controls">
    <button onclick="showStep(currentIndex-1)" title="Previous">&#9664;</button>
    <button onclick="playAll()" id="btn-play" title="Play/Pause">&#9654;</button>
    <button onclick="showStep(currentIndex+1)" title="Next">&#9654;&#9654;</button>
    <button onclick="skipSection()" title="Skip">&#9197;</button>
  </div>
  <div class="mode-toggle" id="exec-mode-toggle">
    <button data-mode="online" onclick="setExecMode('online')">&#9889; Live</button>
    <button data-mode="cached" onclick="setExecMode('cached')">&#128190; Cached</button>
    <button class="active-offline" data-mode="offline" onclick="setExecMode('offline')">&#128683; Offline</button>
  </div>
  <span class="progress-mini" id="progress-text">0 / {total_steps}</span>
  <button id="theme-btn" class="theme-toggle" onclick="toggleTheme()" title="Toggle light/dark">&#9790;</button>
</nav>
<div class="sidebar">
  <div class="sidebar-scroll" id="outline">{outline_html}</div>
  <div class="sidebar-progress">
    <div class="progress-track"><div class="fill" id="progress-fill" style="width:0%"></div></div>
  </div>
</div>
<div class="main">
  <div class="content" id="content">
    <div class="welcome" id="welcome">
      <h1>{title}</h1>
      <div class="desc">{description}</div>
      <div class="meta">{total_steps} steps &middot; ~{duration} min</div>
      <button class="start-btn" onclick="showStep(0)">Start Tutorial &rarr;</button>
    </div>
  </div>
</div>
<script>
// All steps pre-rendered server-side — navigation needs no WS round-trip
const STEPS_DATA = __STEPS_DATA__;
let currentIndex = -1, execMode = 'offline';
const visited = new Set();
const terms = {{}};
let _wsConnected = false;

// ── Theme management ───────────────────────────────────────────────────────
function _applyTheme(theme) {{
  document.documentElement.setAttribute('data-theme', theme);
  localStorage.setItem('tutorial-theme', theme);
  const btn = document.getElementById('theme-btn');
  if (btn) btn.textContent = theme === 'dark' ? '\u2600\ufe0f' : '\u263e';
  const dk = document.getElementById('hljs-dark');
  const lt = document.getElementById('hljs-light');
  if (dk) dk.disabled = (theme !== 'dark');
  if (lt) lt.disabled = (theme !== 'light');
  // Re-init mermaid with matching theme
  if (window.mermaid) {{
    mermaid.initialize({{startOnLoad: false, theme: theme === 'light' ? 'default' : 'dark'}});
  }}
}}
function toggleTheme() {{
  _applyTheme(document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark');
}}
// Sync button icon with current theme on load
(function() {{
  const t = document.documentElement.getAttribute('data-theme') || 'dark';
  const btn = document.getElementById('theme-btn');
  if (btn) btn.textContent = t === 'dark' ? '\u2600\ufe0f' : '\u263e';
  const dk = document.getElementById('hljs-dark');
  const lt = document.getElementById('hljs-light');
  if (dk) dk.disabled = (t !== 'dark');
  if (lt) lt.disabled = (t !== 'light');
}})();

// ── Navigation (pure client-side) ─────────────────────────────────────────
function showStep(idx) {{
  if (idx < 0 || idx >= STEPS_DATA.length) return;
  currentIndex = idx;
  const step = STEPS_DATA[idx];
  const w = document.getElementById('welcome');
  if (w) w.style.display = 'none';
  const c = document.getElementById('content');
  c.innerHTML = `<div class="section-label">${{step.section_title || ''}}</div>
    <div class="step-title">${{step.title || ''}}</div>
    <div id="step-body" class="animate-in">${{step.html}}</div>`;
  // Re-execute any inline <script> tags (e.g. marked.parse for NARRATIVE/SLIDE)
  c.querySelectorAll('script').forEach(s => {{
    const n = document.createElement('script'); n.textContent = s.textContent; s.replaceWith(n);
  }});
  if (step.step_type === 'command') {{
    initTerminalUI(idx, execMode, step.cmd_output || '', step.step_command || '');
    if (execMode === 'offline') setTimeout(() => runCmd(idx), 80);
  }}
  _postRender(c);
  _updateNav(idx);
}}

function gotoSection(sectionId) {{
  const idx = STEPS_DATA.findIndex(s => s.section_id === sectionId);
  if (idx !== -1) showStep(idx);
}}

function skipSection() {{
  if (currentIndex < 0) return;
  const cur = STEPS_DATA[currentIndex];
  const idx = STEPS_DATA.findIndex((s, i) => i > currentIndex && s.section_id !== cur.section_id);
  showStep(idx === -1 ? STEPS_DATA.length - 1 : idx);
}}

let _playTimer = null;
function playAll() {{
  if (_playTimer) {{ clearInterval(_playTimer); _playTimer = null; return; }}
  _playTimer = setInterval(() => {{
    if (currentIndex >= STEPS_DATA.length - 1) {{ clearInterval(_playTimer); _playTimer = null; return; }}
    showStep(currentIndex + 1);
  }}, 3500);
}}

// ── WebSocket (exec_stream only) ───────────────────────────────────────────
let ws;
function connect() {{
  ws = new WebSocket(`ws://${{location.host}}/ws`);
  ws.onopen = () => {{ _wsConnected = true; }};
  ws.onmessage = (e) => {{
    const msg = JSON.parse(e.data);
    if (msg.type === 'cmd_chunk') writeChunk(msg);
    else if (msg.type === 'cmd_done') cmdDone(msg);
  }};
  ws.onclose = () => {{ _wsConnected = false; setTimeout(connect, 2000); }};
}}
function wsSend(action) {{ if (ws && ws.readyState === 1) ws.send(action); }}

// ── Exec mode toggle ───────────────────────────────────────────────────────
function setExecMode(mode) {{
  execMode = mode;
  if (currentIndex >= 0) {{
    const step = STEPS_DATA[currentIndex];
    if (step && step.step_type === 'command') {{
      initTerminalUI(currentIndex, mode, step.cmd_output || '', step.step_command || '');
      if (mode === 'offline') setTimeout(() => runCmd(currentIndex), 80);
    }}
  }}
  document.querySelectorAll('#exec-mode-toggle button').forEach(b => {{
    b.className = b.dataset.mode === mode
      ? (mode === 'online' ? 'active' : mode === 'cached' ? 'active-cached' : 'active-offline')
      : '';
  }});
}}

// ── Terminal management ────────────────────────────────────────────────────
function _makeTerminal() {{
  const t = window.Terminal ? new Terminal({{
    fontFamily: "'JetBrains Mono', 'Fira Code', 'SF Mono', monospace",
    fontSize: 12.5,
    lineHeight: 1.45,
    theme: {{
      background: '#0d0d14',
      foreground: '#c9d1d9',
      cursor:     '#00d4ff',
      cursorAccent: '#0d0d14',
      black:   '#0d0d14', red:     '#f87171',
      green:   '#34d399', yellow:  '#fbbf24',
      blue:    '#60a5fa', magenta: '#c084fc',
      cyan:    '#00d4ff', white:   '#eaeaf0',
      brightBlack: '#3a3a5c',
    }},
    cursorBlink: true,
    convertEol: true,
    scrollback: 1000,
    rows: 14,
  }}) : null;
  return t;
}}

function initTerminalUI(idx, mode, cachedOutput, command) {{
  const shell = document.getElementById('shell-' + idx);
  if (!shell) return;

  const cmdEl = document.getElementById('cmd-text-' + idx);
  if (cmdEl) cmdEl.contentEditable = (mode === 'online') ? 'true' : 'false';

  const runBtn = document.getElementById('run-btn-' + idx);
  if (runBtn) {{
    if (mode === 'offline') {{
      runBtn.textContent = '▶ Pre-recorded';
      runBtn.style.opacity = '0.55';
      runBtn.title = 'Output is pre-recorded — switch to Live or Cached to re-run';
    }} else if (mode === 'cached') {{
      runBtn.innerHTML = '<span class="run-spinner"></span>&#9654; Play';
      runBtn.style.opacity = '';
      runBtn.title = 'Replay pre-recorded output';
    }} else {{
      runBtn.innerHTML = '<span class="run-spinner"></span>&#9654; Run';
      runBtn.style.opacity = '';
      runBtn.title = 'Execute command live';
    }}
    runBtn.onclick = () => runCmd(idx);
  }}

  shell.dataset.mode = mode;
  shell.dataset.cachedOutput = cachedOutput || '';
  shell.dataset.command = command || '';
}}

function runCmd(idx) {{
  const shell = document.getElementById('shell-' + idx);
  if (!shell) return;
  const runBtn = document.getElementById('run-btn-' + idx);
  const termContainer = document.getElementById('term-' + idx);
  if (!termContainer) return;

  // Reveal terminal area
  termContainer.style.display = 'block';

  // Dispose previous terminal if any
  if (terms[idx]) {{ try {{ terms[idx].dispose(); }} catch(e) {{}} delete terms[idx]; }}

  const t = _makeTerminal();
  if (!t) {{
    // Fallback: plain pre
    const pre = document.createElement('pre');
    pre.style.cssText = 'font-family:monospace;font-size:0.8rem;color:var(--code-text);padding:0.6rem;';
    pre.textContent = shell.dataset.cachedOutput || '(no output)';
    termContainer.appendChild(pre);
    return;
  }}

  const fitAddon = window.FitAddon ? new FitAddon.FitAddon() : null;
  if (fitAddon) t.loadAddon(fitAddon);
  t.open(termContainer);
  if (fitAddon) fitAddon.fit();
  terms[idx] = t;

  if (runBtn) runBtn.classList.add('running');

  const mode = shell.dataset.mode || 'offline';
  if (mode === 'online') {{
    if (!_wsConnected) {{
      // No live server — show warning then fall through to cached replay
      const existingWarn = document.getElementById('ws-warn-' + idx);
      if (!existingWarn) {{
        const w = document.createElement('div');
        w.id = 'ws-warn-' + idx;
        w.style.cssText = 'padding:0.4rem 1rem;font-size:0.75rem;color:var(--yellow);background:rgba(251,191,36,0.08);border-bottom:1px solid var(--border);';
        w.textContent = '\u26a0\ufe0f No live server \u2014 replaying pre-recorded output. Run locally to use \u26a1 Live mode.';
        termContainer.insertBefore(w, termContainer.firstChild);
      }}
    }} else {{
      const cmdEl = document.getElementById('cmd-text-' + idx);
      const cmd = (cmdEl ? cmdEl.textContent : shell.dataset.command).trim();
      wsSend('exec_stream:' + idx + ':' + cmd);
      return;
    }}
  }}
  // Cached: animated line-by-line replay; Offline: instant display
  const output = shell.dataset.cachedOutput || '';
  const lines = output.split('\\n');
  if (mode === 'offline') {{
    // Write all output at once — no animation, no stack overflow
    t.write(output.replace(/\\n/g, '\\r\\n'));
    if (runBtn) runBtn.classList.remove('running');
    _showExitBadge(idx, 0);
  }} else {{
    let i = 0;
    const _write = () => {{
      if (i >= lines.length) {{
        if (runBtn) runBtn.classList.remove('running');
        _showExitBadge(idx, 0);
        return;
      }}
      t.write(lines[i] + (i < lines.length - 1 ? '\\r\\n' : ''));
      i++;
      setTimeout(_write, 18);
    }};
    _write();
  }}
}}

function writeChunk(msg) {{
  const t = terms[msg.step_index];
  if (t) t.write(msg.data.replace(/\\n/g, '\\r\\n'));
}}

function cmdDone(msg) {{
  const runBtn = document.getElementById('run-btn-' + msg.step_index);
  if (runBtn) runBtn.classList.remove('running');
  _showExitBadge(msg.step_index, msg.exit_code);
}}

function _showExitBadge(idx, exitCode) {{
  const badge = document.getElementById('exit-' + idx);
  if (!badge) return;
  badge.style.display = 'inline';
  if (exitCode === 0) {{
    badge.className = 'exit-badge ok';
    badge.textContent = '✓ exit 0';
  }} else {{
    badge.className = 'exit-badge err';
    badge.textContent = '✗ exit ' + exitCode;
  }}
}}

// ── Code line numbers (post-hljs) ─────────────────────────────────────────
function addLineNumbers(pre) {{
  const code = pre.querySelector('code');
  if (!code) return;
  const lines = code.textContent.split('\\n');
  if (lines.length <= 1) return;
  if (lines[lines.length - 1] === '') lines.pop();
  const col = document.createElement('div');
  col.className = 'line-numbers-col';
  col.textContent = lines.map((_, i) => i + 1).join('\\n');
  pre.insertBefore(col, code);
  pre.classList.add('with-lines');
}}

// ── Post-render hooks (mermaid, graphviz, katex, hljs) ────────────────────
function _postRender(c) {{
  if (window.mermaid) {{
    c.querySelectorAll('.mermaid').forEach(el => mermaid.run({{nodes: [el]}}));
  }}
  if (window.Viz) {{
    const viz = new Viz();
    c.querySelectorAll('.graphviz').forEach(el => {{
      viz.renderSVGElement(el.dataset.dot)
        .then(svg => {{ el.innerHTML = ''; el.appendChild(svg); }})
        .catch(err => {{ el.textContent = 'Graphviz error: ' + err; }});
    }});
  }}
  if (window.renderMathInElement) {{
    renderMathInElement(c, {{delimiters: [
      {{left: '$$', right: '$$', display: true}},
      {{left: '$', right: '$', display: false}},
    ]}});
  }}
  if (window.hljs) {{
    c.querySelectorAll('pre.with-lines code, pre code').forEach(el => {{
      hljs.highlightElement(el);
    }});
    c.querySelectorAll('pre.with-lines').forEach(addLineNumbers);
  }}
}}

// ── Nav state update ──────────────────────────────────────────────────────
function _updateNav(idx) {{
  const total = STEPS_DATA.length;
  document.getElementById('progress-text').textContent = `${{idx + 1}} / ${{total}}`;
  const pct = total > 1 ? (idx / (total - 1)) * 100 : 0;
  document.getElementById('progress-fill').style.width = pct + '%';
  for (let i = 0; i < idx; i++) visited.add(i);
  document.querySelectorAll('.nav-step').forEach(el => {{
    const si = parseInt(el.dataset.index);
    el.classList.toggle('active', si === idx);
    el.classList.toggle('visited', si !== idx && visited.has(si));
  }});
  document.querySelectorAll('.nav-section-header').forEach(el => {{
    const s = parseInt(el.dataset.start), e = parseInt(el.dataset.end);
    el.classList.toggle('active', idx >= s && idx <= e);
    el.classList.toggle('visited', idx > e);
  }});
  const a = document.querySelector('.nav-step.active');
  if (a) a.scrollIntoView({{ block: 'nearest', behavior: 'smooth' }});
}}

connect();
document.addEventListener('keydown', (e) => {{
  if (e.target.tagName === 'INPUT' || e.target.isContentEditable) return;
  if (e.key === 'ArrowRight' || e.key === ' ') {{ e.preventDefault(); showStep(currentIndex + 1); }}
  else if (e.key === 'ArrowLeft') {{ e.preventDefault(); showStep(currentIndex - 1); }}
  else if (e.key === 'p') playAll();
  else if (e.key === 's') skipSection();
}});
</script>
</body>
</html>"""

# ---------------------------------------------------------------------------
# Step icons for sidebar
# ---------------------------------------------------------------------------

_STEP_ICONS = {
    "narrative": "\u25c6",
    "slide": "\u25c7",
    "command": "\u25b8",
    "artifact": "\u25c8",
    "code": "\u27e8\u27e9",
    "checkpoint": "\u25c9",
    "animation": "\u25ce",
}


def build_outline_html(engine: TutorialEngine) -> str:
    """Build sidebar outline with sections and steps."""
    parts = []
    for sec in engine.outline():
        end_idx = sec["start_index"] + sec["step_count"] - 1
        parts.append(
            f'<div class="nav-section">'
            f'<div class="nav-section-header" data-start="{sec["start_index"]}" '
            f'data-end="{end_idx}" onclick="gotoSection(\'{sec["id"]}\')">'
            f'<span class="sec-num">{sec["id"]}</span>{sec["title"]}</div>'
        )
        for step in sec["steps"]:
            if step["type"] == "checkpoint":
                continue  # checkpoints have no navigable content
            icon = _STEP_ICONS.get(step["type"], "\u2022")
            parts.append(
                f'<div class="nav-step" data-index="{step["index"]}" '
                f'onclick="showStep({step["index"]})">'
                f'<span class="ico">{icon}</span> {step["title"]}</div>'
            )
        parts.append("</div>")
    return "\n".join(parts)


def render_step_html(result: StepResult) -> str:
    """Render a step result as inline content (no wrapper box, no badge)."""
    step = result.step
    parts = ['<div class="step-content">']

    if step.type == StepType.NARRATIVE:
        escaped = result.output.replace("`", "\\`").replace("${", "\\${")
        parts.append('<div class="markdown" id="md-render"></div>')
        parts.append(f'<script>document.getElementById("md-render").innerHTML=marked.parse(`{escaped}`);</script>')

    elif step.type == StepType.SLIDE:
        escaped = result.output.replace("`", "\\`").replace("${", "\\${")
        parts.append('<div class="slide-content"><div class="markdown" id="md-render"></div></div>')
        parts.append(f'<script>document.getElementById("md-render").innerHTML=marked.parse(`{escaped}`);</script>')

    elif step.type == StepType.COMMAND:
        safe_cmd = (step.command or "").replace("&", "&amp;").replace("<", "&lt;")
        # In article/offline/cached modes the output is replayed client-side from
        # msg.cmd_output.  The terminal-shell element carries no embedded output.
        parts.append(
            f'<div class="terminal-shell" id="shell-{{STEP_IDX}}">'
            f'<div class="terminal-titlebar">'
            f'<span class="term-dot red"></span>'
            f'<span class="term-dot yellow"></span>'
            f'<span class="term-dot green"></span>'
            f'<span class="terminal-title-text">bash</span>'
            f'</div>'
            f'<div class="terminal-prompt">'
            f'<span class="ps1">$</span>'
            f'<div class="terminal-cmd" id="cmd-text-{{STEP_IDX}}" contenteditable="false"'
            f' spellcheck="false">{safe_cmd}</div>'
            f'</div>'
            f'<div class="terminal-actions">'
            f'<button class="run-btn" id="run-btn-{{STEP_IDX}}" onclick="runCmd({{STEP_IDX}})">'
            f'<span class="run-spinner"></span>&#9654; Run</button>'
            f'<span class="exit-badge" id="exit-{{STEP_IDX}}"></span>'
            f'</div>'
            f'<div class="xterm-container" id="term-{{STEP_IDX}}"></div>'
            f'</div>'
        )
        # {{STEP_IDX}} is replaced in renderStep() client-side via the step index

    elif step.type == StepType.ARTIFACT:
        try:
            from mas.lab.tutorial.renderers import render_artifact
            artifact_html = render_artifact(
                step.artifact_type or "text",
                result.output or "",
                result.artifact_data,
            )
            parts.append(artifact_html)
        except ImportError:
            parts.append(f'<div class="artifact-viewer"><pre>{result.output}</pre></div>')

    elif step.type == StepType.CODE:
        lang = getattr(step, "language", "") or ""
        safe = (step.content or "").replace("&", "&amp;").replace("<", "&lt;")
        parts.append(f'<pre class="with-lines"><code class="language-{lang}">{safe}</code></pre>')

    elif step.type == StepType.ANIMATION:
        anim_type = getattr(step, "animation_type", "css") or "css"
        artifact_path = getattr(step, "artifact_path", None)
        if anim_type == "lottie" and artifact_path:
            parts.append(f'<div class="animation-container" id="lottie-target"></div>')
            parts.append(
                f'<script>lottie.loadAnimation({{container:document.getElementById("lottie-target"),'
                f'path:"{artifact_path}",renderer:"svg",loop:true,autoplay:true}});</script>'
            )
        else:
            parts.append(f'<div class="animation-container">{step.content or ""}</div>')

    elif step.type == StepType.CHECKPOINT:
        parts.append(f'<p style="color:var(--text-dim);font-size:0.9rem;margin:1rem 0;">{step.content or "Press \u2192 to continue"}</p>')


    parts.append("</div>")
    return "\n".join(parts)


def generate_index_html(engine: TutorialEngine) -> str:
    """Generate the full index.html with all steps pre-rendered for instant navigation."""
    import json as _json

    # Pre-render every step at page-load time (offline: no shell execution).
    # COMMAND steps carry their cached/expected output; clicking Run streams live.
    old_live, old_mode = engine.live_exec, engine.exec_mode
    engine.live_exec = False
    engine.exec_mode = "offline"
    steps_data = []
    for i, (sec, _step_idx, step) in enumerate(engine._flat):
        result = engine._execute_step(sec, step)
        baked_html = render_step_html(result).replace("{STEP_IDX}", str(i))
        steps_data.append({
            "index": i,
            "title": step.title or step.type.value,
            "section_title": sec.title,
            "section_id": sec.id,
            "html": baked_html,
            "step_type": step.type.value,
            "step_command": step.command or "",
            "cmd_output": result.output or "",
        })
    engine.live_exec = old_live
    engine.exec_mode = old_mode

    steps_json = _json.dumps(steps_data, ensure_ascii=False)
    # Escape </script> so embedded HTML in step content doesn't terminate the
    # outer <script> block early (HTML parser sees the first </script> it finds)
    steps_json = steps_json.replace("</script>", "<\\/script>")

    html = _HTML_TEMPLATE.format(
        title=engine.scenario.title,
        css=_CSS,
        description=engine.scenario.description or "",
        outline_html=build_outline_html(engine),
        total_steps=engine.state.total_steps,
        duration=engine.scenario.estimated_duration_min,
    )
    # Inject steps data outside .format() to avoid {{/}} escaping issues
    return html.replace("__STEPS_DATA__", steps_json)
