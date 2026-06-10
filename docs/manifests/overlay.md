# Overlay manifest (`kind: Overlay`)

**Package:** `mas-runtime` · **Schema:** `overlay.schema.yaml` · **apiVersion:** `mas/v1`

Symmetrical **partial or full override** of Agent, MAS, or Flavour documents. Used as
benchmark **scenarios**, runtime overlays, and UI overlay builder output.

> **Naming:** The canonical kind is **`Overlay`**. Legacy files may still use `kind: Patch`;
> loaders accept both. User-facing folder name `overlays/` is fine.

Contract boundaries are expressed through existing schema fields (`design_pattern`, `plugins`,
`workflow`, `tools`, governance blocks) — there is no separate `spec.contracts` list.

---

## Shape

```yaml
apiVersion: mas/v1
kind: Overlay
metadata:
  name: cot-ablation
spec:
  target:
    kind: MAS          # MAS | Agent | Flavour | any
    name: optional-filter
  patch:
    design_pattern: { type: cot, config: { max_steps: 10 } }
    agents:
      broker:
        tools_remove: [web-search]
    workflow: { ... }   # topology replacement
    params:
      incident_fixture: datasets/fixtures/timeout.yaml
  tools: []            # inject tools (scenario level)
```

---

## Merge semantics

RFC 7396-style merge on the target resource. Separation rules reject model endpoints,
api keys, and raw system-prompt rewrites in `patch` (use agent `role` / overlay agent blocks).

Full rules: [overlays.md](../overlays.md) — **the detailed reference for overlay behaviour**.

---

## Experiment linkage

```yaml
scenarios:
  - id: baseline
    overlays: [baseline]      # resolves to overlays/baseline.yaml
  - id: cot
    overlays: [cot, no-tools] # stack order matters
```

---

## See also

- [overlays.md](../overlays.md)
- [experiment.md](experiment.md)
