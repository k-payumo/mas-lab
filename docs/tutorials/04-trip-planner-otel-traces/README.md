# Tutorial: Trip Planner — Single Run with OTel Trace Output

Run one trip-planner benchmark item and inspect the raw OTel spans in JSON.

## Prerequisites

```bash
# From mas-lab root:
uv pip install -e runtime/ -e lab/ -e library-standard/ -e apps/

# Verify
mas-lab --version
```

## 1. Quick single-run (JSON file output, no collector needed)

```bash
cd /path/to/mas-framework   # or wherever experiment.yaml points to trip-planner

# Set LLM credentials
source ~/.secrets/litellm.env && export OPENAI_API_KEY

# Run ONE item, ONE scenario → writes traces to disk
mas-lab benchmark run \
  /path/to/mas-lab/apps/trip-planner/mas-experiment.yaml \
  --single-run \
  --force \
  --progress
```

`--single-run` forces: 1 scenario × 1 dataset item × 1 run = 1 execution total.

## 2. Using dataset filters (new feature)

Create a minimal experiment YAML that uses the app registry and filters:

```yaml
# my-experiment.yaml
experiment:
  name: trip-planner-smoke
  mas:
    app: trip-planner
    configs_dir: overlays

  dataset:
    app: trip-planner
    name: benchmark
    group: single_agent    # only items targeting 1 agent
    limit: 1               # cap to 1 item

  execution:
    n_runs: 1
    timeout: 120
```

Run it:

```bash
mas-lab benchmark run my-experiment.yaml --force --progress
```

## 3. Find the trace output

After the run, traces land at:

```
~/.mas-lab/labs/<lab_name>/<experiment_name>/<scenario>/item<id>/r1/traces/events.jsonl
```

Or for standalone experiments (no lab):

```
~/.mas-lab/benchmarks/<experiment_name>/<scenario>/item<id>/r1/traces/events.jsonl
```

Find the output:

```bash
find ~/.mas-lab -name "events.jsonl" -newer /tmp/before-run 2>/dev/null
# or just:
find ~/.mas-lab -name "events.jsonl" | tail -5
```

## 4. Inspect the JSONL trace

Each line is a full OTel span in JSON:

```bash
# Pretty-print the first span
head -1 ~/.mas-lab/benchmarks/trip-planner-smoke/baseline/item1/r1/traces/events.jsonl | python3 -m json.tool
```

Expected structure per span:

```json
{
  "name": "llm_call",
  "context": {
    "trace_id": "0x...",
    "span_id": "0x..."
  },
  "parent_id": "0x...",
  "start_time": "2026-05-20T...",
  "end_time": "2026-05-20T...",
  "attributes": {
    "gen_ai.system": "openai",
    "gen_ai.request.model": "azure/gpt-4o-mini",
    "mas.agent.id": "schedule_agent",
    "mas.agent.role": "Schedule Agent",
    "mas.input": "what trains go from Celestia to Verdantia?",
    "mas.output": "..."
  },
  "events": [...],
  "resource": {
    "attributes": {
      "service.name": "trip-planner-mas"
    }
  }
}
```

## 5. Key spans to look for

| Span name | What it captures |
|-----------|-----------------|
| `mas_session` | Top-level: full user request lifecycle |
| `agent_turn` | One agent's execution turn |
| `llm_call` | Single LLM API call (model, tokens, latency) |
| `tool_call` | Tool invocation (name, args, result) |
| `routing` | Moderator's agent selection decision |

## 6. Quick analysis

```bash
# Count spans per type
cat events.jsonl | python3 -c "
import json, sys
from collections import Counter
types = Counter()
for line in sys.stdin:
    span = json.loads(line)
    types[span['name']] += 1
for name, count in types.most_common():
    print(f'  {name}: {count}')
"
```

## 7. Alternative: OTel collector (Docker)

If you want a mock OTel collector writing to a file:

```bash
# Start collector (uses trip-planner's bundled config)
docker run -d --name otel-collector \
  -p 4317:4317 -p 4318:4318 \
  -v $(pwd)/output/otel:/var/lib/otel \
  -v /path/to/mas-lab/apps/trip-planner/infra/otel-collector-benchmark.yaml:/etc/otelcol/config.yaml \
  otel/opentelemetry-collector-contrib:latest

# Run with OTLP export enabled
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317 \
mas-lab benchmark run apps/trip-planner/mas-experiment.yaml --single-run --force

# Check collected spans
cat output/otel/traces.jsonl | python3 -m json.tool | head -50

# Cleanup
docker stop otel-collector && docker rm otel-collector
```

## TL;DR — Fastest path

```bash
source ~/.secrets/litellm.env && export OPENAI_API_KEY
mas-lab benchmark run /path/to/mas-lab/apps/trip-planner/mas-experiment.yaml --single-run --force --progress
find ~/.mas-lab -name "events.jsonl" | tail -1 | xargs head -1 | python3 -m json.tool
```
