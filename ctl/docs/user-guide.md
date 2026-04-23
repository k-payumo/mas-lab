# mas-ctl User Guide

`mas-ctl` orchestrates multi-agent systems from declarative manifests.

## Who this guide is for

- Teams deploying MAS topologies
- Developers running scenarios against the same MAS definition
- Operators applying environment flavours and policy controls

## Install

```bash
uv pip install -e ctl
```

## Quickstart

Run from a MAS manifest:

```bash
mas-ctl run-mas mas.yaml --flavour local
```

Run with explicit prompt and scenario:

```bash
mas-ctl run-mas mas.yaml --scenario baseline --prompt "Plan a 3-day trip to Paris" --flavour local
```

## Core concepts

- MAS manifest: declares agents, topology/workflow, metadata
- Scenario: named overlay for test or environment-specific variants
- Flavour: environment binding (model/endpoints/secret names)
- Policy: system-level guardrails and runtime limits

## Common tasks

### Validate effective topology

- Inspect resolved contracts and topology before production runs.

### Switch environments

- Keep same MAS manifest; switch only flavour.

### Audit secret usage

- Verify all `*_env` references are present and provided at runtime.

## CLI map

- `run-mas`
- `flavour list`, `flavour show`
- `contracts show`, `contracts effective`
- `secrets list`

## Troubleshooting

- Scenario not applied: check scenario name and overlay paths.
- Agent startup failure: validate referenced agent manifests.
- Policy mismatch: inspect effective config output before run.
