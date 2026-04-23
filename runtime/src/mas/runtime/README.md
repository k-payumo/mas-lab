# mas.runtime package

This directory is the library surface of agent-runtime.

If you are trying to understand the package quickly, read the subdirectories in
this order:

1. `core/` — execution kernel: mealy machine, main loop, hook plane
2. `contracts/` — stable interfaces between the kernel and extensions
3. `manifest/` — declarative models, loading, validation, composition
4. `plugins/` — concrete implementations of contracts and policies
5. `tools/` — built-in example tools

Key library entry points:

- `runtime.py` — `AgentRuntime`, the production single-agent runtime
- `assembly/builder.py` — `AgentBuilder`, manifest-driven construction of a runtime
- `cli.py` — thin CLI wrapper on top of library functions

Programmatic example:

```python
from mas.runtime.builder import AgentBuilder

builder = AgentBuilder.from_manifest("path/to/agent.yaml", flavour="local")
agent = builder.build()
result = agent.handle_task({"prompt": "Plan a trip to Celestia", "task_id": "demo"})
print(result)
```

Design rule:

- library code lives here
- CLIs call into library code
- examples should be declarative and manifest-driven
