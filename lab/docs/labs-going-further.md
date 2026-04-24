# Labs Going Further

This guide explains how to extend a lab after your first successful run.

## 1. Add new scenarios

Use overlays to create new behavioural variants while keeping a stable base manifest:

- keep one base MAS definition
- create one overlay per scenario
- compare scenarios under the same dataset and run settings

## 2. Extend post-processing pipelines

Use standard step types first, then custom processors if needed.

References:

- [pipeline-steps.md](pipeline-steps.md) — built-in step types
- [pipeline-processors.md](pipeline-processors.md) — processor contracts and extensions
- [pipeline-schema.md](pipeline-schema.md) — YAML schema expectations

## 3. Build custom plots and analysis

Recommended approach:

- generate stable tabular artifacts in one step
- build plotting steps from those artifacts
- keep plotting config declarative where possible

For implementation contracts and examples:

- [api-reference.md](api-reference.md)
- [pipe.md](pipe.md)
- [../components/bench/README.md](../components/bench/README.md)

## 4. Add developer-facing lab extensions

When adding reusable capabilities:

- prefer extension packages instead of hardcoding lab-specific logic
- keep manifests declarative and stable
- expose features through existing CLI entry points (`mas-lab`, `mas-ctl`, `agent-runtime`)

Relevant docs:

- [developer-guide.md](developer-guide.md)
- [designing-experiments.md](designing-experiments.md)
- [contracts.md](contracts.md)

## 5. Checklist before publishing a lab

- README contains a clear problem statement and expected outcomes
- scenario overlays are documented with intent
- experiment and pipeline manifests are reproducible
- tests validate directory structure and key references
- quickstart and references are linked from the lab README
