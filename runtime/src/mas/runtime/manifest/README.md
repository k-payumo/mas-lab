# manifest

This directory owns the declarative model of the runtime.

What it does:

- defines Agent, MAS, Flavour, Infra, Workflow, and Patch manifest models
- loads YAML or JSON sources into typed objects
- validates manifests and schema invariants
- applies composition rules such as overlays and merge patches

Directory map:

- `agent_manifest.py` — single-agent declarative model
- `mas_manifest.py` — multi-agent declarative model
- `flavour_manifest.py` — deployment/runtime environment selection
- `infra_manifest.py` — infrastructure bundles and tool registries
- `workflow.py` — workflow/topology model
- `patch_manifest.py` — generic merge-patch wrapper
- `composition.py` — shared composition semantics
- `loaders/` — source-format specific loaders
- `schema/` — machine-readable schema layer
- `validator.py` — invariants and guard rails

Responsibility split:

- this package defines *how* manifests compose
- orchestration layers decide *which* manifests to compose for a run

If you are changing merge semantics, start in `composition.py`.