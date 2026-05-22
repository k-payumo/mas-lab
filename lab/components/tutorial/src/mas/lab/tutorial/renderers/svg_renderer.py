"""SVG artifact renderer — embeds SVG inline with responsive sizing."""
from __future__ import annotations

from typing import Any


def render(content: str, data: Any = None) -> str:
    """Embed SVG content directly in the page."""
    # Make SVG responsive by injecting style onto the root element
    svg = content.strip()
    if svg.startswith("<svg") and 'style="' not in svg[:60]:
        svg = svg.replace("<svg", '<svg style="max-width:100%;height:auto;"', 1)

    return (
        '<div class="artifact-viewer artifact-svg">'
        f'{svg}'
        "</div>"
    )
