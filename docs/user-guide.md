# MAS Lab Workspace User Guide

This guide explains how to use the MAS Lab workspace as a composed distribution of runtime, orchestration, benchmarking, and extension libraries.

## Included libraries

- `mas-runtime`
- `mas-lab`
- `mas-ctl`
- `mas-library-standard`
- `mas-library-lab`

See full matrix: [docs/libraries.md](libraries.md).

## OSS User Quickstart

Use this repo when you want the base OSS feature set only: runtime, ctl,
standard library, and lab core/bench.

Recommended consumption model:

1. Install versioned OSS packages normally.
2. Use packaged sample apps through their canonical `pkg://` URIs.
3. Only switch to editable multi-package development when you are modifying the OSS code itself.

Typical install from a development checkout:

```bash
uv sync --all-packages

# Optional but recommended: avoid prefixing every command with `uv run`
export PATH="$PWD/.venv/bin:$PATH"

# Verify command resolution
mas-runtime --help >/dev/null
mas-ctl --help >/dev/null
mas-lab --help >/dev/null
```

Typical install from a package index:

```bash
uv pip install mas-lab
```

## Installation strategy

Use editable installs per package when developing:

```bash
uv pip install -e runtime -e lab -e ctl -e library-standard -e library-lab
```

## Sample Apps

Canonical packaged sample app URIs:

- `pkg://trip_planner/mas.yaml`
- `pkg://user_emulation_mas_statemachine/mas.yaml`

When you work from a source checkout, you can still use the source paths under
`ctl/examples/...`. The packaged URI is the stable identifier to show in labs
and shared documentation.

## Typical user workflow

1. Build or run an agent with runtime.
2. Orchestrate multi-agent setup with ctl.
3. Run experiments with lab.
4. Add standard/library-lab extensions as needed.

## Referencing apps from labs

When a lab needs to run an app, use one of these three patterns.

### 1. Packaged app via `pkg://`

This is the recommended approach for shared OSS samples and for any app you want
to distribute cleanly without committing inter-repo filesystem paths.

```yaml
mas:
  manifest: "pkg://trip_planner/mas.yaml"
  base_scenario: "baseline"
```

Why this is the default recommendation:

- installable through normal Python packaging
- no committed relative paths across repositories
- works the same in editable installs and built wheels
- closest to how a third-party user would consume a packaged app

Current packaged OSS samples shipped with `mas-ctl`:

- `pkg://trip_planner/mas.yaml`
- `pkg://user_emulation_mas_statemachine/mas.yaml`

### 2. Absolute path inside the current workspace

Use this for local development when the app lives in the same checkout but is
not packaged yet.

```yaml
mas:
  # Example only: workspace-local absolute path, intentionally anonymized.
  manifest: "/workspace/apps/trip-planner/mas.yaml"
  configs_dir: "/workspace/apps/trip-planner/overlays"
```

This is acceptable for local experiments, but should not be the clean shared
default in a committed OSS lab.

### 3. Symlink through a local library-like folder

Use this only for local composition when you want a workspace-owned alias to an
app that physically lives elsewhere.

```yaml
mas:
  manifest: "local-apps/trip-planner/mas.yaml"
```

Where `local-apps/trip-planner` is a symlink managed in your own workspace, for
example as part of a local library or a personal integration checkout.

This can be useful for iterative development, but it remains a local workspace
convenience, not the recommended distribution shape.

### Recommendation summary

- For committed reusable OSS examples: package the app and reference it with `pkg://`.
- For private workspace experiments: an absolute workspace path is fine.
- For personal composition tricks: a symlinked local library is acceptable, but local only.

## Minimal Lab Example (3 modes)

The examples below are intentionally minimal and differ only by the app
reference strategy.

### A. Packaged app (recommended)

```yaml
lab:
  name: "trip-planner-minimal"
  mas:
    manifest: "pkg://trip_planner/mas.yaml"
    base_scenario: "baseline"
```

### B. Absolute path in current workspace

```yaml
lab:
  name: "trip-planner-minimal"
  mas:
    # Example placeholder path for docs only.
    manifest: "/workspace/apps/trip-planner/mas.yaml"
    configs_dir: "/workspace/apps/trip-planner/overlays"
    base_scenario: "baseline"
```

### C. Symlinked local library alias

```yaml
lab:
  name: "trip-planner-minimal"
  mas:
    manifest: "local-apps/trip-planner/mas.yaml"
    base_scenario: "baseline"
```

For committed OSS labs, choose A. Keep B and C for local development and
personal workspace composition.

## Where to go next

- Per-library user guides listed in [docs/libraries.md](libraries.md)
- Runtime docs hub: [runtime/docs/index.md](../runtime/docs/index.md)
- Lab docs hub: [lab/docs/index.md](../lab/docs/index.md)
- Lab quickstart: [lab/docs/labs-quickstart.md](../lab/docs/labs-quickstart.md)
