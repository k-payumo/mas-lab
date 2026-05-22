"""Renderer for Jupyter notebooks (.ipynb) using notebookjs (client-side).

The Python side embeds the raw notebook JSON as base64 in the page;
notebookjs renders it in-browser — no server-side nbconvert required.

CSS and the notebookjs CDN script are injected by web_renderer.py.
"""
from __future__ import annotations

import base64
import json
from typing import Any


def render(content: str, data: Any = None) -> str:
    """Render an already-executed .ipynb file.

    *content* is the raw file bytes decoded as UTF-8 (the full JSON string).
    notebookjs parses the nbformat JSON client-side and walks cells/outputs.
    """
    # Validate: must be parseable nbformat JSON
    try:
        nb = json.loads(content)
        _ = nb.get("nbformat")  # sanity check — not a generic JSON file
    except (json.JSONDecodeError, AttributeError, ValueError):
        return (
            '<div class="artifact-viewer">'
            '<pre class="artifact-text">⚠ Could not parse .ipynb — '
            "file may be malformed or not a notebook.</pre></div>"
        )

    # Use a stable, short UID derived from notebook metadata (no random)
    meta = nb.get("metadata", {})
    uid_seed = meta.get("title", content[:40])
    uid = f"nb-{abs(hash(uid_seed)) % 0xFFFF:05x}"

    # Embed the JSON as base64 inside a non-executing <script> tag.
    # atob/JSON.parse on the client avoids any HTML-escaping issues with
    # raw JSON embedded directly in a data attribute or text node.
    b64 = base64.b64encode(content.encode()).decode()

    cell_count = len(nb.get("cells", []))
    lang = (
        nb.get("metadata", {})
        .get("kernelspec", {})
        .get("language", "python")
    )

    return f"""\
<div class="nb-viewer" id="{uid}">
  <div class="nb-viewer-meta">
    <span class="nb-badge nb-lang">{lang}</span>
    <span class="nb-badge nb-cells">{cell_count} cells</span>
  </div>
  <div class="nb-viewer-body" id="{uid}-body">
    <div class="nb-loading">Rendering notebook…</div>
  </div>
</div>
<script>
(function () {{
  var uid  = "{uid}";
  var b64  = "{b64}";
  function tryRender() {{
    if (!window.nb) {{ setTimeout(tryRender, 80); return; }}
    try {{
      var notebook = window.nb.parse(JSON.parse(atob(b64)));
      var body = document.getElementById(uid + "-body");
      body.innerHTML = "";
      body.appendChild(notebook.render());
      // Re-apply highlight.js on any code blocks notebookjs inserted
      if (window.hljs) {{
        body.querySelectorAll("pre code").forEach(function(el) {{
          hljs.highlightElement(el);
        }});
      }}
    }} catch(e) {{
      document.getElementById(uid + "-body").innerHTML =
        "<pre class='nb-error'>Render error: " + e.message + "</pre>";
    }}
  }}
  tryRender();
}})();
</script>"""
