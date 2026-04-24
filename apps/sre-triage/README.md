# SRE Incident Triage

A production-grade multi-agent system that triages infrastructure incidents.
Describe an outage, latency spike, or error-rate anomaly and the system will
coordinate six specialist agents to produce a root-cause analysis and a
verified remediation plan.

## Agents

| Agent | Role |
|---|---|
| `sre` | Entry orchestrator — delegates to specialists, synthesises the final RCA |
| `telemetry` | Reads metrics, service health, and logs |
| `backend` | Investigates deployments, service logs, and runtime actions |
| `db` | Queries the database tier for saturation and deadlock signals |
| `comms` | Drafts stakeholder and incident channel updates |
| `verifier` | Validates the proposed remediation before execution |

## Package Structure

```
sre-triage/
├── mas.yaml                   # MAS manifest (entry point)
├── agents/                    # Agent definitions (one file per agent)
│   ├── sre.yaml
│   ├── telemetry.yaml
│   ├── backend.yaml
│   ├── db.yaml
│   ├── comms.yaml
│   └── verifier.yaml
├── skills/                    # AgentSkills.io SKILL.md files (16 skills)
│   ├── incident-triage/       # broker-level orchestration skill
│   ├── triage-protocol/
│   ├── latency-analysis/
│   ├── otel-correlation/
│   ├── deployment-investigation/
│   ├── query-performance/
│   ├── connection-pool-analysis/
│   ├── lock-detection/
│   ├── severity-classification/
│   ├── risk-assessment/
│   ├── slo-framing/
│   ├── incident-communication/
│   ├── verification-checklist/
│   ├── memory-protocol/       # shared cross-agent protocols
│   ├── uncertainty-protocol/
│   └── data-access-protocol/
└── tools/                     # Shared tool implementations
    ├── get_metrics.tool.yaml
    ├── get_logs.tool.yaml
    ├── get_service_health.tool.yaml
    ├── get_deployments.tool.yaml
    ├── query_db.tool.yaml
    └── run_action.tool.yaml
```

Lab (experiments and test scenarios) lives separately at:
`cognitive-mas/sre-triage.lab/`

## Dependencies

| Library | Purpose |
|---|---|
| `agent-runtime` | Core agent loop, tool registry, skill plugin, transport |

All tools are self-contained simulations and require no external service
connections.

## Requirements

```bash
uv pip install -e agent-runtime -e mas-ctl -e mas-lab
```

## Running

### Interactive UI (recommended)

```bash
mas-lab demo sre-triage
```

### CLI — offline mock

```bash
mas-ctl run-mas cognitive-mas/examples/sre-triage/mas.yaml --flavour mock
```

### CLI — real LLM

```bash
cp .env.example .env.local   # from the workspace root
# edit .env.local — set OPENAI_API_KEY
mas-ctl run-mas cognitive-mas/examples/sre-triage/mas.yaml --flavour local
```

### Custom prompt

```bash
mas-ctl run-mas cognitive-mas/examples/sre-triage/mas.yaml \
  --prompt "Payment service P99 latency spiked to 4.2s"
```

## Test Scenarios

End-to-end test scenarios live in the lab at
`cognitive-mas/sre-triage.lab/datasets/scenarios.yaml`.

Run them with:

```bash
mas-lab check-run cognitive-mas/examples/sre-triage/mas.yaml \
  --scenarios cognitive-mas/sre-triage.lab/datasets/scenarios.yaml
```

Or validate the manifest only (no LLM calls):

```bash
mas-lab check cognitive-mas/examples/sre-triage/mas.yaml
```
