# Library Documentation Matrix

This page is the canonical entry point for user and developer documentation across all libraries in this repository.

## Coverage

| Library | User docs | Developer docs | Notes |
| --- | --- | --- | --- |
| `mas-lab-workspace` | [docs/user-guide.md](docs/user-guide.md) | [docs/developer-guide.md](docs/developer-guide.md) | Workspace-level composition and cross-library conventions |
| `mas-runtime` | [runtime/docs/user-guide.md](runtime/docs/user-guide.md) | [runtime/docs/developer-guide.md](runtime/docs/developer-guide.md) | Runtime contracts, plugins, hooks, overlays |
| `mas-lab` | [lab/docs/user-guide.md](lab/docs/user-guide.md) | [lab/docs/developer-guide.md](lab/docs/developer-guide.md) | Benchmarking, pipelines, artifacts, experiments |
| `mas-ctl` | [ctl/docs/user-guide.md](ctl/docs/user-guide.md) | [ctl/docs/developer-guide.md](ctl/docs/developer-guide.md) | MAS topology execution and orchestration |
| `mas-library-standard` | [library-standard/docs/user-guide.md](library-standard/docs/user-guide.md) | [library-standard/docs/developer-guide.md](library-standard/docs/developer-guide.md) | Standard plugins/tools/flavours |
| `mas-library-lab` | [library-lab/docs/user-guide.md](library-lab/docs/user-guide.md) | [library-lab/docs/developer-guide.md](library-lab/docs/developer-guide.md) | Lab evaluation providers and plotting helpers |

## Reading Paths

### User path

1. Start with the user guide of the library you consume.
2. Follow quickstart and integration examples.
3. Use troubleshooting and compatibility sections when integrating in CI/CD.

### Developer path

1. Start with the developer guide of the target library.
2. Implement extensions using the documented contracts.
3. Add tests and update exports/registration points before release.

## Proprietary extensions (not in this repo)

Some Cisco/Outshift/Claris integrations are maintained separately and are
**not** part of this open-source repository. Those proprietary extensions
may provide:

- `claris:*` infrastructure bundles (Outshift LLM proxy, Claris platform)
- `mas-lab oxp` CLI for the Claris OXP API
- Team-specific flavours, telemetry integrations, and governance extensions

## Repository-level conventions

- Secrets are referenced by env var name in configuration, never hardcoded.
- Declarative YAML first, imperative code second.
- Runtime behavior should be observable and traceable.
- Keep plugin naming consistent with package conventions.
