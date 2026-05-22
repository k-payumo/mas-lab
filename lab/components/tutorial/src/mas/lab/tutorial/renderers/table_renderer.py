"""Table / CSV / DataFrame artifact renderer — HTML <table> with striped rows."""
from __future__ import annotations

import csv
import io
import json
from typing import Any


def _escape(s: str) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def render(content: str, data: Any = None) -> str:
    """Render CSV or JSON-array content as an HTML table.

    - If *data* is already a list-of-dicts, use that directly.
    - Otherwise try to parse *content* as JSON first, then CSV.
    """
    rows: list[dict] = []

    if data and isinstance(data, list) and data and isinstance(data[0], dict):
        rows = data
    else:
        # Try JSON array of objects
        try:
            parsed = json.loads(content)
            if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
                rows = parsed
        except (json.JSONDecodeError, ValueError):
            pass

        if not rows:
            # Try CSV
            try:
                reader = csv.DictReader(io.StringIO(content))
                rows = list(reader)
            except Exception:
                pass

    if not rows:
        safe = _escape(content)
        return (
            '<div class="artifact-viewer artifact-table">'
            f'<pre class="artifact-text">{safe}</pre>'
            "</div>"
        )

    headers = list(rows[0].keys())
    th_html = "".join(f"<th>{_escape(h)}</th>" for h in headers)
    tr_rows = []
    for row in rows:
        cells = "".join(f"<td>{_escape(row.get(h, ''))}</td>" for h in headers)
        tr_rows.append(f"<tr>{cells}</tr>")

    return (
        '<div class="artifact-viewer artifact-table">'
        '<div class="table-wrap"><table class="data-table">'
        f"<thead><tr>{th_html}</tr></thead>"
        f"<tbody>{''.join(tr_rows)}</tbody>"
        "</table></div>"
        "</div>"
    )
