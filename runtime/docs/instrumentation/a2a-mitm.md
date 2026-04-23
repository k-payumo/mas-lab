# A2A MITM

## ID Card

- Name: A2A MITM
- Type: Instrumentation proxy (TCP)
- Role: Observe A2A traffic and byte volume
- Coordination: Inline proxy (centralized point)
- Transport: TCP relay
- Source of truth: Proxy logs + UI feed
- Implementation: [components/mitm/a2a_mitm.py](components/mitm/a2a_mitm.py)

## Configuration

| Env var | Default | Purpose |
| --- | --- | --- |
| `A2A_MITM_HOST` | `0.0.0.0` | Proxy bind host |
| `A2A_MITM_PORT` | `15000` | Proxy bind port |
| `A2A_MITM_UPSTREAM_HOST` | `127.0.0.1` | Upstream A2A host |
| `A2A_MITM_UPSTREAM_PORT` | `50051` | Upstream A2A port |
| `UI_FEED_PATH` | `logs/ui_feed.jsonl` | UI feed destination |
| `HOOKS` | `ui` | Telemetry sinks (`ui`, `cli`) |

## Deployment

- Run the proxy alongside the A2A router or agent service.
- Point agents to the MITM host/port instead of the upstream endpoint.

## Telemetry

| Event | Source | Payload |
| --- | --- | --- |
| `a2a_proxy` | `a2a_mitm` | `bytes` per relay operation |

## Related Docs

- [A2A protocol](docs/protocols/a2a.md)
- [Instrumentation tools](docs/instrumentation/index.md)
