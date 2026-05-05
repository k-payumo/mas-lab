## Contract Interfaces for Agent Runtime

Start here if you want to understand the stable boundaries of the runtime.

This package ships **contract interfaces only** — abstract boundaries that plugins
implement.  Concrete plugin implementations (MCP, A2A, memory backends, etc.) are
provided by your code or by a plugin library; they are not bundled here.

Contracts are grouped into three families:

- **Capability** — what the runtime can access or expose
- **Orchestration** — how control flows across agents
- **Governance** — what is permitted

Quick navigation:

- `tool_contract.py` — external action boundary
- `prompt_contract.py` — prompt retrieval/build boundary
- `memory_contract.py` — state access boundary
- `message_contract.py` and `transport_contract.py` — inter-agent exchange
