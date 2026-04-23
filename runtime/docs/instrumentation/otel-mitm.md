# OTel MITM

## ID Card

- Name: OTel MITM
- Type: Instrumentation proxy (HTTP)
- Role: Observe OTel payload volume
- Coordination: Inline proxy (centralized point)
- Transport: OTLP over HTTP
- Source of truth: Proxy logs + UI feed
- Implementation: [components/mitm/otel_mitm.py](components/mitm/otel_mitm.py)

## Configuration

| Env var | Default | Purpose |
| --- | --- | --- |
| `OTEL_MITM_UPSTREAM` | `http://127.0.0.1:4318` | OTel collector base URL |
| `OTEL_MITM_HOST` | `0.0.0.0` | Proxy bind host |
| `OTEL_MITM_PORT` | `14318` | Proxy bind port |
| `UI_FEED_PATH` | `logs/ui_feed.jsonl` | UI feed destination |
| `HOOKS` | `ui` | Telemetry sinks (`ui`, `cli`) |

## Deployment

- Run the proxy in front of the collector.
- Point OTel exporters to the MITM URL.

## Telemetry

| Event | Source | Payload |
| --- | --- | --- |
| `otlp_proxy` | `otel_mitm` | `path`, `bytes` |

## Related Docs

- [Observe SDK](docs/protocols/observe-sdk.md)
- [Instrumentation tools](docs/instrumentation/index.md)
