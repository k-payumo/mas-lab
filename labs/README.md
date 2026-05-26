# Labs

Reproducible experiment labs for the MAS-Stack paper. Each `.lab/` directory
is a self-contained experiment: manifests, datasets, overlays, pipeline
definitions, and figure-generation code — everything needed to run, reproduce
results, and regenerate paper figures.

## Available labs

| Lab | Paper § | Tutorial | Purpose |
|-----|---------|----------|---------|
| [design-space.lab](design-space.lab/) | §5.1 | [T3](../docs/tutorials/03-plugins-and-observability/) | Design pattern sweep (5 patterns) + topology sweep (5 topologies) |
| [lifecycle-control.lab](lifecycle-control.lab/) | §5.2 | — | Dev→prod continuity: governance stacking, contract conformance, policy insertion |
| [extensions.lab](extensions.lab/) | §5.3 | — | Context source taxonomy (tool/skill/memory) + memory strategy comparison (Letta wrapper) |

## Running a lab

```bash
# From repository root
cd labs/<lab-name>.lab
mas-lab benchmark run experiment.yaml --progress
```

## Structure

Each lab follows the same layout:

```
<name>.lab/
├── experiment.yaml          # Main experiment definition (scenarios, pipeline)
├── datasets/                # Input prompts and ground truth
├── overlays/                # Per-scenario configuration overlays
├── flavours/                # Deployment flavour (local, staging, etc.)
├── pipeline/                # Pipeline step implementations (if custom)
└── lib/                     # Local libraries (e.g., Letta wrapper in extensions.lab)
```

Pipeline steps in `experiment.yaml` produce aggregated results and figures
directly — no external scripts needed.
