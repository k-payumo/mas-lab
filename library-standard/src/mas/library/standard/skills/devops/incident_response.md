---
name: "incident_response"
description: "Structured incident response process for DevOps and SRE teams."
version: "1.0.0"
category: "devops"
tags: ["incident", "sre", "on-call", "runbook"]
---

# Incident Response

## Severity Levels

| Level | Definition | Response time |
|-------|-----------|---------------|
| P0 | Complete service outage | Immediate |
| P1 | Degraded service, major user impact | < 15 min |
| P2 | Partial degradation, workaround exists | < 1 hour |
| P3 | Minor issue, low user impact | Next business day |

## Response Steps

### 1. Detect & Acknowledge
- Acknowledge the alert in the alerting system within SLA.
- Broadcast to incident channel: `[P1] Short description — investigating`.

### 2. Triage
- Identify **scope**: which services/regions/customers are affected?
- Identify **blast radius**: is it growing or stable?
- Pull recent changes: `git log --oneline -20` in affected services.

### 3. Mitigate
- Apply the fastest safe mitigation (rollback, feature flag, traffic shift).
- Restoring service takes priority over root cause analysis.

### 4. Communicate
- Update stakeholders every 15 min during P0/P1.
- Post a brief timeline in the incident channel.

### 5. Resolve & Postmortem
- Confirm metrics have returned to baseline.
- Schedule a blameless postmortem within 48h for P0/P1.
- Document: timeline, root cause, action items, owners.

## Key Observability Queries

```
# Error rate spike
sum(rate(http_requests_total{status=~"5.."}[5m])) by (service)

# Latency p99
histogram_quantile(0.99, rate(http_request_duration_seconds_bucket[5m]))

# Recent deployments
SELECT service, version, deployed_at FROM deployments ORDER BY deployed_at DESC LIMIT 20
```
