# Deployments

Container and Kubernetes deployment assets have moved to the repo root:

- **Local Docker Compose:** [`docker/`](../docker/README.md)
- **CI / GHCR:** `.github/workflows/docker.yml`

Kubernetes Helm charts and Argo apps live in sibling repos (not in mas-lab):

- **Charts:** `claris/claris-helm-charts` — `charts/mas-lab-ui`, `charts/mas-lab-backend`
- **Argo apps:** `claris/claris-deployment` — `on-prem/applications/mas-lab-{ui,backend}/dev/gls-0`

Ingress hosts (GLS dev):

| Service | Host |
|---------|------|
| UI | `ui.mas-lab.outshift-gls.cisco.com` |
| API | `api.mas-lab.outshift-gls.cisco.com` |

UI `apiBaseUrl` must point at the public API host (HTTPS), not the in-cluster service URL.
