# mas-library-samples

Community-contributed MAS sample applications, datasets, and pipelines.

Follows the `library-*` convention: installs into `mas.library.samples` namespace.

## Installation

```bash
uv pip install -e library-samples/
```

## Usage

Once installed, community apps are discoverable through the standard `mas.apps` API:

```python
from mas.apps import get_app, list_apps

path = get_app("echo-bot")
```

In experiment YAML:

```yaml
dataset:
  app: echo-bot
  name: benchmark
  group: single_agent
  limit: 20

pipeline:
  app: echo-bot
```

## Adding a new app

1. Create a directory under `library-samples/apps/` (e.g. `library-samples/apps/my-app/`)
2. Add at minimum:
   - `mas.yaml` — MAS manifest
   - `datasets/benchmark.yaml` — default dataset
   - `pipeline.yaml` — (optional) reusable pipeline
3. Register a path resolver in `src/mas/library/samples/apps.py`
4. Add an entry point in `pyproject.toml` under `[project.entry-points."mas.apps"]`

## Included apps

| App | Description |
|-----|-------------|
| `echo-bot` | Minimal single-agent echo example for smoke testing |
