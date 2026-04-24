"""Agent tools package — standard library tools shipped with agent-runtime.

Shared tutorial/demo tools live in ``mas.library.standard.tools``.
"""

from .calculator_tool import CalculatorTool
from .datetime_tool import DateTimeTool
from .file_ops_tool import FileOpsTool
from .http_tool import HttpTool
from .json_tool import JsonTool
from .memory_search_tool import MemoryGetTool, MemorySearchTool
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
    "ShellTool",
    "TextTool",
    "resolve_standard_tool",
]


def resolve_standard_tool(name: str) -> dict[str, str] | None:
    """Discover a tool by semantic name from installed tool libraries.

    Resolution order:
      1. ``mas.runtime.tools.{name}_tool``
      2. ``mas.library.standard.tools.{name}_tool``

    Returns a ``{module, class_name}`` dict or ``None``.
    """
    import importlib
    import inspect

    module_stem = f"{name}_tool"

    for package in ("mas.runtime.tools", "mas.library.standard.tools"):
        module_path = f"{package}.{module_stem}"
        try:
            mod = importlib.import_module(module_path)
        except ImportError:
            continue
        # Find the ToolContract subclass in the module
        for attr_name, obj in inspect.getmembers(mod, inspect.isclass):
            if obj.__module__ == module_path and hasattr(obj, "get_name"):
                return {"module": module_path, "class_name": attr_name}
    return None
