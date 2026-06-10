# Manifest schemas (package map)

Technical map of **which package ships which schema** and how the controller exposes them.
For conceptual overview, consistency review, and reconciliation guide, see
**[manifests/README.md](manifests/README.md)**.

---

## Package ownership

| API id | File | Package |
|--------|------|---------|
| `agent`, `mas`, `overlay`, `infra`, `workflow`, `flavour`, `tool`, … | `*.schema.yaml` | `mas-runtime` |
| `experiment`, `dataset`, `pipeline-post`, `lab-config` | `*.schema.yaml` | `mas-lab-bench` |
| `pipeline` | `pipeline-manifest.schema.json` | `mas-lab-bench` |
| `pipeline-step-types-*` | JSON catalog | `mas-lab-controller` |

Resolve in Python: `mas.lab.schemas.paths` · HTTP: `GET /api/schemas` and `GET /api/schemas/{id}`.

Optional: `GET /api/schemas/{id}?format=json` converts YAML schemas to JSON for tools that
require `application/json`. **mas-lab-ui should not need this** — fetch YAML and parse with
`js-yaml` (same as today’s bundled `src/schemas/*.yaml`).

---

## UI validation path

mas-lab-ui should load schemas from the controller at startup:

1. `GET /api/schemas/agent` and `GET /api/schemas/mas` (YAML text)
2. Parse with `js-yaml`, strip `x-*` keys before Ajv (studio layout fields)
3. Fall back to bundled `src/schemas/*.yaml` when `VITE_API_BASE_URL` is unset (offline build)

Do **not** use legacy `agent-manifest.schema.json` / `mas-manifest.schema.json` — they are a
subset and are no longer published from the controller registry.

Pipeline UI: `GET /api/schemas/pipeline` (JSON) + `GET /api/pipeline-step-types`.

---

## Further reading

- [Manifests hub](manifests/README.md)
- [Runtime manifests](manifests/runtime.md)
- [Lab manifests](manifests/lab.md)
- [Controller README](../lab/components/controller/README.md)
