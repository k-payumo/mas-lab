"""Article renderer — generates a static, scrollable technical report.

Inspired by tfrere/research-article-template (HuggingFace) and Distill.pub.
Same scenario YAML as the interactive tutorial, but rendered as a linear,
readable article with:
- Sticky table of contents sidebar
- All steps pre-executed and rendered inline
- Figure/artifact numbering
- Reading-optimized typography (Inter, 700px column, 1.8 line-height)
- Section numbers as large watermarks
- Smooth scroll anchors

Usage:
    from mas.lab.tutorial.article_renderer import generate_article_html
    html = generate_article_html(engine)  # engine with all steps pre-executed
"""

from __future__ import annotations

from pathlib import Path

from mas.lab.tutorial.engine import StepResult, TutorialEngine
from mas.lab.tutorial.schema import Section, Step, StepType


def _load_widget_css() -> str:
    """Load widget CSS from content component if available, else empty."""
    try:
        css_path = Path(__file__).resolve().parent.parent.parent.parent.parent.parent / "content" / "src" / "mas" / "lab" / "content" / "themes" / "outshift.css"
        if css_path.exists():
            return css_path.read_text(encoding="utf-8")
    except Exception:
        pass
    return ""


# ---------------------------------------------------------------------------
# CSS — Article mode: reading-optimized, Distill-inspired
# ---------------------------------------------------------------------------

_ARTICLE_CSS = """\
/* ── Non-colour design tokens (theme-independent) ─────────────────────── */
:root {
  --mono: 'JetBrains Mono', 'Fira Code', 'SF Mono', monospace;
  --sans: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
  --radius: 10px;
  --col-width: 720px;
  --toc-width: 240px;
  color-scheme: dark;
}

/* ── Structural dark tokens — shared by all dark themes ──────────────── */
[data-theme="dark"],[data-theme="cisco-outshift-dark"] {
  --bg: #0a0a0f;
  --surface: #12121a;
  --surface2: #1a1a28;
  --surface3: #222233;
  --border: #2a2a3d;
  --text: #e0e0e8;
  --text-dim: #7a7a9a;
  --text-body: #c8c8d8;
  --green: #34d399;
  --yellow: #fbbf24;
  --red: #f87171;
  --magenta: #c084fc;
  --code-bg: #0d1117;
  --code-text: #c9d1d9;
  color-scheme: dark;
}

/* ── Structural light tokens — shared by all light themes ─────────────── */
[data-theme="light"],[data-theme="cisco-outshift-light"] {
  --bg: #f7f7f9;
  --surface: #ffffff;
  --surface2: #f0f0f5;
  --surface3: #e5e5ef;
  --border: #d0d0e0;
  --text: #1a1a2e;
  --text-dim: #6a6a8a;
  --text-body: #2e2e42;
  --green: #16a34a;
  --yellow: #c97a00;
  --red: #dc2626;
  --magenta: #9333ea;
  --code-bg: #f6f8fa;
  --code-text: #24292e;
  color-scheme: light;
}

/* ── Base dark (no brand) — neutral accent ──────────────────────────────── */
[data-theme="dark"] { --accent: #5e8fb8; --accent2: #6b5fa0; }
/* ── Base light (no brand) — neutral accent ─────────────────────────────── */
[data-theme="light"] { --accent: #3a6ea8; --accent2: #5a4fcf; }
/* ── Cisco Outshift dark brand (default) ───────────────────── */
[data-theme="cisco-outshift-dark"] { --accent: #00d4ff; --accent2: #6c63ff; }
/* ── Cisco Outshift light brand ───────────────────────────── */
[data-theme="cisco-outshift-light"] { --accent: #0066cc; --accent2: #5a4fcf; }

* { box-sizing: border-box; margin: 0; padding: 0; }
html { scroll-behavior: smooth; }
body {
  font-family: var(--sans); background: var(--bg); color: var(--text-body);
  line-height: 1.8; font-size: 16px;
}

/* === LAYOUT === */
.article-wrapper {
  display: flex; max-width: calc(var(--col-width) + var(--toc-width) + 120px);
  margin: 0 auto; padding: 0 2rem;
}

/* === TOC SIDEBAR === */
.toc-sidebar {
  width: var(--toc-width); position: sticky; top: 2rem; height: fit-content;
  max-height: calc(100vh - 4rem); overflow-y: auto; padding-right: 2rem;
  flex-shrink: 0;
}
.toc-sidebar::-webkit-scrollbar { width: 3px; }
.toc-sidebar::-webkit-scrollbar-thumb { background: var(--border); border-radius: 2px; }
.toc-title {
  font-size: 0.65rem; color: var(--accent); text-transform: uppercase;
  letter-spacing: 0.1em; font-weight: 700; margin-bottom: 1rem;
}
.toc-list { list-style: none; }
.toc-list li { margin-bottom: 0.4rem; }
.toc-list a {
  color: var(--text-dim); text-decoration: none; font-size: 0.78rem;
  font-weight: 500; display: block; padding: 0.2rem 0 0.2rem 0.8rem;
  border-left: 2px solid transparent; transition: all 0.2s;
}
.toc-list a:hover { color: var(--text); border-left-color: var(--border); }
.toc-list a.active { color: var(--accent); border-left-color: var(--accent); }
.toc-list .toc-sub {
  font-size: 0.72rem; padding-left: 1.4rem; color: var(--text-dim);
  opacity: 0.8;
}

/* === MAIN CONTENT COLUMN === */
.article-content {
  flex: 1; max-width: var(--col-width); padding: 3rem 0 6rem;
}

/* === HEADER / BANNER === */
.article-header {
  margin-bottom: 3rem; padding-bottom: 2rem; border-bottom: 1px solid var(--border);
}
.article-header h1 {
  font-size: 2.4rem; font-weight: 800; line-height: 1.2; margin-bottom: 0.8rem;
  background: linear-gradient(135deg, var(--text), var(--accent));
  -webkit-background-clip: text; -webkit-text-fill-color: transparent;
}
.article-header .subtitle {
  font-size: 1.05rem; color: var(--text-dim); line-height: 1.6; margin-bottom: 1.2rem;
}
.article-meta {
  display: flex; flex-wrap: wrap; gap: 1.5rem; font-size: 0.78rem; color: var(--text-dim);
}
.article-meta .meta-item { display: flex; align-items: center; gap: 0.4rem; }
.article-meta .meta-label { color: var(--accent); font-weight: 600; text-transform: uppercase;
                            font-size: 0.65rem; letter-spacing: 0.05em; }
.tag-list { display: flex; gap: 0.4rem; flex-wrap: wrap; }
.tag-pill {
  font-size: 0.65rem; padding: 0.15rem 0.5rem; border-radius: 8px;
  background: rgba(0,212,255,0.1); color: var(--accent); font-weight: 600;
}

/* === SECTIONS === */
.article-section {
  margin-bottom: 3.5rem; position: relative;
}
.section-anchor { position: absolute; top: -3rem; }
.section-header {
  display: flex; align-items: baseline; gap: 1rem; margin-bottom: 1.5rem;
  padding-bottom: 0.5rem; border-bottom: 1px solid var(--border);
}
.section-number {
  font-size: 2.5rem; font-weight: 900; color: rgba(0,212,255,0.12);
  font-family: var(--mono); line-height: 1;
}
.section-header h2 {
  font-size: 1.5rem; font-weight: 700; color: var(--text);
}

/* === STEP BLOCKS (inline — no badge/box for prose) === */
.article-section h3 {
  font-size: 1.1rem; font-weight: 600; color: var(--text); margin: 1.5rem 0 0.8rem;
}

/* === PROSE (markdown) === */
.prose { line-height: 1.85; color: var(--text-body); }
.prose p { margin-bottom: 1.2rem; }
.prose code { background: var(--surface3); padding: 0.12rem 0.4rem; border-radius: 3px;
              font-family: var(--mono); font-size: 0.85em; }
.prose pre { background: var(--code-bg); padding: 1.2rem 1.4rem; border-radius: 8px;
             overflow-x: auto; border: 1px solid var(--border); margin: 1.2rem 0;
             font-size: 0.82rem; line-height: 1.5; }
.prose pre code { background: none; padding: 0; }
.prose ul, .prose ol { padding-left: 1.5rem; margin-bottom: 1.2rem; }
.prose li { margin-bottom: 0.4rem; }
.prose h4 { font-size: 1rem; margin: 1.5rem 0 0.5rem; color: var(--accent); }
.prose blockquote {
  border-left: 3px solid var(--accent); padding: 0.8rem 1.2rem;
  margin: 1.2rem 0; background: var(--surface); border-radius: 0 8px 8px 0;
  color: var(--text-dim);
}
.prose strong { color: var(--text); }
.prose a { color: var(--accent); text-decoration: none; border-bottom: 1px solid rgba(0,212,255,0.3); }
.prose a:hover { border-bottom-color: var(--accent); }

/* === TERMINAL / COMMAND === */
.cmd-block {
  background: var(--code-bg); border-radius: 8px; border: 1px solid var(--border);
  margin: 1rem 0; overflow: hidden;
}
.cmd-header {
  padding: 0.5rem 1rem; background: var(--surface2); border-bottom: 1px solid var(--border);
  font-family: var(--mono); font-size: 0.75rem; color: var(--green); font-weight: 600;
}
.cmd-output {
  padding: 1rem 1.2rem; font-family: var(--mono); font-size: 0.78rem;
  color: var(--code-text); white-space: pre-wrap; max-height: 400px; overflow-y: auto;
  line-height: 1.5;
}
.cmd-cached { font-size: 0.7rem; color: var(--text-dim); font-style: italic;
              margin-left: 0.5rem; }
.cmd-error { color: var(--red); }

/* === FIGURE / ARTIFACT === */
.figure-block {
  background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius);
  margin: 1.5rem 0; overflow: hidden;
}
.figure-content { padding: 1.2rem; }
.figure-caption {
  padding: 0.6rem 1.2rem; border-top: 1px solid var(--border); background: var(--surface2);
  font-size: 0.75rem; color: var(--text-dim);
}
.figure-caption .fig-num { color: var(--accent); font-weight: 700; margin-right: 0.5rem; }

/* === SLIDE (rendered as callout) === */
.slide-block {
  background: linear-gradient(160deg, var(--surface2), var(--surface));
  border: 1px solid var(--accent); border-radius: var(--radius);
  padding: 2rem 2.5rem; margin: 1.5rem 0; position: relative; overflow: hidden;
}
.slide-block::before {
  content: ''; position: absolute; top: -40%; right: -15%; width: 250px; height: 250px;
  background: radial-gradient(circle, rgba(0,212,255,0.05) 0%, transparent 70%);
  pointer-events: none;
}

/* === KG / OTEL / JSONL (reuse from web_renderer) === */
.kg-summary { background: var(--surface); border-radius: 6px; padding: 0.6rem 0.8rem;
              margin-bottom: 0.5rem; border: 1px solid var(--border); }
.kg-row { display: flex; align-items: center; gap: 0.5rem; margin-bottom: 0.25rem; }
.kg-label { font-size: 0.75rem; color: var(--text-dim); min-width: 90px; }
.kg-badge { font-size: 0.7rem; padding: 0.1rem 0.4rem; border-radius: 3px; color: #fff; }
.otel-summary { font-size: 0.75rem; color: var(--text-dim); margin-bottom: 0.5rem; }
.otel-tree { font-family: var(--mono); font-size: 0.75rem; line-height: 1.8; }
.otel-row { display: flex; align-items: baseline; gap: 0.5rem; white-space: nowrap; }
.otel-connector { color: var(--text-dim); flex-shrink: 0; }
.otel-span-name { font-weight: 600; color: var(--accent); flex-shrink: 0; min-width: 10rem; }
.otel-span-dur  { color: var(--text-dim); flex-shrink: 0; min-width: 4.5rem; text-align: right; }
.otel-span-attrs { color: var(--text-dim); font-size: 0.68rem; flex-shrink: 0; min-width: 4rem; }
.otel-span-hint { color: #9cdcfe; font-size: 0.7rem; }
.jsonl-summary { font-size: 0.75rem; color: var(--text-dim); margin-bottom: 0.5rem; }
.jsonl-entry { background: var(--surface); border: 1px solid var(--border);
               border-radius: 4px; margin-bottom: 0.3rem; }
.jsonl-entry summary { padding: 0.3rem 0.6rem; cursor: pointer; font-size: 0.78rem;
                       color: var(--text-dim); list-style: none; }
.jsonl-entry summary:hover { color: var(--text); }
.jsonl-entry pre { margin: 0; max-height: 200px; overflow: auto; padding: 0.5rem 0.8rem; font-size: 0.75rem; }
.jsonl-more { font-size: 0.72rem; color: var(--text-dim); padding: 0.3rem 0; }
.table-wrap { overflow-x: auto; }
.data-table { border-collapse: collapse; width: 100%; font-size: 0.8rem; }
.data-table th, .data-table td { padding: 0.4rem 0.7rem; text-align: left; border-bottom: 1px solid var(--border); }
.data-table th { background: var(--surface2); color: var(--accent); font-weight: 600; }
.data-table tr:hover td { background: var(--surface2); }
.html-iframe { width: 100%; height: 500px; border: none; border-radius: 6px; }
.artifact-pipeline .mermaid { text-align: center; padding: 0.5rem; }

/* === CHECKPOINT (rendered as separator) === */
.checkpoint-separator {
  text-align: center; padding: 2rem 0; margin: 2rem 0;
  border-top: 1px solid var(--border); border-bottom: 1px solid var(--border);
  color: var(--text-dim); font-size: 0.85rem;
}

/* === READING PROGRESS BAR === */
.reading-progress {
  position: fixed; top: 0; left: 0; height: 3px; z-index: 100;
  background: linear-gradient(90deg, var(--accent), var(--accent2));
  transition: width 0.1s; width: 0%;
}

/* === RESPONSIVE === */
@media (max-width: 900px) {
  .toc-sidebar { display: none; }
  .article-wrapper { padding: 0 1.2rem; }
  .article-content { max-width: 100%; }
  .section-number { font-size: 1.8rem; }
}
"""

# ---------------------------------------------------------------------------
# HTML Template — Single-page article
# ---------------------------------------------------------------------------

_ARTICLE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<script>(function(){{const t=localStorage.getItem('tutorial-theme')||(window.matchMedia('(prefers-color-scheme:dark)').matches?'cisco-outshift-dark':'cisco-outshift-light');document.documentElement.setAttribute('data-theme',t);}})();</script>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>{css}</style>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;600&display=swap" rel="stylesheet">
<link id="hljs-dark" rel="stylesheet" href="https://cdn.jsdelivr.net/npm/highlight.js@11.9.0/styles/github-dark.min.css">
<link id="hljs-light" rel="stylesheet" href="https://cdn.jsdelivr.net/npm/highlight.js@11.9.0/styles/github.min.css" disabled>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16/dist/katex.min.css">
<script src="https://cdn.jsdelivr.net/npm/marked/marked.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/highlight.js@11.9.0/lib/highlight.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>
<script>if(window.mermaid) mermaid.initialize({{startOnLoad: false, theme: (function(t){{return t==='light'||t.endsWith('-light');}})((document.documentElement.getAttribute('dcisco-outshift-dark'))?'default':'dark'}});</script>
<script src="https://cdn.jsdelivr.net/npm/@viz-js/viz@3.11.0/lib/viz-standalone.js"></script>
<script src="https://cdn.jsdelivr.net/npm/katex@0.16/dist/katex.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/katex@0.16/dist/contrib/auto-render.min.js"></script>
<script>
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
<div class="reading-progress" id="reading-progress"></div>
<div class="article-wrapper">
  <nav class="toc-sidebar">
    <div class="toc-title">Contents</div>
    <ul class="toc-list">{toc_html}</ul>
  </nav>
  <main class="article-content">
    <header class="article-header">
      <h1>{title}</h1>
      <div class="subtitle">{description}</div>
      <div class="article-meta">
        <div class="meta-item"><span class="meta-label">Duration</span> ~{duration} min</div>
        <div class="meta-item"><span class="meta-label">Steps</span> {total_steps}</div>
        {authors_html}
        {tags_html}
        <button id="theme-btn" class="theme-toggle" onclick="toggleTheme()" title="Toggle light/dark">&#9790;</button>
      </div>
    </header>
    {body_html}
  </main>
</div>
<script>
// ── Theme management ───────────────────────────────────────────────────────
function _isDark(t) {{ return t === 'dark' || t.endsWith('-dark'); }}
function _applyTheme(theme) {{
  document.documentElement.setAttribute('data-theme', theme);
  localStorage.setItem('tutorial-theme', theme);
  const btn = document.getElementById('theme-btn');
  if (btn) btn.textContent = _isDark(theme) ? '\u2600\ufe0f' : '\u263e';
  const dk = document.getElementById('hljs-dark');
  const lt = document.getElementById('hljs-light');
  if (dk) dk.disabled = !_isDark(theme);
  if (lt) lt.disabled = _isDark(theme);
}}
function toggleTheme() {{
  const t = document.documentElement.getAttribute('data-theme') || 'cisco-outshift-dark';
  const next = _isDark(t)
    ? (t === 'dark' ? 'light' : t.replace('-dark', '-light'))
    : (t === 'light' ? 'dark' : t.replace('-light', '-dark'));
  _applyTheme(next);
}}
// Sync button icon with current theme on load
(function() {{
  const t = document.documentElement.getAttribute('data-theme') || 'cisco-outshift-dark';
  const btn = document.getElementById('theme-btn');
  if (btn) btn.textContent = _isDark(t) ? '\u2600\ufe0f' : '\u263e';
  const dk = document.getElementById('hljs-dark');
  const lt = document.getElementById('hljs-light');
  if (dk) dk.disabled = !_isDark(t);
  if (lt) lt.disabled = _isDark(t);
}})();

// Reading progress bar
window.addEventListener('scroll', () => {{
  const h = document.documentElement;
  const pct = (h.scrollTop / (h.scrollHeight - h.clientHeight)) * 100;
  document.getElementById('reading-progress').style.width = pct + '%';
}});

// TOC active state tracking
const sections = document.querySelectorAll('.section-anchor');
const tocLinks = document.querySelectorAll('.toc-list a');
const observer = new IntersectionObserver(entries => {{
  entries.forEach(e => {{
    if (e.isIntersecting) {{
      tocLinks.forEach(l => l.classList.remove('active'));
      const id = e.target.id;
      const link = document.querySelector(`.toc-list a[href="#${{id}}"]`);
      if (link) link.classList.add('active');
    }}
  }});
}}, {{ rootMargin: '-20% 0px -60% 0px' }});
sections.forEach(s => observer.observe(s));

// Render markdown blocks
document.querySelectorAll('[data-md]').forEach(el => {{
  el.innerHTML = marked.parse(el.getAttribute('data-md'));
}});

// Highlight code
document.querySelectorAll('pre code[class*="language-"]').forEach(el => {{
  hljs.highlightElement(el);
}});

// Render mermaid
if (window.mermaid) {{
  document.querySelectorAll('.mermaid').forEach(el => mermaid.run({{nodes: [el]}}));
}}

// Render graphviz blocks via Viz.js
if (window.Viz) {{
  const viz = new Viz();
  document.querySelectorAll('.graphviz').forEach(el => {{
    viz.renderSVGElement(el.dataset.dot)
      .then(svg => {{ el.innerHTML = ''; el.appendChild(svg); }})
      .catch(err => {{ el.textContent = 'Graphviz error: ' + err; }});
  }});
}}

// Render LaTeX via KaTeX
if (window.renderMathInElement) {{
  renderMathInElement(document.body, {{delimiters: [
    {{left: '$$', right: '$$', display: true}},
    {{left: '$', right: '$', display: false}}
  ]}});
}}
</script>
</body>
</html>"""


# ---------------------------------------------------------------------------
# Rendering functions
# ---------------------------------------------------------------------------

def _build_toc(engine: TutorialEngine) -> str:
    """Generate TOC HTML from scenario sections."""
    parts = []
    for sec in engine.outline():
        slug = f"section-{sec['id']}"
        parts.append(f'<li><a href="#{slug}">{sec["id"]}. {sec["title"]}</a></li>')
    return "\n".join(parts)


def _escape_md_attr(text: str) -> str:
    """Escape text for use in an HTML attribute (data-md)."""
    return text.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")


def _render_step_article(result: StepResult, figure_counter: list[int]) -> str:
    """Render a single step as inline article content.

    Key difference from tutorial mode: narrative and slides flow as prose
    without card boxing. Only commands and artifacts get visual framing.
    """
    step = result.step
    parts = []
    content_text = result.output or step.content or ""

    # Try to use the widget-aware content renderer
    try:
        from mas.lab.content.renderer import render_markdown_with_widgets
        has_content_engine = True
    except ImportError:
        has_content_engine = False

    if step.type in (StepType.NARRATIVE, StepType.SLIDE):
        # Flow as prose — no boxes, no badges
        if step.title and step.type == StepType.SLIDE:
            parts.append(f'<h3 style="color:var(--accent);margin-top:1.5rem;">{step.title}</h3>')
        elif step.title:
            parts.append(f'<h3>{step.title}</h3>')

        if has_content_engine and ":::" in content_text:
            parts.append(render_markdown_with_widgets(content_text))
        else:
            escaped = _escape_md_attr(content_text)
            parts.append(f'<div class="prose" data-md="{escaped}"></div>')

    elif step.type == StepType.COMMAND:
        if step.title:
            parts.append(f'<h3>{step.title}</h3>')
        safe_cmd = (step.command or "").replace("&", "&amp;").replace("<", "&lt;")
        cached_note = '<span class="cmd-cached">(cached)</span>' if result.cached else ""
        parts.append(f'<div class="cmd-block">')
        parts.append(f'<div class="cmd-header">$ {safe_cmd}{cached_note}</div>')
        if result.output:
            safe = result.output.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            parts.append(f'<div class="cmd-output">{safe}</div>')
        if result.error:
            parts.append(f'<div class="cmd-output cmd-error">ERROR: {result.error}</div>')
        parts.append('</div>')

    elif step.type == StepType.ARTIFACT:
        figure_counter[0] += 1
        fig_num = figure_counter[0]
        parts.append(f'<div class="figure-block">')
        parts.append(f'<div class="figure-content">')
        try:
            from mas.lab.tutorial.renderers import render_artifact
            artifact_html = render_artifact(
                step.artifact_type or "text",
                result.output or "",
                result.artifact_data,
            )
            parts.append(artifact_html)
        except ImportError:
            safe = (result.output or "").replace("&", "&amp;").replace("<", "&lt;")
            parts.append(f'<pre style="font-family:var(--mono);font-size:0.78rem;color:var(--code-text);">{safe}</pre>')
        parts.append('</div>')
        caption = step.title or f"{step.artifact_type} output"
        parts.append(f'<div class="figure-caption"><span class="fig-num">Fig {fig_num}.</span>{caption}</div>')
        parts.append('</div>')

    elif step.type == StepType.CODE:
        if step.title:
            parts.append(f'<h3>{step.title}</h3>')
        lang = step.language or ""
        safe = (step.content or "").replace("&", "&amp;").replace("<", "&lt;")
        parts.append(f'<div class="cmd-block"><div class="cmd-output"><pre><code class="language-{lang}">{safe}</code></pre></div></div>')

    elif step.type == StepType.CHECKPOINT:
        # Just a subtle separator in article mode — no big box
        pass

    elif step.type == StepType.ANIMATION:
        if step.title:
            parts.append(f'<h3>{step.title}</h3>')
        parts.append(f'<div style="margin:1rem 0;padding:1.5rem;background:var(--surface2);border-radius:var(--radius);border:1px solid var(--border);">')
        parts.append(content_text)
        parts.append('</div>')

    return "\n".join(parts)


def generate_article_html(engine: TutorialEngine) -> str:
    """Generate a full static article HTML from the tutorial engine.

    Executes all steps and renders them inline as a scrollable report.
    """
    scenario = engine.scenario

    # Execute all steps
    results_by_section: dict[str, list[StepResult]] = {}
    for section in scenario.sections:
        results_by_section[section.id] = []
        for step in section.steps:
            result = engine._execute_step(section, step)
            results_by_section[section.id].append(result)

    # Build body HTML
    body_parts = []
    figure_counter = [0]

    for section in scenario.sections:
        slug = f"section-{section.id}"
        body_parts.append(f'<section class="article-section">')
        body_parts.append(f'<div class="section-anchor" id="{slug}"></div>')
        body_parts.append(f'<div class="section-header">')
        body_parts.append(f'<span class="section-number">{section.id}</span>')
        body_parts.append(f'<h2>{section.title}</h2>')
        body_parts.append('</div>')

        if section.description:
            escaped = _escape_md_attr(section.description)
            body_parts.append(f'<div class="prose" style="margin-bottom:1.5rem;color:var(--text-dim);" data-md="{escaped}"></div>')

        for result in results_by_section[section.id]:
            body_parts.append(_render_step_article(result, figure_counter))

        body_parts.append('</section>')

    # Authors
    authors_html = ""
    if scenario.authors:
        authors_html = '<div class="meta-item"><span class="meta-label">Authors</span> ' + ", ".join(scenario.authors) + '</div>'

    # Tags
    tags_html = ""
    if scenario.tags:
        pills = "".join(f'<span class="tag-pill">{t}</span>' for t in scenario.tags)
        tags_html = f'<div class="meta-item"><span class="meta-label">Tags</span><div class="tag-list">{pills}</div></div>'

    return _ARTICLE_HTML.format(
        title=scenario.title,
        css=_ARTICLE_CSS + "\n" + _load_widget_css(),
        description=scenario.description or "",
        duration=scenario.estimated_duration_min,
        total_steps=engine.state.total_steps,
        authors_html=authors_html,
        tags_html=tags_html,
        toc_html=_build_toc(engine),
        body_html="\n".join(body_parts),
    )
