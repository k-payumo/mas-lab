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
  /* Cisco glow — dark */
  --glow-c1: rgba(0,188,235,0.70);
  --glow-c2: rgba(35,95,255,0.50);
  --glow-c3: rgba(113,84,215,0.38);
  --glow-c4: rgba(200,0,75,0.22);
  --glow-c5: rgba(255,104,0,0.12);
  --glow-blur: 44px;
  --glow-blend: screen;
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
  /* Cisco glow — light */
  --glow-c1: rgba(0,152,204,0.28);
  --glow-c2: rgba(28,72,210,0.20);
  --glow-c3: rgba(100,62,190,0.16);
  --glow-c4: rgba(175,0,58,0.10);
  --glow-c5: rgba(222,88,0,0.06);
  --glow-blur: 62px;
  --glow-blend: multiply;
}

/* ── Cisco brand glow — corner decoration ─────────────────────────────── */
body::after {
  content: '';
  position: fixed;
  top: 0;
  right: 0;
  width: 56vw;
  max-width: 660px;
  height: 62vh;
  max-height: 580px;
  background: radial-gradient(
    ellipse 68% 72% at 100% 0%,
    var(--glow-c1) 0%,
    var(--glow-c2) 22%,
    var(--glow-c3) 44%,
    var(--glow-c4) 66%,
    var(--glow-c5) 83%,
    transparent 100%
  );
  filter: blur(var(--glow-blur));
  mix-blend-mode: var(--glow-blend);
  pointer-events: none;
  z-index: 9999;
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
.navbar .autoexec-toggle {
  display: flex; align-items: center; gap: 0.35rem;
  font-size: 0.62rem; color: var(--text-dim); cursor: pointer;
  user-select: none; padding: 0.25rem 0.6rem;
  background: var(--surface2); border-radius: 5px; border: 1px solid var(--border);
  transition: all 0.15s; white-space: nowrap;
}
.navbar .autoexec-toggle:hover { color: var(--text); border-color: #555; }
.navbar .autoexec-toggle input { accent-color: var(--accent); cursor: pointer; margin: 0; }
.navbar .autoexec-toggle.on { color: var(--accent); border-color: var(--accent); background: rgba(0,212,255,0.08); }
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

/* === VS CODE–STYLE TERMINAL SHELL === */
.vscode-terminal {
  background: #1e1e1e; border-radius: 6px; margin-top: 0.8rem;
  border: 1px solid #454545; overflow: hidden;
  box-shadow: 0 4px 24px rgba(0,0,0,0.45);
  font-family: var(--mono);
}

/* Tab bar */
.vtab-bar {
  background: #2d2d2d; border-bottom: 1px solid #464646;
  display: flex; align-items: stretch; padding: 0 0.7rem; height: 2.1rem;
  gap: 0; user-select: none;
}
.vtab-title {
  display: flex; align-items: center; gap: 0.4rem;
  color: #cccccc; font-size: 0.72rem; font-family: var(--mono);
  background: #1e1e1e; border-top: 2px solid #00bceb;
  padding: 0 0.9rem; height: 100%; flex-shrink: 0;
}
.vtab-icon { font-size: 0.65rem; opacity: 0.7; }
.vtab-modes { margin-left: auto; display: flex; align-items: center; gap: 0.3rem; padding: 0 0.2rem; }
.vtab-mode-btn {
  font-size: 0.62rem; padding: 0.1rem 0.45rem; border-radius: 3px;
  cursor: pointer; font-family: var(--sans);
  background: transparent; border: 1px solid #555; color: #888;
  transition: all 0.14s; line-height: 1.6;
}
.vtab-mode-btn:hover { border-color: #888; color: #ccc; }
.vtab-mode-btn.active {
  background: rgba(0,188,235,0.15); border-color: #00bceb;
  color: #00bceb; font-weight: 600;
}
/* Prompt row — command pre-written, Enter or ▶ to run */
.vprompt-row {
  display: flex; align-items: center; gap: 0.5rem;
  padding: 0.45rem 0.8rem; border-bottom: 1px solid #2a2a2a;
  background: #1e1e1e;
}
.vprompt-ps1 {
  color: #4ec994; font-weight: 600; font-size: 0.82rem;
  white-space: nowrap; flex-shrink: 0;
}
.vprompt-cmd {
  color: #d4d4d4; outline: none; flex: 1; white-space: pre;
  font-size: 0.82rem; min-height: 1.2em; caret-color: #aeafad;
  word-break: break-all;
}
.vprompt-cmd[contenteditable="true"] { cursor: text; }
.vprompt-cmd[contenteditable="true"]:focus { outline: none; }
.vprompt-run {
  display: inline-flex; align-items: center; gap: 0.3rem; flex-shrink: 0;
  background: rgba(78,201,148,0.12); border: 1px solid rgba(78,201,148,0.40);
  color: #4ec994; padding: 0.18rem 0.55rem; border-radius: 3px;
  font-size: 0.7rem; font-weight: 600; cursor: pointer;
  transition: all 0.14s; font-family: var(--sans); white-space: nowrap;
}
.vprompt-run:hover { background: rgba(78,201,148,0.22); box-shadow: 0 1px 5px rgba(78,201,148,0.2); }
.vprompt-run.running { opacity: 0.45; pointer-events: none; }
.vprompt-run .run-spinner {
  display: none; width: 10px; height: 10px;
  border: 1.5px solid transparent; border-top-color: #4ec994;
  border-radius: 50%; animation: spin 0.55s linear infinite;
}
.vprompt-run.running .run-spinner { display: inline-block; }
.exit-badge {
  font-size: 0.65rem; font-family: var(--mono); padding: 0.12rem 0.38rem;
  border-radius: 3px; display: none; flex-shrink: 0; margin-left: 0.2rem;
}
.exit-badge.ok  { background: rgba(78,201,148,0.15); color: #4ec994; }
.exit-badge.err { background: rgba(248,113,113,0.15); color: var(--red); }
.ref-badge {
  font-size: 0.65rem; font-family: var(--mono); padding: 0.12rem 0.38rem;
  border-radius: 3px; display: none; flex-shrink: 0; margin-left: 0.2rem;
}
.ref-badge.exact   { background: rgba(78,201,148,0.15); color: #4ec994; }
.ref-badge.partial { background: rgba(251,191,36,0.15);  color: #fbbf24; }
.ref-badge.none    { background: rgba(248,113,113,0.15); color: var(--red); }
.xterm-container {
  display: none; /* revealed when ▶ is clicked */
  padding: 0.4rem 0.2rem 0.4rem 0.6rem; min-height: 120px;
}
/* Offline pre-recorded output — used instead of xterm for static replay */
.term-pre-offline {
  font-family: var(--mono); font-size: 0.82rem; color: var(--code-text);
  background: var(--code-bg); padding: 0.6rem 1rem; border-radius: 0 0 6px 6px;
  overflow-x: auto; overflow-y: auto; max-height: 420px;
  white-space: pre; line-height: 1.5; margin: 0;
}
.xterm-container .xterm-screen canvas { image-rendering: auto; }
/* Light-theme overrides for the terminal (keep dark even in light mode) */
[data-theme="light"] .vscode-terminal { border-color: #c8c8c8; }
[data-theme="light"] .vtab-bar { background: #e8e8e8; border-bottom-color: #c8c8c8; }
[data-theme="light"] .vtab-title { background: #f5f5f5; }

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
/* Outline-style lists in slides: larger, airier, like a real outline */
.slide-content .markdown ol,
.slide-content .markdown ul { padding-left: 1.6rem; margin-bottom: 1.4rem; }
.slide-content .markdown li {
  font-size: 1.15rem; line-height: 1.65;
  margin-bottom: 0.65rem; color: var(--text);
}
.slide-content .markdown li code { font-size: 0.92em; }

/* Artifact viewer */
.artifact-viewer {
  background: var(--code-bg); border-radius: 8px; padding: 1.2rem;
  margin-top: 0.8rem; max-height: 500px; overflow: auto;
}
.artifact-viewer pre { font-family: var(--mono); font-size: 0.78rem; color: var(--code-text); }
/* Inline artifact panel — shown below command terminal */
.inline-artifact {
  margin-top: 0.7rem; border: 1px solid var(--border);
  border-radius: 6px; overflow: hidden;
}
.inline-artifact > summary {
  display: flex; align-items: center; gap: 0.4rem;
  padding: 0.45rem 0.7rem; background: var(--surface2);
  font-size: 0.78rem; color: var(--text-dim); cursor: pointer;
  user-select: none; list-style: none;
}
.inline-artifact > summary::before { content: '▶'; font-size: 0.6rem; transition: transform 0.15s; }
.inline-artifact[open] > summary::before { transform: rotate(90deg); }
.inline-artifact > summary:hover { color: var(--text); }
.inline-artifact-body { padding: 0.8rem; background: var(--code-bg); max-height: 520px; overflow: auto; }

/* ── Tabbed output section inside the terminal box ──────────────────────── */
/* vterm-output replaces the bare xterm-container when output_file is set.   */
/* Single tab row: [stdout | 🔗 kg.json ▾] — file tab is a split button.     */
.vterm-output { display: flex; flex-direction: column; }
/* Output tab strip — sits between vprompt-row and the content area */
.vterm-out-tabs {
  display: flex; align-items: center;
  background: #252525; border-bottom: 1px solid #3a3a3a;
  padding: 0; min-height: 1.7rem; flex-shrink: 0; overflow: visible;
}
.vterm-out-tab {
  padding: 0.2rem 0.85rem; font-size: 0.68rem; font-family: var(--mono);
  color: #808080; background: transparent; border: none;
  border-bottom: 2px solid transparent; cursor: pointer;
  transition: color 0.12s; white-space: nowrap; line-height: 1.7rem;
}
.vterm-out-tab:hover { color: #bbb; }
.vterm-out-tab.active { color: #d4d4d4; border-bottom-color: #00bceb; }
.vterm-out-sep { font-size: 0.62rem; color: #555; padding: 0 6px 0 8px; text-transform: uppercase; letter-spacing: 0.05em; border-left: 1px solid #3a3a3a; line-height: 1.7rem; flex-shrink: 0; }
.vterm-out-file-tabs { display: flex; align-items: center; }
/* stdout pane: xterm-container fills it naturally */
.vterm-out-pane[data-view="stdout"] { min-height: 0; }
/* file pane: contained within the terminal dark box */
.vterm-out-pane[data-view^="file"] { display: flex; flex-direction: column; }
/* Split-button file tab */
.vterm-ftab {
  position: relative; display: flex; align-items: stretch;
  border-bottom: 2px solid transparent;
}
.vterm-ftab.active { border-bottom-color: #00bceb; }
.vterm-ftab-main, .vterm-ftab-arrow {
  background: transparent; border: none; cursor: pointer;
  font-size: 0.68rem; font-family: var(--mono); color: #808080;
  line-height: 1.7rem; transition: color 0.12s; white-space: nowrap;
}
.vterm-ftab-main { padding: 0.2rem 0.35rem 0.2rem 0.85rem; }
.vterm-ftab-arrow { padding: 0.2rem 0.55rem 0.2rem 0.15rem; opacity: 0.5; font-size: 0.6rem; }
.vterm-ftab:hover .vterm-ftab-main, .vterm-ftab:hover .vterm-ftab-arrow { color: #bbb; }
.vterm-ftab.active .vterm-ftab-main, .vterm-ftab.active .vterm-ftab-arrow { color: #d4d4d4; }
.vterm-ftab-arrow:hover { opacity: 1 !important; }
/* Viz dropdown */
.vterm-viz-dropdown {
  position: absolute; top: calc(100% + 2px); left: 0; z-index: 200;
  background: #2a2a2a; border: 1px solid #444; border-radius: 4px;
  min-width: 110px; padding: 3px 0; box-shadow: 0 4px 14px rgba(0,0,0,0.45);
}
.vterm-viz-ditem {
  display: block; width: 100%; text-align: left;
  padding: 0.28rem 0.75rem; background: transparent; border: none; cursor: pointer;
  font-size: 0.68rem; font-family: var(--mono); color: #aaa;
  transition: background 0.1s, color 0.1s; white-space: nowrap;
}
.vterm-viz-ditem:hover { background: rgba(255,255,255,0.07); color: #ddd; }
.vterm-viz-ditem.active { color: #00bceb; }
.vterm-viz-ditem.active::after { content: " \2713"; }
.vterm-viz-pane { min-height: 0; }
.vterm-viz-json pre, .vterm-viz-raw pre {
  font-family: var(--mono); font-size: 0.78rem; color: #d4d4d4;
  background: #1e1e1e; margin: 0; padding: 0.65rem 1rem;
  max-height: 480px; overflow: auto; white-space: pre;
}
.vterm-viz-raw pre { white-space: pre-wrap; word-break: break-all; }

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
.otel-tree { font-family: var(--mono); font-size: 0.75rem; line-height: 1.8; }
.otel-row { display: flex; align-items: baseline; gap: 0.5rem; white-space: nowrap; }
.otel-connector { color: var(--text-dim); flex-shrink: 0; }
.otel-span-name { font-weight: 600; color: var(--accent); flex-shrink: 0; min-width: 10rem; }
.otel-span-dur  { color: var(--text-dim); flex-shrink: 0; min-width: 4.5rem; text-align: right; }
.otel-span-attrs { color: var(--text-dim); font-size: 0.68rem; flex-shrink: 0; min-width: 4rem; }
.otel-span-hint { color: #9cdcfe; font-size: 0.7rem; }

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
/* Markdown-rendered tables (via marked.js) */
.markdown table {
  border-collapse: collapse; width: 100%; margin: 1.2rem 0 1.8rem;
  font-size: 0.88rem; border-radius: 8px; overflow: hidden;
  border: 1px solid var(--border);
  box-shadow: 0 2px 8px rgba(0,0,0,0.18);
}
.markdown thead { background: var(--surface2); }
.markdown th {
  padding: 0.65rem 1rem; text-align: left;
  color: var(--accent); font-weight: 700; font-size: 0.8rem;
  letter-spacing: 0.04em; text-transform: uppercase;
  border-bottom: 2px solid var(--border);
}
.markdown td {
  padding: 0.55rem 1rem; border-bottom: 1px solid var(--border);
  color: var(--text); vertical-align: middle; line-height: 1.5;
}
.markdown tbody tr:last-child td { border-bottom: none; }
.markdown tbody tr:hover td { background: var(--surface2); }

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

/* ── Viz plugin tabs ── */
.viz-panel { border: 1px solid var(--border); border-radius: 8px; overflow: hidden; margin: 0.8rem 0; }
.viz-tab-bar {
  display: flex; gap: 2px; background: var(--surface2);
  border-bottom: 1px solid var(--border); padding: 0.25rem 0.5rem 0;
}
.viz-tab {
  background: none; border: none; border-radius: 5px 5px 0 0;
  color: var(--text-dim); font-size: 0.72rem; font-weight: 600;
  padding: 0.3rem 0.75rem; cursor: pointer; transition: all 0.12s;
  border-bottom: 2px solid transparent; margin-bottom: -1px;
}
.viz-tab:hover { color: var(--text); background: var(--surface3); }
.viz-tab.viz-tab-active { color: var(--accent); border-bottom-color: var(--accent); background: var(--surface); }
.viz-pane { overflow: auto; }
.viz-pane .artifact-viewer { border: none; border-radius: 0; margin: 0; }

/* ── Event badge timeline ── */
.artifact-events { padding: 0; font-size: 0.8rem; }
.ev-header { display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap;
             padding: 0.5rem 0.8rem; border-bottom: 1px solid var(--border);
             background: var(--surface2); }
.ev-count { font-size: 0.72rem; color: var(--text-dim); }
.ev-legend { display: flex; flex-wrap: wrap; gap: 0.3rem; }
.ev-agent-legend { font-size: 0.68rem; border: 1px solid; border-radius: 3px;
                   padding: 0.1rem 0.4rem; font-weight: 600; }
.ev-timeline { max-height: 480px; overflow-y: auto; }
.ev-row { border-bottom: 1px solid var(--border); }
.ev-row:last-child { border-bottom: none; }
.ev-summary {
  display: flex; align-items: center; gap: 0.4rem; padding: 0.32rem 0.7rem;
  cursor: pointer; list-style: none; user-select: none; flex-wrap: wrap;
}
.ev-summary:hover { background: var(--surface2); }
.ev-summary::-webkit-details-marker { display: none; }
.ev-kind-badge {
  font-size: 0.65rem; font-weight: 700; padding: 0.1rem 0.45rem;
  border-radius: 3px; white-space: nowrap; font-family: var(--mono);
}
.ev-exec   { background: rgba(52,211,153,0.15); color: #34d399; }
.ev-infra  { background: rgba(148,163,184,0.15); color: #94a3b8; }
.ev-gov    { background: rgba(251,191,36,0.15); color: #fbbf24; }
.ev-ctx    { background: rgba(99,102,241,0.15); color: #a5b4fc; }
.ev-proc   { background: rgba(139,92,246,0.15); color: #c084fc; }
.ev-llm    { background: rgba(96,165,250,0.15); color: #60a5fa; }
.ev-tool   { background: rgba(251,146,60,0.15); color: #fb923c; }
.ev-route  { background: rgba(45,212,191,0.15); color: #2dd4bf; }
.ev-err    { background: rgba(248,113,113,0.2); color: #f87171; }
.ev-out    { background: rgba(0,212,255,0.15); color: var(--accent); }
.ev-other  { background: var(--surface3); color: var(--text-dim); }
.ev-agent-badge { font-size: 0.65rem; border: 1px solid; border-radius: 3px;
                  padding: 0.1rem 0.4rem; font-family: var(--mono); }
.ev-ts     { font-size: 0.65rem; color: var(--text-dim); font-family: var(--mono); min-width: 5.5rem; }
.ev-call-id { font-size: 0.62rem; color: var(--text-dim); font-family: var(--mono); }
.ev-parent-id { font-size: 0.6rem; color: var(--text-dim); font-family: var(--mono); opacity: 0.65; }
.ev-preview { font-size: 0.72rem; color: var(--text-dim); overflow: hidden;
              text-overflow: ellipsis; white-space: nowrap; max-width: 32rem; }
.ev-detail { padding: 0.5rem 1rem 0.6rem 2rem; background: var(--code-bg); }
.ev-detail-json { font-size: 0.74rem; color: var(--code-text); font-family: var(--mono); white-space: pre-wrap; }
.ev-more { padding: 0.4rem 0.8rem; font-size: 0.72rem; color: var(--text-dim);
           border-top: 1px solid var(--border); background: var(--surface2); }

/* ── KG graph (Cytoscape.js) ── */
.artifact-kg-graph { padding: 0; max-height: none; overflow: hidden; }
.cy-header { display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap;
             padding: 0.5rem 0.8rem; border-bottom: 1px solid var(--border);
             background: var(--surface2); }
.cy-stat { font-size: 0.72rem; color: var(--text-dim); }
.cy-legend { display: flex; flex-wrap: wrap; gap: 0.25rem; }
.cy-legend-item { font-size: 0.65rem; padding: 0.1rem 0.45rem; border-radius: 3px; font-weight: 600; }
.cy-note { font-size: 0.72rem; color: var(--yellow); padding: 0.3rem 0.8rem;
           background: rgba(251,191,36,0.07); border-bottom: 1px solid var(--border); }
.cy-container { display: flex; height: 480px; }
.cy-canvas { flex: 1; min-width: 0; background: var(--code-bg); }
.cy-detail { width: 220px; border-left: 1px solid var(--border); background: var(--code-bg);
             overflow-y: auto; padding: 0.5rem; flex-shrink: 0; }
.cy-detail-pre { font-family: var(--mono); font-size: 0.68rem; color: var(--code-text);
                 white-space: pre-wrap; word-break: break-all; }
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
<script src="https://cdn.jsdelivr.net/npm/cytoscape@3.30.2/dist/cytoscape.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/dagre@0.8.5/dist/dagre.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/cytoscape-dagre@2.5.0/cytoscape-dagre.js"></script>
<script src="https://cdn.jsdelivr.net/npm/layout-base@2.0.1/layout-base.js"></script>
<script src="https://cdn.jsdelivr.net/npm/cose-base@2.2.0/cose-base.js"></script>
<script src="https://cdn.jsdelivr.net/npm/cytoscape-cose-bilkent@4.1.0/cytoscape-cose-bilkent.js"></script>
<script src="https://cdn.jsdelivr.net/npm/cytoscape-svg@0.4.0/cytoscape-svg.js"></script>
<script src="/static/notebook.min.js"></script>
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
  <label class="autoexec-toggle" id="autoexec-toggle" title="Auto-run commands when navigating steps">
    <input type="checkbox" id="autoexec-cb" onchange="setAutoExec(this.checked)"> Auto-run
  </label>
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
let currentIndex = -1, execMode = 'offline', autoExec = false;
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

// ── Output section tab switching (inside terminal box) ───────────────────
// vtermTab: switch between stdout and file output tabs
function vtermTab(outputId, view) {{
  const out = document.getElementById(outputId);
  if (!out) return;
  // Plain tabs (stdout)
  out.querySelectorAll('.vterm-out-tab').forEach(btn => {{
    btn.classList.toggle('active', btn.dataset.view === view);
  }});
  // Split-button file tabs
  out.querySelectorAll('.vterm-ftab').forEach(ftab => {{
    ftab.classList.toggle('active', ftab.dataset.view === view);
  }});
  out.querySelectorAll('.vterm-out-pane').forEach(pane => {{
    const visible = pane.dataset.view === view;
    pane.style.display = visible ? '' : 'none';
    if (visible && view !== 'stdout') {{
      const kgEl = pane.querySelector('[id^="kgw-"]');
      if (kgEl && kgEl._kgWidget) {{
        try {{ if(kgEl._kgWidget.cy) kgEl._kgWidget.cy.fit(); }} catch(e) {{}}
      }}
    }}
  }});
}}

// vtermToggleDrop: open/close the viz dropdown on a split-button file tab
function vtermToggleDrop(arrowEl) {{
  const drop = arrowEl.parentElement.querySelector('.vterm-viz-dropdown');
  if (!drop) return;
  const opening = drop.style.display === 'none';
  // Close all open dropdowns first
  document.querySelectorAll('.vterm-viz-dropdown').forEach(d => {{ d.style.display = 'none'; }});
  if (opening) drop.style.display = '';
}}

// vtermVizDrop: select a viz mode from the dropdown
function vtermVizDrop(itemEl) {{
  const ftab = itemEl.closest('.vterm-ftab');
  if (!ftab) return;
  const paneId = ftab.dataset.paneId;
  const viz = itemEl.dataset.viz;
  const icon = itemEl.dataset.icon || '';
  // Switch viz panes
  const pane = document.getElementById(paneId);
  if (pane) {{
    pane.querySelectorAll('.vterm-viz-pane').forEach(vp => {{
      vp.style.display = vp.dataset.viz === viz ? '' : 'none';
    }});
    if (viz === 'graph') {{
      const kgEl = pane.querySelector('[id^="kgw-"]');
      if (kgEl && kgEl._kgWidget) {{
        try {{ if(kgEl._kgWidget.cy) kgEl._kgWidget.cy.fit(); }} catch(e) {{}}
      }}
    }}
  }}
  // Update tab icon
  const mainBtn = ftab.querySelector('.vterm-ftab-main');
  if (mainBtn && icon) {{
    const fname = mainBtn.dataset.filename || '';
    mainBtn.textContent = icon + (fname ? ' ' + fname : '');
  }}
  // Mark active item
  ftab.querySelectorAll('.vterm-viz-ditem').forEach(it => {{
    it.classList.toggle('active', it.dataset.viz === viz);
  }});
  // Close dropdown
  const drop = ftab.querySelector('.vterm-viz-dropdown');
  if (drop) drop.style.display = 'none';
}}

// Close dropdowns when clicking outside
document.addEventListener('click', function(e) {{
  if (!e.target.closest('.vterm-ftab')) {{
    document.querySelectorAll('.vterm-viz-dropdown').forEach(d => {{ d.style.display = 'none'; }});
  }}
}}, true);

// ── Navigation (pure client-side) ─────────────────────────────────────────
function showStep(idx) {{
  if (idx < 0 || idx >= STEPS_DATA.length) return;
  currentIndex = idx;
  history.replaceState(null, '', '#step-' + idx);
  // Reset KG viz state — each step has a fresh DOM, so the old iframe is gone
  _kgTrajPane  = null;
  _kgTrajFrame = null;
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
  // Promote leading h1 from slide content into the step-title header (avoids
  // having two title-level elements stacked at the top of a slide step).
  if (step.step_type === 'slide') {{
    const h1 = c.querySelector('#step-body h1');
    if (h1) {{ c.querySelector('.step-title').textContent = h1.textContent; h1.remove(); }}
  }}
  if (step.step_type === 'command') {{
    initTerminalUI(idx, execMode, step.cmd_output || '', step.step_command || '');
    if (autoExec) runCmd(idx);
  }}
  _postRender(c);
  _updateNav(idx);
}}

function gotoSection(sectionId) {{
  // Find first non-checkpoint step in the section so we land on a visible nav item
  const idx = STEPS_DATA.findIndex(s => s.section_id === sectionId && s.step_type !== 'checkpoint');
  if (idx !== -1) showStep(idx);
  else {{
    const fallback = STEPS_DATA.findIndex(s => s.section_id === sectionId);
    if (fallback !== -1) showStep(fallback);
  }}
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
    else if (msg.type === 'viz_update') vizUpdate(msg);
    else if (msg.type === 'viz_data')   vizData(msg);
    else if (msg.type === 'viz_error')  vizError(msg);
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
    }}
  }}
  document.querySelectorAll('#exec-mode-toggle button').forEach(b => {{
    b.className = b.dataset.mode === mode
      ? (mode === 'online' ? 'active' : mode === 'cached' ? 'active-cached' : 'active-offline')
      : '';
  }});
}}

function setAutoExec(val) {{
  autoExec = val;
  const toggle = document.getElementById('autoexec-toggle');
  if (toggle) toggle.className = 'autoexec-toggle' + (val ? ' on' : '');
  const cb = document.getElementById('autoexec-cb');
  if (cb) cb.checked = val;
  if (val && currentIndex >= 0) {{
    const step = STEPS_DATA[currentIndex];
    if (step && step.step_type === 'command') runCmd(currentIndex);
  }}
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

  // Clamp mode to allowed for this step — read from STEPS_DATA to avoid
  // HTML-attribute double-quote encoding issues with embedded JSON.
  const _sd = (typeof STEPS_DATA !== 'undefined' && STEPS_DATA[idx]) ? STEPS_DATA[idx] : null;
  const allowed = (_sd && _sd.allowed_modes) ? _sd.allowed_modes : ['offline'];
  if (!allowed.includes(mode)) mode = 'offline';

  shell.dataset.mode = mode;
  shell.dataset.cachedOutput = cachedOutput || '';
  shell.dataset.command = command || '';

  // ── Command editability ──────────────────────────────────
  const cmdEl = document.getElementById('cmd-text-' + idx);
  if (cmdEl) {{
    cmdEl.contentEditable = (mode === 'online') ? 'true' : 'false';
    // Enter key → run
    if (!cmdEl._keyhandler) {{
      cmdEl._keyhandler = e => {{ if (e.key === 'Enter') {{ e.preventDefault(); runCmd(idx); }} }};
      cmdEl.addEventListener('keydown', cmdEl._keyhandler);
    }}
  }}

  // ── Run button label ─────────────────────────────────────
  const runBtn = document.getElementById('run-btn-' + idx);
  if (runBtn) {{
    runBtn.classList.remove('running');
    runBtn.innerHTML = '<span class="run-spinner"></span>&#9654;';
    runBtn.title = mode === 'offline' ? 'Show pre-recorded output (Enter)'
                 : mode === 'cached'  ? 'Run with fixture (Enter)'
                 :                      'Run live (Enter)';
    runBtn.onclick = () => runCmd(idx);
  }}
}}

function setStepMode(idx, mode) {{
  const shell = document.getElementById('shell-' + idx);
  if (!shell) return;
  const step = STEPS_DATA[idx];
  initTerminalUI(idx, mode, (step && step.cmd_output) || '', shell.dataset.command);
  // If xterm output is already visible, re-run with new mode
  const tc = document.getElementById('term-' + idx);
  if (tc && tc.style.display !== 'none') runCmd(idx);
}}

function runCmd(idx) {{
  const shell = document.getElementById('shell-' + idx);
  if (!shell) return;
  const runBtn = document.getElementById('run-btn-' + idx);
  const termContainer = document.getElementById('term-' + idx);
  if (!termContainer) return;

  // Reveal output area (hidden until first run)
  const vTermOut = document.getElementById('vterm-out-' + idx);
  if (vTermOut) vTermOut.style.removeProperty('display');
  // Reveal terminal area
  termContainer.style.display = 'block';

  // Hide exit/ref badges and reset run button before each run
  const exitBadge = document.getElementById('exit-' + idx);
  if (exitBadge) {{ exitBadge.style.display = 'none'; }}
  const refBadge = document.getElementById('ref-' + idx);
  if (refBadge) {{ refBadge.style.display = 'none'; }}
  if (runBtn) runBtn.classList.remove('running');

  // Dispose previous xterm instance if any
  if (terms[idx]) {{ try {{ terms[idx].dispose(); }} catch(e) {{}} delete terms[idx]; }}

  // Read pre-recorded output directly from STEPS_DATA (not from shell.dataset)
  // so that newlines are never lost through DOM attribute serialisation.
  const stepData = (typeof STEPS_DATA !== 'undefined' && STEPS_DATA[idx]) ? STEPS_DATA[idx] : null;

  const mode = shell.dataset.mode || 'offline';

  // ── Offline replay: use a plain <pre> for reliable multiline display ──────
  // xterm is reserved for live streaming (online / cached + WS connected).
  if (mode === 'offline') {{
    termContainer.innerHTML = '';
    const pre = document.createElement('pre');
    pre.className = 'term-pre-offline';
    pre.textContent = (stepData && stepData.cmd_output) || '(no output)';
    termContainer.appendChild(pre);
    if (runBtn) runBtn.classList.remove('running');
    _showExitBadge(idx, 0);
    return;
  }}

  // ── Online / cached: stream via WebSocket or fall back to <pre> replay ────
  // Defer xterm init to next frame so the browser has laid out the container.
  requestAnimationFrame(() => {{
    if (mode === 'online' || mode === 'cached') {{
      if (_wsConnected) {{
        const t = _makeTerminal();
        if (t) {{
          const fitAddon = window.FitAddon ? new FitAddon.FitAddon() : null;
          if (fitAddon) t.loadAddon(fitAddon);
          t.open(termContainer);
          if (fitAddon) fitAddon.fit();
          terms[idx] = t;
        }}
        if (runBtn) runBtn.classList.add('running');
        const cmdEl = document.getElementById('cmd-text-' + idx);
        const cmd = (cmdEl ? cmdEl.textContent : shell.dataset.command).trim();
        wsSend('mode:' + mode);
        wsSend('exec_stream:' + idx + ':' + cmd);
        return;
      }}
      // No live server — warn and fall back to pre-recorded output
      const existingWarn = document.getElementById('ws-warn-' + idx);
      if (!existingWarn) {{
        const w = document.createElement('div');
        w.id = 'ws-warn-' + idx;
        w.style.cssText = 'padding:0.4rem 1rem;font-size:0.75rem;color:var(--yellow);background:rgba(251,191,36,0.08);border-bottom:1px solid var(--border);';
        w.textContent = mode === 'online'
          ? '\u26a0\ufe0f No live server \u2014 replaying pre-recorded output. Run locally to use \u26a1 Live mode.'
          : '\u26a0\ufe0f No live server \u2014 replaying pre-recorded output. Start the tutorial server to use \U0001F4BE Cached mode.';
        termContainer.insertBefore(w, termContainer.firstChild);
      }}
    }}
    // Fallback: pre-recorded output as <pre>
    termContainer.innerHTML = '';
    const pre = document.createElement('pre');
    pre.className = 'term-pre-offline';
    pre.textContent = (stepData && stepData.cmd_output) || '(no output)';
    termContainer.appendChild(pre);
    if (runBtn) runBtn.classList.remove('running');
    _showExitBadge(idx, 0);
  }});  // end requestAnimationFrame
}}

function writeChunk(msg) {{
  const t = terms[msg.step_index];
  if (t) t.write(msg.data.replace(/\\n/g, '\\r\\n'));
}}

function cmdDone(msg) {{
  const runBtn = document.getElementById('run-btn-' + msg.step_index);
  if (runBtn) runBtn.classList.remove('running');
  _showExitBadge(msg.step_index, msg.exit_code);
  if (msg.reference_match) _showRefBadge(msg.step_index, msg.reference_match);
  // ── Inline artifact panel (live output_file) ─────────────────────────────
  // artifact_html is a <div class="vterm-live-file"> element that contains:
  //   - a <template class="vterm-live-tab"> with the split-button tab HTML
  //   - the viz panes as direct children (injected into vterm-out-pane)
  if (msg.artifact_html) {{
    const idx = msg.step_index;
    const outId = 'vterm-out-' + idx;
    const out = document.getElementById(outId);
    const tmp = document.createElement('div');
    tmp.innerHTML = msg.artifact_html;
    const filePane = tmp.querySelector('.vterm-live-file');
    if (out && filePane) {{
      const view = filePane.dataset.view || 'file-0';
      const paneId = filePane.dataset.paneId || (outId + '-' + view);
      filePane.id = paneId;
      filePane.className = 'vterm-out-pane';
      filePane.style.display = 'none';
      filePane.dataset.view = view;
      filePane.removeAttribute('data-label');
      filePane.removeAttribute('data-pane-id');
      // Inject split-button tab from embedded <template>
      const ftabs = document.getElementById('vterm-ftabs-' + idx);
      if (ftabs) {{
        const tpl = filePane.querySelector('template.vterm-live-tab');
        let tabEl;
        if (tpl) {{
          tabEl = tpl.content.firstElementChild
            ? tpl.content.firstElementChild.cloneNode(true)
            : null;
          tpl.remove();
        }} else {{
          // Fallback: plain button
          tabEl = document.createElement('button');
          tabEl.className = 'vterm-out-tab';
          tabEl.dataset.view = view;
          tabEl.innerHTML = filePane.dataset.label || '&#x1F4C4; output';
          tabEl.addEventListener('click', () => vtermTab(outId, view));
        }}
        if (tabEl) {{
          const existing = ftabs.querySelector('[data-view="' + view + '"]');
          if (existing) existing.replaceWith(tabEl); else ftabs.appendChild(tabEl);
        }}
      }}
      // Add or replace the content pane
      const existing_pane = document.getElementById(paneId);
      if (existing_pane) existing_pane.replaceWith(filePane); else out.appendChild(filePane);
      // Re-run inline scripts (KGWidget init)
      filePane.querySelectorAll('script').forEach(s => {{
        const n = document.createElement('script'); n.textContent = s.textContent; s.replaceWith(n);
      }});
      // Auto-switch to the new file tab
      vtermTab(outId, view);
    }} else {{
      // Fallback for steps without vterm-output
      const stepBody = document.getElementById('step-body');
      if (stepBody && tmp.firstElementChild) {{
        const existing = stepBody.querySelector('.vterm-out-pane, .af-panel, .output-file-artifact');
        if (existing) existing.replaceWith(tmp.firstElementChild);
        else stepBody.appendChild(tmp.firstElementChild);
      }}
    }}
  }}
}}

function _showExitBadge(idx, exitCode) {{
  const badge = document.getElementById('exit-' + idx);
  if (!badge) return;
  badge.style.display = 'inline';
  if (exitCode === 0) {{
    badge.className = 'exit-badge ok';
    badge.textContent = '\u2713 exit 0';
  }} else {{
    badge.className = 'exit-badge err';
    badge.textContent = '\u2717 exit ' + exitCode;
  }}
}}

function _showRefBadge(idx, match) {{
  const badge = document.getElementById('ref-' + idx);
  if (!badge) return;
  badge.style.display = 'inline';
  if (match === 'exact') {{
    badge.className = 'ref-badge exact';
    badge.title = 'Output matches pre-recorded reference exactly';
    badge.textContent = '\u2714 matches reference';
  }} else if (match === 'partial') {{
    badge.className = 'ref-badge partial';
    badge.title = 'Expected output substring found — full output differs from reference';
    badge.textContent = '\u007e partial match';
  }} else if (match === 'none') {{
    badge.className = 'ref-badge none';
    badge.title = 'Output does not match reference — may indicate a regression';
    badge.textContent = '\u2717 differs from reference';
  }}
  // 'no_ref' → leave hidden
}}

// ── Live KG viz (WebSocket pipeline: filter panel → kg_viz: → viz_update/viz_data) ────
// _kgTrajPane:  the wrapper div (created on first viz_update)
// _kgTrajFrame: the <iframe srcdoc="..."> inside it
let _kgTrajPane  = null;
let _kgTrajFrame = null;

// vizUpdate: first render — server sends full HTML.
// Inject an <iframe srcdoc="..."> into the step body (or replace existing).
function vizUpdate(msg) {{
  const paneId = msg.pane_id || 'kg-traj';
  const html   = msg.html || '';
  if (!html) return;
  // Build or reuse the wrapper pane
  let pane = document.getElementById(paneId);
  if (!pane) {{
    pane = document.createElement('div');
    pane.id = paneId;
    pane.className = 'kg-traj-pane';
    pane.style.cssText = 'margin-top:.5rem;border-radius:6px;overflow:hidden;height:520px;position:relative';
    // Insert after step-body content, or at bottom of step-body
    const body = document.getElementById('step-body');
    if (body) body.appendChild(pane);
  }}
  // (Re-)create the iframe — D3 boots fresh inside it
  const safe = html.replace(/"/g, '&quot;');
  pane.innerHTML = `<iframe id="${{paneId}}-frame" srcdoc="${{safe}}"
    style="width:100%;height:100%;border:none" allowfullscreen></iframe>
    <div id="${{paneId}}-badge" style="position:absolute;top:4px;right:8px;
      font-size:.68rem;color:#64748b;pointer-events:none"></div>`;
  _kgTrajPane  = pane;
  _kgTrajFrame = document.getElementById(paneId + '-frame');
  _updateVizBadge(msg);
  // Render or update the filter panel above the iframe
  _renderKgFilterPanel(paneId, msg.available_agents || [], msg.query || {{}});
}}

// vizData: subsequent filter changes — server sends chart data JSON only.
// The iframe already has D3 loaded — just postMessage new data.
function vizData(msg) {{
  if (!_kgTrajFrame) {{
    // Race condition or session resume: iframe was lost (e.g. step navigation).
    // Force a full render by resending without _has_chart so server sends viz_update.
    kgVizQuery({{}});
    return;
  }}
  if (!msg.data) {{
    // Empty result after filter — show "no records" inside existing iframe
    _kgTrajFrame.contentWindow.postMessage(
      {{type: 'mas_chart_update', data: null}}, '*'
    );
    const badge = document.getElementById((msg.pane_id||'kg-traj') + '-badge');
    if (badge) {{ badge.textContent = '0 records'; badge.style.color = '#64748b'; }}
    return;
  }}
  _kgTrajFrame.contentWindow.postMessage(
    {{type: 'mas_chart_update', data: msg.data}}, '*'
  );
  // Keep filter panel agent list up to date
  if (msg.available_agents) _syncFilterAgents(msg.pane_id || 'kg-traj', msg.available_agents);
  _updateVizBadge(msg);
}}

// vizError: display error badge on the pane
function vizError(msg) {{
  const paneId = msg.pane_id || 'kg-traj';
  const badge = document.getElementById(paneId + '-badge');
  if (badge) {{
    badge.textContent = '\u26a0 ' + (msg.message || 'error');
    badge.style.color = '#ef4444';
  }} else {{
    console.warn('[kg_viz] error:', msg.message);
  }}
}}

function _updateVizBadge(msg) {{
  const paneId = (msg.pane_id || 'kg-traj') + '-badge';
  const badge = document.getElementById(paneId);
  if (!badge || msg.record_count == null) return;
  badge.textContent = msg.record_count + ' records';
  badge.style.color = '#64748b';
}}

// kgVizQuery: send a FacetQuery to the server.
// transformState: JS object compatible with FacetQuery fields + optional
//   agent_ids, call_types, session_id, time_range.
// If the iframe is already loaded, adds "_has_chart: true" so the server
// returns lightweight viz_data instead of full HTML.
function kgVizQuery(transformState) {{
  if (!_wsConnected) return;
  const payload = Object.assign({{}}, transformState);
  if (_kgTrajFrame) payload._has_chart = true;
  wsSend('kg_viz:' + JSON.stringify(payload));
}}

// ── KG Filter Panel ──────────────────────────────────────────────────────
// Rendered above the trajectory iframe; agent checkboxes populated from
// viz_update msg.available_agents.
const _KG_CALL_TYPES = ['AgentCall','LLMCall','ToolCall','ProcessingCall','MemoryCall','ThinkingCall'];

function _renderKgFilterPanel(paneId, availableAgents, currentQuery) {{
  const body = document.getElementById('step-body');
  if (!body) return;
  const panelId = paneId + '-filter';
  let panel = document.getElementById(panelId);
  const isNew = !panel;
  if (isNew) {{
    panel = document.createElement('div');
    panel.id = panelId;
    panel.style.cssText = [
      'background:#0f1520;border:1px solid #1e2940;border-radius:6px',
      'padding:.55rem .8rem;margin-top:.75rem;margin-bottom:.25rem',
      'display:flex;flex-wrap:wrap;gap:.35rem .7rem;align-items:center',
      'font-size:.76rem;color:#94a3b8',
    ].join(';');
    // Insert BEFORE the trajectory pane
    const tpane = document.getElementById(paneId);
    if (tpane) body.insertBefore(panel, tpane);
    else body.appendChild(panel);
  }}

  const selAgents = (currentQuery && currentQuery.agent_ids) ? new Set(currentQuery.agent_ids) : null;
  const selTypes  = (currentQuery && currentQuery.call_types)  ? new Set(currentQuery.call_types)  : null;

  const agentHtml = (availableAgents || []).map(a => {{
    const chk = (!selAgents || selAgents.has(a)) ? 'checked' : '';
    return `<label style="display:flex;align-items:center;gap:3px;cursor:pointer;white-space:nowrap">
      <input type="checkbox" class="kg-f-agent" value="${{a}}" ${{chk}}
             style="accent-color:var(--accent,#6366f1);cursor:pointer"> ${{a}}
    </label>`;
  }}).join('');

  const typeHtml = _KG_CALL_TYPES.map(ct => {{
    const chk = (!selTypes || selTypes.has(ct)) ? 'checked' : '';
    const short = ct.replace('Call','').replace('Query','');
    return `<label style="display:flex;align-items:center;gap:3px;cursor:pointer;white-space:nowrap"
             title="${{ct}}">
      <input type="checkbox" class="kg-f-type" value="${{ct}}" ${{chk}}
             style="accent-color:var(--accent,#6366f1);cursor:pointer"> ${{short}}
    </label>`;
  }}).join('');

  panel.innerHTML = `
    <span style="color:#475569;font-weight:600;font-size:.7rem;letter-spacing:.04em">FILTER</span>
    ${{agentHtml ? `<span style="color:#1e2940;margin:0 .2rem">│</span>${{agentHtml}}` : ''}}
    <span style="color:#1e2940;margin:0 .2rem">│</span>
    ${{typeHtml}}
    <button onclick="_applyKgFilter('${{paneId}}')"
      style="margin-left:auto;padding:.2rem .65rem;background:var(--accent,#6366f1);color:#fff;
             border:none;border-radius:4px;cursor:pointer;font-size:.75rem">Apply</button>
    <button onclick="_resetKgFilter('${{paneId}}')"
      style="padding:.2rem .55rem;background:#161b27;color:#64748b;
             border:1px solid #1e2940;border-radius:4px;cursor:pointer;font-size:.75rem">Reset</button>`;
}}

function _syncFilterAgents(paneId, availableAgents) {{
  // Non-destructively update the agent list if new agents appear
  const panel = document.getElementById(paneId + '-filter');
  if (!panel) return;
  const existing = new Set([...panel.querySelectorAll('.kg-f-agent')].map(el => el.value));
  const added = (availableAgents || []).filter(a => !existing.has(a));
  if (!added.length) return;
  const agentZone = panel.querySelector('.kg-f-agent');
  if (!agentZone) return;
  const container = agentZone.closest('div') || panel;
  added.forEach(a => {{
    const lbl = document.createElement('label');
    lbl.style.cssText = 'display:flex;align-items:center;gap:3px;cursor:pointer;white-space:nowrap';
    lbl.innerHTML = `<input type="checkbox" class="kg-f-agent" value="${{a}}" checked
      style="accent-color:var(--accent,#6366f1);cursor:pointer"> ${{a}}`;
    container.insertBefore(lbl, container.querySelector('button'));
  }});
}}

function _applyKgFilter(paneId) {{
  const panel = document.getElementById(paneId + '-filter');
  if (!panel) {{ kgVizQuery({{}}); return; }}
  const agents = [...panel.querySelectorAll('.kg-f-agent:checked')].map(el => el.value);
  const types  = [...panel.querySelectorAll('.kg-f-type:checked')].map(el => el.value);
  const all_agents = [...panel.querySelectorAll('.kg-f-agent')].length;
  const all_types  = _KG_CALL_TYPES.length;
  const state = {{}};
  // Only send the filter if it's actually restricting (not "all checked")
  if (agents.length && agents.length < all_agents) state.agent_ids = agents;
  if (types.length  && types.length  < all_types)  state.call_types = types;
  kgVizQuery(state);
}}

function _resetKgFilter(paneId) {{
  const panel = document.getElementById(paneId + '-filter');
  if (panel) panel.querySelectorAll('input[type=checkbox]').forEach(el => el.checked = true);
  kgVizQuery({{}});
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

// ── Post-render hooks (mermaid, graphviz, katex, hljs, cytoscape) ────────
function _postRender(c) {{
  if (window.mermaid) {{
    c.querySelectorAll('.mermaid').forEach(el => mermaid.run({{nodes: [el]}}));
  }}
  if (window.Viz) {{
    Viz.instance().then(viz => {{
      c.querySelectorAll('.graphviz').forEach(el => {{
        try {{
          const svg = viz.renderSVGElement(el.dataset.dot);
          el.innerHTML = ''; el.appendChild(svg);
        }} catch(err) {{ el.textContent = 'Graphviz error: ' + err; }}
      }});
    }}).catch(err => console.error('Viz load error:', err));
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
  // Init Cytoscape graphs in all visible viz panes
  c.querySelectorAll('.viz-pane.viz-tab-active, .artifact-kg-graph').forEach(pane => {{
    _initCytoIfNeeded(pane);
  }});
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

// ── Viz plugin tab switching ──────────────────────────────────────────────
function vizTab(btn) {{
  const panel = btn.closest('.viz-panel');
  if (!panel) return;
  const target = btn.dataset.target;
  panel.querySelectorAll('.viz-tab').forEach(b =>
    b.classList.toggle('viz-tab-active', b === btn));
  panel.querySelectorAll('.viz-pane').forEach(p => {{
    const show = p.dataset.viz === target;
    p.style.display = show ? '' : 'none';
    p.classList.toggle('viz-tab-active', show);
    // Lazy-init Cytoscape graph when its tab becomes visible
    if (show) _initCytoIfNeeded(p);
  }});
}}

// ── Cytoscape.js graph initialisation ────────────────────────────────────
function _initCy(uid, elements, layout) {{
  const el = document.getElementById('cy-' + uid);
  if (!el || !window.cytoscape) return;
  el.dataset.cyReady = '1';
  const isDark = document.documentElement.getAttribute('data-theme') !== 'light';
  const cy = cytoscape({{
    container: el,
    elements: elements,
    style: [
      {{
        selector: 'node',
        style: {{
          'background-color': 'data(bg)',
          'color': 'data(color)',
          'label': 'data(label)',
          'width': 'data(size)',
          'height': 'data(size)',
          'font-size': '9px',
          'text-valign': 'center',
          'text-halign': 'center',
          'text-wrap': 'wrap',
          'text-max-width': '60px',
          'border-width': 1,
          'border-color': isDark ? '#334155' : '#cbd5e1',
          'text-outline-width': 1,
          'text-outline-color': isDark ? '#0a0a0f' : '#ffffff',
        }}
      }},
      {{
        selector: 'edge',
        style: {{
          'width': 1,
          'line-color': isDark ? '#334155' : '#94a3b8',
          'target-arrow-color': isDark ? '#475569' : '#64748b',
          'target-arrow-shape': 'triangle',
          'curve-style': 'bezier',
          'label': 'data(label)',
          'font-size': '7px',
          'color': isDark ? '#64748b' : '#94a3b8',
          'text-background-color': isDark ? '#0a0a0f' : '#f7f7f9',
          'text-background-opacity': 0.85,
        }}
      }},
      {{
        selector: 'node:selected',
        style: {{
          'border-color': 'var(--accent)',
          'border-width': 2,
        }}
      }}
    ],
    layout: {{
      name: layout === 'cose' ? 'cose-bilkent' : layout,
      animate: false,
      randomize: false,
      nodeDimensionsIncludeLabels: true,
      quality: 'proof',
      padding: 20,
    }},
    wheelSensitivity: 0.25,
  }});
  // Click node → show detail
  const detailEl = document.getElementById('cy-detail-' + uid);
  if (detailEl) {{
    cy.on('tap', 'node', function(evt) {{
      const d = evt.target.data();
      try {{
        const parsed = JSON.parse(d.tooltip || '{{}}');
        detailEl.querySelector('.cy-detail-pre').textContent =
          JSON.stringify(parsed, null, 2);
      }} catch(e) {{
        detailEl.querySelector('.cy-detail-pre').textContent = d.tooltip || '';
      }}
    }});
  }}
}}

function _initCytoIfNeeded(pane) {{
  if (!pane) return;
  pane.querySelectorAll('script').forEach(s => {{
    if (s.dataset.cyExecuted) return;
    s.dataset.cyExecuted = '1';
    const n = document.createElement('script');
    n.textContent = s.textContent;
    s.replaceWith(n);
  }});
  // Also process any pending cy-canvas that has data-cy-pending
  pane.querySelectorAll('.cy-canvas[data-cy-pending]').forEach(el => {{
    try {{
      const d = JSON.parse(el.dataset.cyPending);
      delete el.dataset.cyPending;
      if (window._initCy) _initCy(d.uid, d.elements, d.layout);
    }} catch(e) {{}}
  }});
}}

connect();
// Restore step from URL hash on load (e.g. after refresh or direct link)
(function() {{
  const m = location.hash.match(/^#step-([0-9]+)$/);
  if (m) {{
    const idx = parseInt(m[1], 10);
    if (idx >= 0 && idx < STEPS_DATA.length) showStep(idx);
  }}
}})();
document.addEventListener('keydown', (e) => {{
  if (e.target.tagName === 'INPUT' || e.target.isContentEditable) return;
  if (e.key === 'ArrowRight' || e.key === ' ') {{
    e.preventDefault();
    showStep(currentIndex + 1);
  }} else if (e.key === 'ArrowLeft') {{
    e.preventDefault();
    if (currentIndex <= 0) {{
      // Go back to the title / welcome screen
      currentIndex = -1;
      const w = document.getElementById('welcome');
      if (w) w.style.display = '';
      const c = document.getElementById('content');
      if (c) c.innerHTML = '';
      _updateNav(-1);
    }} else {{
      showStep(currentIndex - 1);
    }}
  }}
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
            f'<span class="sec-num">{sec["id"].split("-")[0]}</span>{sec["title"]}</div>'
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


_EXT_TYPE_MAP: dict[str, str] = {
    ".json":    "json",
    ".jsonl":   "jsonl",
    ".svg":     "svg",
    ".html":    "html-embed",
    ".htm":     "html-embed",
    ".ipynb":   "ipynb",
    ".csv":     "csv",
    ".parquet": "table",
    ".txt":     "text",
    ".md":      "text",
}


def _infer_artifact_type(path: str) -> str:
    """Infer an artifact type from a file-path extension."""
    from pathlib import Path as _P
    return _EXT_TYPE_MAP.get(_P(path).suffix.lower(), "text")


def _viz_tabs_for_type(art_type: str) -> list:
    """Return list of (viz_id, label, is_default) for a given artifact type."""
    if art_type in {"kg"}:
        return [("graph", "🔗 Graph", True), ("json", "{ } JSON", False), ("raw", "≡ Raw", False)]
    elif art_type in {"json"}:
        return [("json", "{ } JSON", True), ("raw", "≡ Raw", False)]
    elif art_type in {"otel", "events", "jsonl"}:
        return [("events", "⚡ Events", True), ("raw", "≡ Raw", False)]
    elif art_type in {"svg"}:
        return [("svg", "🖼 SVG", True), ("raw", "≡ Raw", False)]
    elif art_type in {"html", "html-embed"}:
        return [("preview", "🌐 Preview", True), ("raw", "≡ Raw", False)]
    else:
        return [("raw", "≡ Raw", True)]


def _render_file_tab_btn(filename: str, pane_id: str, output_id: str, view: str, vtabs: list) -> str:
    """Render the split-button file tab for the output tab strip.

    If there is only one viz option, renders a plain button.  With multiple
    viz options the tab becomes a split button: left side switches to the pane
    (default viz), right side (▾) opens a dropdown to pick a different viz.
    The icon on the left side changes to reflect the currently-active viz.
    """
    default_icon = next((tlabel.split()[0] for _vid, tlabel, is_def in vtabs if is_def), "📄")

    if len(vtabs) <= 1:
        return (
            f'<button class="vterm-out-tab" data-view="{view}"'
            f' onclick="vtermTab(\'{output_id}\',\'{view}\')">'
            f'{default_icon} {filename}</button>'
        )

    drop_items = "".join(
        f'<button class="vterm-viz-ditem{" active" if is_def else ""}"'
        f' data-viz="{vid}" data-icon="{tlabel.split()[0]}"'
        f' onclick="vtermVizDrop(this)">{tlabel}</button>'
        for vid, tlabel, is_def in vtabs
    )
    return (
        f'<div class="vterm-ftab" data-view="{view}" data-pane-id="{pane_id}">'
        f'<button class="vterm-ftab-main" data-filename="{filename}"'
        f' onclick="vtermTab(\'{output_id}\',\'{view}\')">'
        f'{default_icon} {filename}</button>'
        f'<button class="vterm-ftab-arrow" onclick="vtermToggleDrop(this)"'
        f' aria-label="View options">&#x25BE;</button>'
        f'<div class="vterm-viz-dropdown" style="display:none">{drop_items}</div>'
        f'</div>'
    )


def _render_file_pane_inner(pane_id: str, content: str, art_type: str, viz_config=None) -> str:
    """Render the inner HTML of a file output pane (viz panes only).

    The viz selector is now a dropdown on the split-button file tab in the
    tab strip — this function only renders the switchable content panes.
    ``pane_id`` is recorded in the parent pane's id attribute so that
    ``vtermVizDrop`` can find the panes when a dropdown item is clicked.
    """
    import json as _json
    from mas.lab.tutorial.renderers import render_artifact

    vtabs = _viz_tabs_for_type(art_type)

    viz_panes = []
    for vid, _tlabel, is_def in vtabs:
        hidden = "" if is_def else ' style="display:none"'
        if vid == "graph":
            try:
                from mas.lab.tutorial.renderers import kg_graph_renderer as _kgr_mod
                _gp: dict = {}
                if viz_config and hasattr(viz_config, 'params') and viz_config.params:
                    _gp = dict(viz_config.params.get('kg-graph', {}))
                _gp.setdefault('filterStyle', 'layered')
                _gp.setdefault('panelMode', 'open')
                inner = _kgr_mod.render(content, None, _gp)
            except Exception:
                inner = '<p style="color:var(--text-dim);padding:1rem">KG render failed</p>'
            viz_panes.append(f'<div class="vterm-viz-pane" data-viz="graph"{hidden}>{inner}</div>')
        elif vid == "json":
            try:
                pretty = _json.dumps(_json.loads(content), indent=2, ensure_ascii=False)
            except Exception:
                pretty = content
            safe = pretty.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            viz_panes.append(f'<div class="vterm-viz-pane vterm-viz-json" data-viz="json"{hidden}><pre>{safe}</pre></div>')
        elif vid in ("events", "otel"):
            try:
                inner = render_artifact(art_type, content, None, viz_config=viz_config)
            except Exception:
                inner = '<p style="padding:1rem">render failed</p>'
            viz_panes.append(f'<div class="vterm-viz-pane" data-viz="events"{hidden}>{inner}</div>')
        elif vid == "svg":
            viz_panes.append(f'<div class="vterm-viz-pane" data-viz="svg"{hidden}>{content}</div>')
        elif vid == "preview":
            safe_src = content.replace('"', '&quot;')
            viz_panes.append(
                f'<div class="vterm-viz-pane" data-viz="preview"{hidden} style="height:400px">'
                f'<iframe srcdoc="{safe_src}" style="width:100%;height:100%;border:none"></iframe>'
                f'</div>'
            )
        else:  # raw
            safe = content.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            viz_panes.append(f'<div class="vterm-viz-pane vterm-viz-raw" data-viz="raw"{hidden}><pre>{safe}</pre></div>')

    return "".join(viz_panes)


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

        if step.output_file:
            # ── Shell cell with tabbed output section ───────────────────────
            # Output area replaces the bare xterm-container with a tab strip:
            # [stdout | 🔗 filename ▾]  — file tab is a split button.
            art_type = step.output_file_type or _infer_artifact_type(step.output_file)
            filename = step.output_file.split("/")[-1]
            vtabs = _viz_tabs_for_type(art_type)
            pane_id = "vterm-out-{STEP_IDX}-file-0"

            if result.output_file_content:
                file_tab_btn = _render_file_tab_btn(
                    filename, pane_id, "vterm-out-{STEP_IDX}", "file-0", vtabs
                )
                file_pane = (
                    f'<div class="vterm-out-pane" data-view="file-0"'
                    f' id="vterm-out-{{STEP_IDX}}-file-0" style="display:none">'
                    + _render_file_pane_inner(pane_id, result.output_file_content, art_type, step.viz)
                    + '</div>'
                )
            else:
                file_tab_btn = ""
                file_pane = ""

            parts.append(
                f'<div class="vscode-terminal" id="shell-{{STEP_IDX}}"'
                f' data-allowed-modes="{{ALLOWED_MODES}}">'
                f'<div class="vtab-bar">'
                f'<div class="vtab-title">'
                f'<span class="vtab-icon">&#x26a1;</span>'
                f'<span>bash</span>'
                f'</div>'
                f'</div>'
                f'<div class="vprompt-row">'
                f'<span class="vprompt-ps1">$</span>'
                f'<div class="vprompt-cmd" id="cmd-text-{{STEP_IDX}}" contenteditable="false"'
                f' spellcheck="false">{safe_cmd}</div>'
                f'<span class="exit-badge" id="exit-{{STEP_IDX}}"></span>'
                f'<span class="ref-badge"  id="ref-{{STEP_IDX}}"></span>'
                f'<button class="vprompt-run" id="run-btn-{{STEP_IDX}}" onclick="runCmd({{STEP_IDX}})"'
                f' title="Run (Enter)">'
                f'<span class="run-spinner"></span>&#9654;</button>'
                f'</div>'
                # Output section with tab strip (replaces plain xterm-container)
                f'<div class="vterm-output" id="vterm-out-{{STEP_IDX}}" style="display:none">'
                f'<div class="vterm-out-tabs">'
                f'<button class="vterm-out-tab active" data-view="stdout"'
                f' onclick="vtermTab(\'vterm-out-{{STEP_IDX}}\',\'stdout\')">stdout</button>'
                f'<span class="vterm-out-sep">Artifacts</span>'
                f'<div class="vterm-out-file-tabs" id="vterm-ftabs-{{STEP_IDX}}">'
                f'{file_tab_btn}'
                f'</div>'
                f'</div>'
                f'<div class="vterm-out-pane" data-view="stdout">'
                f'<div class="xterm-container" id="term-{{STEP_IDX}}"></div>'
                f'</div>'
                + file_pane +
                f'</div>'  # vterm-output
                f'</div>'  # vscode-terminal
            )
        else:
            # ── Simple shell cell (no output file) ──────────────────────────
            parts.append(
                f'<div class="vscode-terminal" id="shell-{{STEP_IDX}}"'
                f' data-allowed-modes="{{ALLOWED_MODES}}">'
                f'<div class="vtab-bar">'
                f'<div class="vtab-title">'
                f'<span class="vtab-icon">&#x26a1;</span>'
                f'<span>bash</span>'
                f'</div>'
                f'</div>'
                f'<div class="vprompt-row">'
                f'<span class="vprompt-ps1">$</span>'
                f'<div class="vprompt-cmd" id="cmd-text-{{STEP_IDX}}" contenteditable="false"'
                f' spellcheck="false">{safe_cmd}</div>'
                f'<span class="exit-badge" id="exit-{{STEP_IDX}}"></span>'
                f'<span class="ref-badge"  id="ref-{{STEP_IDX}}"></span>'
                f'<button class="vprompt-run" id="run-btn-{{STEP_IDX}}" onclick="runCmd({{STEP_IDX}})"'
                f' title="Run (Enter)">'
                f'<span class="run-spinner"></span>&#9654;</button>'
                f'</div>'
                f'<div class="xterm-container" id="term-{{STEP_IDX}}"></div>'
                f'</div>'
            )
        # {STEP_IDX} and {ALLOWED_MODES} are replaced in generate_index_html server-side

    elif step.type == StepType.ARTIFACT:
        try:
            from mas.lab.tutorial.renderers import render_artifact
            # artifact_data holds the full file content; result.output is
            # truncated to 2000 chars by engine._load_artifact — prefer
            # artifact_data as primary content for large artifacts (e.g. ipynb).
            _artifact_content = (
                result.artifact_data
                if isinstance(result.artifact_data, str) and result.artifact_data
                else result.output or ""
            )
            artifact_html = render_artifact(
                step.artifact_type or "text",
                _artifact_content,
                result.artifact_data,
                viz_config=step.viz,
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
        allowed = step.allowed_modes if hasattr(step, "allowed_modes") else ["offline"]
        # Ensure offline is always present
        if "offline" not in allowed:
            allowed = ["offline"] + [m for m in allowed if m != "offline"]
        allowed_json = _json.dumps(allowed)
        baked_html = (
            render_step_html(result)
            .replace("{STEP_IDX}", str(i))
            .replace("{ALLOWED_MODES}", allowed_json)
        )
        # For COMMAND steps that declare an artifact_path (legacy: separate
        # artifact file, not produced by this command), inject the artifact
        # renderer inline.  New steps should use output_file instead.
        if step.type == StepType.COMMAND and getattr(step, "artifact_path", ""):
            art_result = engine._load_artifact(sec, step)
            if not art_result.error:
                try:
                    from mas.lab.tutorial.renderers import render_artifact
                    _art_content = (
                        art_result.artifact_data
                        if isinstance(art_result.artifact_data, str) and art_result.artifact_data
                        else art_result.output or ""
                    )
                    art_html = render_artifact(
                        step.artifact_type or "text",
                        _art_content,
                        art_result.artifact_data,
                        viz_config=step.viz,
                    )
                    label = step.artifact_path.split("/")[-1]
                    baked_html += (
                        f'<details class="inline-artifact">'
                        f'<summary>\U0001f4c4 {label}</summary>'
                        f'<div class="inline-artifact-body">{art_html}</div>'
                        f'</details>'
                    )
                except Exception:
                    pass  # artifact rendering failure is non-fatal

        # For COMMAND steps with output_viz: render cached/expected output as
        # an inline artifact panel below the terminal.
        if step.type == StepType.COMMAND and getattr(step, "output_viz", None):
            oviz = step.output_viz
            out_content = result.output or step.expected_output or ""
            if out_content.strip():
                try:
                    from mas.lab.tutorial.renderers import render_artifact
                    oviz_html = render_artifact(
                        oviz.type or "json",
                        out_content,
                        None,
                        viz_config=oviz,
                    )
                    label = oviz.label or f"Output ({oviz.type or 'json'})"
                    baked_html += (
                        f'<details class="inline-artifact" open>'
                        f'<summary>\U0001f441 {label}</summary>'
                        f'<div class="inline-artifact-body">{oviz_html}</div>'
                        f'</details>'
                    )
                except Exception:
                    pass
        steps_data.append({
            "index": i,
            "title": step.title or step.type.value,
            "section_title": sec.title,
            "section_id": sec.id,
            "html": baked_html,
            "step_type": step.type.value,
            "step_command": step.command or "",
            "cmd_output": result.output or "",
            "output_file": step.output_file or "",
            "output_file_content": result.output_file_content or "",
            "allowed_modes": allowed,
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
