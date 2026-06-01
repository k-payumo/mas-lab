# Paper Reproducibility

This document describes how to reproduce the experimental results from the
**MAS-Stack** paper (§5 — Evaluation).

---

## Prerequisites

Follow [docs/tutorials/00-environment-setup/README.md](docs/tutorials/00-environment-setup/README.md)
to install the MAS packages and configure an LLM endpoint. The reproduce command
uses a content-addressed trace cache; re-runs on already-cached traces complete
in seconds.

---

## Reproduce all experiments

From the repository root:

```bash
task reproduce
```

This sequentially runs all four experiments:

| Experiment | Paper § | App | Executions |
|------------|---------|-----|------------|
| `labs/design-space.lab/01-design-patterns/` | §5.1a | QA Agent | 40 |
| `labs/design-space.lab/02-topologies/` | §5.1b | Trip Planner | 50 |
| `labs/lifecycle-control.lab` | §5.2 | Trip Planner | 156 |
| `labs/extensions.lab` | §5.3 | Trip Planner | 48 |

If `task` is not installed, run the commands individually:

```bash
# §5.1 — Design patterns on QA Agent
mas-lab benchmark run labs/design-space.lab/01-design-patterns/experiment.yaml --no-progress

# §5.1 — Topology variations on Trip Planner
mas-lab benchmark run labs/design-space.lab/02-topologies/experiment.yaml --no-progress

# §5.2 — Lifecycle control and governance
mas-lab benchmark run labs/lifecycle-control.lab/experiment.yaml --no-progress

# §5.3 — Extensions (context sources and memory strategies)
mas-lab benchmark run labs/extensions.lab/experiment.yaml --no-progress
```

---

## Result locations

After the run, results are written to `~/.mas-lab/`:

| Experiment | CSV | Figures |
|------------|-----|--------|
| design-patterns (01) | `~/.mas-lab/labs/design-patterns-qa/results.csv` | `~/.mas-lab/labs/design-patterns-qa/results/figure-01-patterns-quality.png` |
| topologies (02) | `~/.mas-lab/labs/topologies-trip-planner/results.csv` | `~/.mas-lab/labs/topologies-trip-planner/results/figure-02-topologies-quality.png` |
| lifecycle-control | `~/.mas-lab/lifecycle-control/results.csv` | `~/.mas-lab/lifecycle-control/results/figure-2-quality-across-stages.png` |
| extensions | `~/.mas-lab/extensions-lab/results.csv` | `~/.mas-lab/extensions-lab/results/figure-memory-quality.png` · `figure-context-sources.png` |

The figures are the exact plots used in §5 of the paper.

---

## Lab descriptions

- **§5.1a design-patterns** — sweeps 5 design patterns (CoT, ReAct, Plan-Execute, Reflection, Tree-of-Thoughts) on a single QA Agent across 8 reasoning queries; measures `goal_success_rate`, `groundedness`, `response_completeness`, `workflow_cohesion_index`.
- **§5.1b topologies** — sweeps 5 collaboration topologies (single-agent, linear, moderator-broker, supervised, verifier) on the Trip Planner MAS across 10 trip-planning queries; same MCE metrics.
- **§5.2 lifecycle-control** — evaluates governance stacking, contract conformance, and policy insertion across dev→prod stages.
- **§5.3 extensions** — benchmarks context source taxonomy (tool / skill / memory) and memory strategy variants.

For lab internals see [labs/README.md](labs/README.md).
