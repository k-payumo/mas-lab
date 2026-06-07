# Labs

Reproducible experiment labs for the MAS-Stack paper. Each `.lab/` directory
is a self-contained experiment: manifests, datasets, overlays, pipeline
definitions, and figure-generation code — everything needed to run, reproduce
results, and regenerate paper figures.

## Available labs

| Lab | Paper § | Tutorial | Purpose |
|-----|---------|----------|---------|
| [design-space.lab](design-space.lab/) | §5.1 | [T3](../docs/tutorials/03-experiments-and-analysis/) | Design pattern sweep (5 patterns) + topology sweep (5 topologies) |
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

## Reproducing paper results

If you are coming from the paper, each lab directory has a `README.md` with
exact commands and a description of what each experiment measures.
The short version:

```bash
# Prerequisites: Python 3.10+, uv, and an OpenAI-compatible model endpoint.
# See docs/reproducibility.md for full environment requirements.
uv sync --all-packages
export PATH="$PWD/.venv/bin:$PATH"

# Set your model endpoint and API key (one-time per shell)
export OPENAI_API_BASE="https://<your-endpoint>/v1"
export OPENAI_API_KEY="<your-key>"

# Run a single lab (example: Lab 1 — design patterns)
mas-lab benchmark run labs/design-space.lab/01-design-patterns/experiment.yaml --progress
```

Results are written to `~/.mas-lab/<experiment-name>/results/`. Each run also
writes a `metadata.json` recording the model name, framework version, and
timestamp alongside the metrics.

Repository snapshots under `labs/results/` should contain artifact outputs only
(CSV/PNG/JSON and companion README context), exported from pipeline runs via
`mas-lab show artifacts`.

For model-sensitivity analysis or offline re-evaluation on existing traces see
[docs/reproducibility.md](../docs/reproducibility.md).
