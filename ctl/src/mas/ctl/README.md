# mas.ctl package

This directory is the library surface of mas-ctl.

What it does:

- resolves run inputs such as manifest, flavour, env file, and patches
- assembles a runnable multi-agent system from declarative inputs
- exposes a thin CLI on top of library code

Directory map:

- `_runner.py` — pure library execution path for `run-mas`
- `runtime.py` — multi-agent orchestration runtime
- `cli/` — thin click-based wrapper over the library
- `cli_config.py` — shared flavour/infra/secrets resolution helpers

Read this package in this order:

1. `_runner.py`
2. `runtime.py`
3. `cli_config.py`
4. `cli/`

Design rule:

- orchestration logic lives in the library
- CLI modules do argument parsing and user-facing command wiring only