# MCP MITM

## ID Card

- Name: MCP MITM
- Type: Instrumentation proxy (HTTP)
- Role: Observe MCP requests/responses
- Coordination: Inline proxy (centralized point)
- Transport: HTTP
- Source of truth: Proxy logs + UI feed
- Implementation: [components/mitm/mcp_mitm.py](components/mitm/mcp_mitm.py)

## Configuration

| Env var | Default | Purpose |
| --- | --- | --- |
| `MCP_MITM_UPSTREAM` | `http://127.0.0.1:9090` | MCP upstream base URL |
| `MCP_MITM_HOST` | `0.0.0.0` | Proxy bind host |
| `MCP_MITM_PORT` | `19090` | Proxy bind port |
| `UI_FEED_PATH` | `logs/ui_feed.jsonl` | UI feed destination |
| `HOOKS` | `ui` | Telemetry sinks (`ui`, `cli`) |

## Deployment

- Run the proxy in front of MCP servers.
- Point MCP clients to the MITM URL.

## Telemetry

| Event | Source | Payload |
| --- | --- | --- |
| `mcp_proxy` | `mcp_mitm` | `path`, `request`, `response` |

## Related Docs

- [MCP protocol](docs/protocols/mcp.md)
- [Instrumentation tools](docs/instrumentation/index.md)
