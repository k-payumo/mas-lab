# Labs Quickstart

This guide is the common entry point for running any MAS lab without lab-specific details.

## 1. What a lab contains

A lab normally combines:

- a MAS manifest (`mas.yaml` or equivalent reference in an experiment)
- one or more scenario overlays
- a dataset (`dataset.json` or equivalent)
- an experiment manifest (`experiment.yaml` or `lab.yaml`)
- optional post-processing pipelines

## 2. Run a lab in four steps

```bash
# 1) Validate configuration
mas-lab check path/to/mas.yaml -v

# 2) Run benchmark experiments
mas-lab benchmark run path/to/experiment.yaml --progress

# 3) Inspect benchmark state and outputs
mas-lab benchmark list
mas-lab benchmark show <benchmark_id>

# 4) Re-run post-processing without re-executing scenarios
mas-lab run path/to/pipeline.yaml
```

## 3. Follow up on results (files)

Typical locations in a benchmark output tree:

- `runs/` for per-run execution artifacts
- `steps/` for pipeline step outputs
- `state/` for benchmark lifecycle metadata
- `reports/` or plot outputs for analysis summaries

Use these commands to inspect details:

```bash
mas-lab benchmark step list <benchmark_id>
mas-lab benchmark step show <benchmark_id> <step_id>
```

## 4. Follow up on results (SDK + notebook)

Use Python to load generated artifacts and continue analysis in notebooks.

```python
from pathlib import Path
import pandas as pd

root = Path("path/to/benchmark/output")
# Example: read a pipeline-generated table artifact.
df = pd.read_parquet(root / "steps" / "your-step" / "data.parquet")
print(df.head())
```

The exact file names depend on the pipeline used by your lab.

## 5. References

Core references:

- [benchmark.md](benchmark.md)
- [pipeline.md](pipeline.md)
- [pipeline-steps.md](pipeline-steps.md)
- [pipeline-processors.md](pipeline-processors.md)
- [api-reference.md](api-reference.md)
- [experiment-schema.md](experiment-schema.md)
- [lab-contracts.md](lab-contracts.md)

Next step for extension work:

- [labs-going-further.md](labs-going-further.md)
