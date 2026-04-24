# tools

Core tools shipped with agent-runtime.

Shared tutorial/demo tools live in `mas.library.standard.tools`.
Production-ready standard tools live in `mas.library.standard.tools.standard`.

## Core Tools

| Tool class | File | What it does |
|------------|------|--------------|
| `CalculatorTool` | `calculator_tool.py` | Arithmetic evaluation (expression string or structured operands) |
| `DateTimeTool` | `datetime_tool.py` | Current date/time retrieval |
| `FileOpsTool` | `file_ops_tool.py` | File system operations |
| `HttpTool` | `http_tool.py` | HTTP requests |
| `JsonTool` | `json_tool.py` | JSON parsing and manipulation |
| `MemorySearchTool` | `memory_search_tool.py` | Semantic memory search |
| `MemoryGetTool` | `memory_search_tool.py` | Direct memory retrieval |
| `ShellTool` | `shell_tool.py` | Shell command execution |
| `TextTool` | `text_tool.py` | Text processing utilities |

Application-specific tools should usually live with the application or the lab,
not in this package.

## Adding a New Tool

1. Create `<name>_tool.py` in this directory.
2. Subclass `ToolContract` from `mas.runtime.contracts`.
3. Implement the contract entry points used by the runtime:
   - `on_collect_tools()`
   - `on_execute_tool()`
4. Export from `__init__.py`.

```python
from mas.runtime.contracts import ToolContract

class MyTool(ToolContract):
    def on_collect_tools(self, **kwargs):
        return [{
            "name": "my_tool",
            "description": "Does something useful.",
            "parameters": {
                "type": "object",
                "properties": {
                    "input": {"type": "string", "description": "The input value"}
                },
                "required": ["input"],
            },
        }]

    def on_execute_tool(self, tool_name, arguments, **kwargs):
        if tool_name != "my_tool":
            return None
        return {"result": arguments["input"].upper()}
```

## Design Philosophy

The `ToolContract` is the **primary governance boundary** in the runtime: every
tool invocation passes through it regardless of whether the tool is local,
remote (MCP), or framework-provided. This ensures uniform authorization,
observability, and error handling.

See [agent-runtime/docs/contracts-reference.md](../../../../docs/contracts-reference.md)
for the full contract design philosophy and the complete `ToolContract` API.
