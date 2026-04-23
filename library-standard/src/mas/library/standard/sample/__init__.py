"""mas.library.standard.sample — deprecated, use mas.library.standard.tools instead."""

# Backward-compatibility shim — do not add new code here.
from mas.library.standard.tools import (  # noqa: F401
    WebSearchTool,
    VerifyFactTool,
    GetAttractionsTool,
    GetScheduleTool,
)

__all__ = ["WebSearchTool", "VerifyFactTool", "GetAttractionsTool", "GetScheduleTool"]
