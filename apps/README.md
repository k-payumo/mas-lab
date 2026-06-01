# mas-apps

Bundled MAS sample applications — the `data(iris)` equivalent for the MAS Framework.

## Concept

Labs should be able to reference apps by name, not by fragile relative paths:

```yaml
# experiment.yaml
mas:
  app: trip-planner      # resolved from installed package
  configs_dir: "overlays"  # lab-local overlays on top of the app

dataset:
  app: trip-planner      # canonical 250-item benchmark dataset
```

This follows the R convention of shipping datasets and examples with packages,
so any lab can experiment on any aspect of an app immediately — no copying,
no broken relative `../../tutorials/…` paths.

## Available Apps

| Name | Description |
|------|-------------|
| `trip-planner` | Four-agent trip planning MAS for the Arborian Network (fictional city universe). Includes 250-item benchmark dataset, 6 scenario overlays, tools, and pipeline. |

## Extending

Any Python package can ship additional apps by registering entry points:

```toml
[project.entry-points."mas.apps"]
my-app = "my_package.apps:my_app_path"
```

where `my_app_path()` returns a `pathlib.Path` to the app root directory.

## Python API

```python
from mas.apps import get_app, list_apps

path = get_app("trip-planner")          # → Path to app root
mas_yaml = path / "mas.yaml"
dataset  = path / "datasets" / "benchmark.yaml"
overlays = path / "overlays"

print(list_apps())   # ['trip-planner', ...]
```
