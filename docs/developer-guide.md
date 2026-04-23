# MAS Lab Workspace Developer Guide

This guide documents development conventions across all MAS libraries in this repository.

## Development model

- Treat each package as independently releasable.
- Keep cross-package contracts explicit and versioned.
- Prefer declarative configuration over imperative wiring.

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
- Keep matrix `docs/libraries.md` up to date when adding/removing libraries.

## Release readiness checklist

- API compatibility reviewed
- Schemas and CLI docs updated
- Tests pass in impacted packages
- Documentation links validated
