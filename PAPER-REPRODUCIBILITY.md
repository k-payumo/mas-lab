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

This sequentially runs the three labs:

| Lab | Paper § | Executions |
|-----|---------|------------|
| `labs/design-space.lab` | §5.1 | 100 |
| `labs/lifecycle-control.lab` | §5.2 | 156 |
| `labs/extensions.lab` | §5.3 | 48 |

If `task` is not installed, run the three commands individually:

```bash
mas-lab benchmark run labs/design-space.lab/experiment.yaml --no-progress
mas-lab benchmark run labs/lifecycle-control.lab/experiment.yaml --no-progress
mas-lab benchmark run labs/extensions.lab/experiment.yaml --no-progress
```

---

## Result locations

After the run, results are written to `~/.mas-lab/`:

| Lab | CSV | Figures |
|-----|-----|---------|
| design-space | `~/.mas-lab/design-space-exploration/results.csv` | `~/.mas-lab/design-space-exploration/results/figure-1-patterns-scatter.png` · `figure-2-topologies-scatter.png` |
| lifecycle-control | `~/.mas-lab/lifecycle-control/results.csv` | `~/.mas-lab/lifecycle-control/results/figure-2-quality-across-stages.png` |
| extensions | `~/.mas-lab/extensions-lab/results.csv` | `~/.mas-lab/extensions-lab/results/figure-memory-quality.png` · `figure-context-sources.png` |

The figures are the exact plots used in §5 of the paper.

---

## Lab descriptions

- **§5.1 design-space** — sweeps 5 design patterns × 5 topologies on a trip-planning MAS; measures `goal_success_rate`, `groundedness`, `response_completeness`, `workflow_cohesion_index`.
- **§5.2 lifecycle-control** — evaluates governance stacking, contract conformance, and policy insertion across dev→prod stages.
- **§5.3 extensions** — benchmarks context source taxonomy (tool / skill / memory) and memory strategy variants.

For lab internals see [labs/README.md](labs/README.md).
