# mas-lab-ui

> Web studio for designing MAS manifests, experiments, pipelines, and overlays.

Lives in **`mas-lab/ui/`** alongside the controller and runtime packages. The UI talks to
**mas-lab-controller** over HTTP for library CRUD, validation, job submit/poll, and manifest
schemas.

---

## Quick start (backend + UI)

### Prerequisites

- Python env with `mas-lab` installed (`uv sync` from repo root)
- Node.js 20+ and Yarn

### 1. Start the controller (backend)

From the **mas-lab repo root**:

```bash
task install          # from repo root — not bare uv sync
mas-lab serve
```

API listens on **http://localhost:8090** (`mas-lab serve --port` to change).
For the detached daemon only: `mas-lab control start` → default **9000**.

Background alternative: `mas-lab control start`

### 2. Run the UI (frontend)

In a second terminal:

```bash
cd ui
yarn install
export VITE_API_BASE_URL=http://localhost:8090
yarn dev
```

Open **http://localhost:5173** (or the port Vite prints).

### 3. Smoke test

1. Library picker lists labs from `labs_dir` / workspace discovery.
2. Open a library → Agent or MAS canvas loads.
3. Save / validate uses controller `POST /api/.../validate` plus client-side Ajv.
4. DevTools → Network: on page load you should see `GET /api/schemas/agent` and
   `GET /api/schemas/mas` (YAML). If the controller is down, bundled
   `src/schemas/*.yaml` are used instead.

---

## Architecture

```text
mas-lab-ui (browser)
    │  /api/libraries, /api/jobs, /api/schemas/{agent,mas}
    ▼
mas-lab-controller :8090  (mas-lab serve; daemon-only default is :9000)
    ▼
mas-runtime + mas-ctl + mas-lab-bench
```

**Schemas:** `src/lib/loadManifestSchemas.ts` fetches runtime YAML from the controller at
startup, compiles Ajv validators, and falls back to bundled `src/schemas/*.yaml` when offline.
Legacy `*-manifest.schema.json` files were removed — runtime YAML is the single source of truth.

---

## Development

```bash
cd ui
yarn dev
yarn build
yarn lint
yarn generate:types   # json2ts from src/schemas/*.yaml (offline typegen)
```

Refresh bundled schemas after runtime changes:

```bash
curl http://localhost:9000/api/schemas/agent -o src/schemas/agent.schema.yaml
curl http://localhost:9000/api/schemas/mas -o src/schemas/mas.schema.yaml
yarn generate:types
```

---

## Docker

See [docker/README.md](../docker/README.md). Quick smoke test:

```bash
cd docker
cp .env.example .env   # set OPENAI_API_KEY
docker compose up --build
```

---

## Documentation

| Document | Path |
|----------|------|
| User guide | [docs/user-guide.md](../docs/user-guide.md) |
| Controller / API | [lab/components/controller/README.md](../lab/components/controller/README.md) |
| Manifest schemas | [docs/manifest-schemas.md](../docs/manifest-schemas.md) |
| API contract tests | [lab/components/controller/tests/test_api_calls_contract.py](../lab/components/controller/tests/test_api_calls_contract.py) |
