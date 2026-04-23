# MAS Lab Workspace User Guide

This guide explains how to use the MAS Lab workspace as a composed distribution of runtime, orchestration, benchmarking, and extension libraries.

## Included libraries

- `mas-runtime`
- `mas-lab`
- `mas-ctl`
- `mas-library-standard`
- `mas-library-lab`

See full matrix: `docs/libraries.md`.

## Installation strategy

Use editable installs per package when developing:

```bash
uv pip install -e runtime -e lab -e ctl -e library-standard -e library-lab
```

## Typical user workflow

1. Build or run an agent with runtime.
2. Orchestrate multi-agent setup with ctl.
3. Run experiments with lab.
4. Add standard/library-lab extensions as needed.

## Where to go next

- Per-library user guides listed in `docs/libraries.md`
- Runtime docs hub: `runtime/docs/index.md`
- Lab docs hub: `lab/docs/index.md`
