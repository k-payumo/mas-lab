---
name: "deployment_best_practices"
description: "Best practices for safe, reliable software deployments."
version: "1.0.0"
category: "devops"
tags: ["deployment", "CD", "rollout", "canary", "blue-green"]
---

# Deployment Best Practices

## Pre-Deployment Checklist

- [ ] All CI checks pass (tests, lint, security scan)
- [ ] Change has been reviewed and approved
- [ ] Rollback plan documented
- [ ] Monitoring/alerting in place for new code paths
- [ ] Feature flags configured if partial rollout is needed

## Rollout Strategies

### Canary Deployment
- Deploy to ~5% of traffic first; monitor error rate and latency.
- Promote to 25% → 50% → 100% with pause periods.
- Automated rollback if error rate exceeds threshold.

### Blue-Green Deployment
- Maintain two identical environments (blue = current, green = new).
- Switch traffic atomically; keep blue running as instant rollback target.
- Suited for stateless services.

### Rolling Update
- Replace instances one by one; old and new run simultaneously.
- Requires backward-compatible API changes during transition.

## Database Migrations

1. **Backward-compatible first** — add columns/tables before deploying code that uses them.
2. **Never rename in place** — add new column, copy data, remove old column in separate deploys.
3. **Test rollback** — ensure the migration is reversible before production.

## Post-Deployment

- Watch error rate and latency for at least 15 min after full rollout.
- Verify key business metrics (conversion, job success rate) are stable.
- Close the deployment ticket with observed metrics attached.

## Rollback Triggers

Rollback immediately if within 30 min of deploy:
- Error rate increases > 2× baseline
- P99 latency increases > 50%
- Any on-call page directly attributable to the change
