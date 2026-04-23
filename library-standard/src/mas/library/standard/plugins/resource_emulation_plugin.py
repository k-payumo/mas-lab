"""Resource emulation plugin.

This plugin is intentionally lightweight for the OSS runtime path: it accepts
cache configuration and can be attached by the runtime without requiring
optional proprietary backends.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from .core_plugins import TypeAPlugin


class ResourceEmulationPlugin(TypeAPlugin):
    """No-op resource emulation hook for cache-aware runtime wiring.

    The runtime can register this plugin whenever `llm_cache` is enabled.
    In OSS mode it acts as a compatibility shim and stores cache metadata only.
    """

    plugin_id = "resource_emulation@v1"
    implements = ["resource_emulation"]

    def __init__(self, cache_root: Optional[Path] = None):
        self.cache_root = Path(cache_root) if cache_root else None
