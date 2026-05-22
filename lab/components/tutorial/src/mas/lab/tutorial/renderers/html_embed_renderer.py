"""HTML embed renderer — wraps HTML content in a sandboxed iframe via data URI."""
from __future__ import annotations

import base64
from typing import Any


def render(content: str, data: Any = None) -> str:
    """Embed an HTML document in a sandboxed iframe using a data URI."""
    b64 = base64.b64encode(content.encode("utf-8")).decode()
    return (
        '<div class="artifact-viewer artifact-html-embed">'
        f'<iframe class="html-iframe" '
        f'src="data:text/html;base64,{b64}" '
        'sandbox="allow-scripts" '
        'loading="lazy">'
        "</iframe>"
        "</div>"
    )
