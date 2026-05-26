# mas-data — Tutorial Fixture Data Root

This directory is a **shipped `MAS_DATA_ROOT`** for the tutorial scenarios.
It is automatically detected by `build_exec_env()` and injected as
`MAS_DATA_ROOT` when running tutorial commands, keeping the tutorial
fully self-contained without touching `~/.mas-lab`.

## Directory layout

```
mas-data/
  data/
    trace-cache/   ← pre-recorded LLM call replays (add .jsonl files here
                     to enable "cached" execution mode for benchmark steps)
  labs/            ← benchmark / experiment outputs written here during runs
```

## Adding trace-cache entries

To enable `cached` mode for a command step that calls an LLM, record the
LLM responses once and commit them here:

```bash
MAS_DATA_ROOT=$(pwd)/mas-data  mas-lab benchmark run <experiment.yaml> --record
```

The recorded `.jsonl` files in `data/trace-cache/` are then replayed on
subsequent runs instead of hitting the live LLM endpoint.

## Enabling cached mode in a step

In the scenario YAML:

```yaml
- type: command
  title: "Run benchmark"
  command: "mas-lab benchmark run ..."
  allowed_modes: [offline, cached]   # add cached once trace-cache is populated
  cache_key: my-step
```
