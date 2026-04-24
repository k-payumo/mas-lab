# MAS Lab Workspace Developer Guide

This guide documents development conventions across all MAS libraries in this repository.

## Development model

- Treat each package as independently releasable.
- Keep cross-package contracts explicit and versioned.
- Prefer declarative configuration over imperative wiring.

## Developer Quickstart

Use this repo when you are developing the OSS base layer itself.

```bash
uv sync --all-packages
uv run pytest runtime/tests/ -v
uv run pytest lab/tests/ -v
```

If you are only consuming the framework, prefer versioned package installs and
the user guide instead of editable multi-package development.

## Package Naming Rules

- Apps are top-level packages outside the `mas` namespace.
- Shared libraries stay under `mas.*`.
- Shared library assets stay under `mas.library.*`.

Examples:

- app package: `trip_planner`
- app package: `user_emulation_mas_statemachine`
- library package: `mas.library.standard`

Rationale:

- apps should look like user-owned applications
- libraries should remain clearly reusable framework surface
- `pkg://` refs stay short and stable for labs and shared docs

## New OSS Sample Pattern

When adding a new OSS sample:

1. Author the sample in `ctl/examples/<slug>/` for source-checkout usability.
2. Package it in `ctl/src/<python_package>/` as a top-level package.
3. Expose a canonical packaged URI such as `pkg://<python_package>/mas.yaml`.
4. Show both the packaged URI and the source checkout path in the sample README.
5. Do not place sample apps under `mas.*` or `mas.library.*`.

## Cross-library changes

When changing shared contracts:

1. Update runtime contracts/schemas.
2. Update ctl resolution and validation when affected.
3. Update lab artifact and pipeline assumptions.
4. Update extension libraries that implement the changed interfaces.
5. Add integration tests spanning impacted packages.

## Documentation policy

- User-facing behavior: document in user guides.
- Extension and internals: document in developer guides.
- Keep matrix [docs/libraries.md](libraries.md) up to date when adding/removing libraries.

## Release readiness checklist

- API compatibility reviewed
- Schemas and CLI docs updated
- Tests pass in impacted packages
- Documentation links validated
