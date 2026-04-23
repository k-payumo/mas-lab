---
name: "observability_practices"
description: "Observability principles and practices for instrumenting distributed systems."
version: "1.0.0"
category: "devops"
tags: ["observability", "monitoring", "tracing", "logging", "metrics"]
---

# Observability Practices

## The Three Pillars

### Logs
- Use structured logging (JSON lines); avoid string concatenation.
- Log at boundaries: request received, response sent, external call made.
- Include correlation IDs (`trace_id`, `request_id`) on every log line.
- Levels: `DEBUG` (dev only), `INFO` (key events), `WARN` (recoverable), `ERROR` (requires action).

### Metrics
- Instrument the **RED** method: Rate, Errors, Duration for every service.
- Use histograms for latency (never averages alone).
- Label metrics with `service`, `version`, `environment`.

### Traces
- Instrument every network call as a span.
- Propagate `traceparent` header across service boundaries (W3C Trace Context).
- Record span attributes: `db.statement`, `http.url`, `rpc.method`, etc.

## OpenTelemetry Setup (Python)

```python
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter

provider = TracerProvider()
provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
trace.set_tracer_provider(provider)

tracer = trace.get_tracer("my-service")

with tracer.start_as_current_span("operation") as span:
    span.set_attribute("key", "value")
    # ... do work
```

## Alerting Guidelines

- Alert on **symptoms** (user-visible errors), not causes (CPU%).
- Every alert must have a runbook link.
- Avoid alert fatigue: target < 5 actionable alerts per on-call shift.
- Use error budgets to gate deploys and justify reliability work.
