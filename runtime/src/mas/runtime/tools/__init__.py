"""Agent tools package — standard library tools shipped with agent-runtime.

Shared tutorial/demo tools live in ``mas.library.standard.tools``.
"""

from .calculator_tool import CalculatorTool
from .datetime_tool import DateTimeTool
from .file_ops_tool import FileOpsTool
from .http_tool import HttpTool
from .json_tool import JsonTool
from .memory_search_tool import MemoryGetTool, MemorySearchTool, MemoryToolProvider
from .shell_tool import ShellTool
from .text_tool import TextTool

__all__ = [
    "CalculatorTool",
    "DateTimeTool",
    "FileOpsTool",
    "HttpTool",
    "JsonTool",
    "MemoryGetTool",
    "MemorySearchTool",
    "MemoryToolProvider",
    "ShellTool",
    "TextTool",
    "resolve_standard_tool",
]

# Explicit registry for multi-tool bundles and hyphenated aliases.
# These are looked up BEFORE the generic module-scan so the correct provider
# class is always selected (module scan returns the first alphabetical class,
# which may be a single-tool class rather than the full bundle provider).
_STANDARD_TOOL_REGISTRY: dict[str, dict[str, str]] = {
    # memory-search → MemoryToolProvider exposes memory_search + memory_get +
    # memory_store.  Resolving to MemoryGetTool (alphabetically first in the
    # module) would silently drop memory_store, breaking "remember this" requests.
    "memory-search": {
        "module": "mas.runtime.tools.memory_search_tool",
        "class_name": "MemoryToolProvider",
    },
    "memory_search": {
        "module": "mas.runtime.tools.memory_search_tool",
        "class_name": "MemoryToolProvider",
    },
}


def resolve_standard_tool(name: str) -> dict[str, str] | None:
    """Discover a tool by semantic name from installed tool libraries.

    Resolution order:
      1. Explicit ``_STANDARD_TOOL_REGISTRY`` (handles bundles and hyphens)
      2. ``mas.runtime.tools.{name}_tool``  (hyphens → underscores)
      3. ``mas.library.standard.tools.{name}_tool``

    Returns a ``{module, class_name}`` dict or ``None``.
    """
    import importlib
    import inspect

    # 1. Explicit registry — fast path for known bundles / hyphenated aliases.
    if name in _STANDARD_TOOL_REGISTRY:
        return _STANDARD_TOOL_REGISTRY[name]

    # Normalise hyphens → underscores for Python module names.
    normalized = name.replace("-", "_")
    module_stem = f"{normalized}_tool"

    for package in ("mas.runtime.tools", "mas.library.standard.tools"):
        module_path = f"{package}.{module_stem}"
        try:
            mod = importlib.import_module(module_path)
        except ImportError:
            continue
        # Find the ToolContract subclass in the module.
        # Prefer classes named *Provider* (multi-tool bundles) over single-tool
        # classes so that bundles are never resolved to their first sub-tool.
        candidates = [
            (attr_name, obj)
            for attr_name, obj in inspect.getmembers(mod, inspect.isclass)
            if obj.__module__ == module_path and hasattr(obj, "get_name")
        ]
        if not candidates:
            continue
        # Prefer *Provider classes; fall back to first alphabetical.
        provider_candidates = [c for c in candidates if "Provider" in c[0]]
        attr_name, _ = (provider_candidates[0] if provider_candidates else candidates[0])
        return {"module": module_path, "class_name": attr_name}
    return None
