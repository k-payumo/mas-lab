# Overlays (`kind: Overlay`)

Overlays are **`kind: Overlay`** manifests (schema: `overlay.schema.yaml`) applied on top of
Agent, MAS, or Flavour configuration. They enable systematic variation of behaviour, topology,
plugins, or parameters without duplicating full manifests.

> **Canonical kind:** `Overlay` with `apiVersion: mas/v1`. Legacy files may still use
> `kind: Patch`; loaders accept both. The directory name `overlays/` is unchanged.

Hub: [manifests/README.md](manifests/README.md) · [overlay.md](manifests/overlay.md)

---

## Table of contents

1. [Overlay manifest format](#1-overlay-manifest-format)
2. [Registry and resolution](#2-registry-and-resolution)
3. [Referencing overlays in experiments](#3-referencing-overlays-in-experiments)
4. [Stacking order](#4-stacking-order)
5. [Patch semantics](#5-patch-semantics)
6. [Validation rules](#6-validation-rules)
7. [Migration from legacy format](#7-migration-from-legacy-format)
8. [Full example](#8-full-example)

---

## 1. Overlay manifest format

Every overlay is a YAML document with `kind: Overlay` and a `metadata.name` (or legacy `id`):

```yaml
# overlays/anything.yaml  ← filename stem often matches metadata.name
apiVersion: mas/v1
kind: Overlay
metadata:
  name: cot                            # identifier used in experiment scenarios
  description: "Chain-of-thought prompting"
  tags: [design-pattern, reasoning]    # optional, for filtering/grouping
spec:
  patch:
    # ... patch directives (see §5)
```

### Required fields

| Field | Type | Description |
|-------|------|-------------|
| `kind` | `"Overlay"` | Discriminator (`Patch` accepted as legacy alias in loaders). |
| `metadata.name` | string | Unique identifier within the overlay directory. Used in `overlays: [...]` in experiment scenarios. |

### Optional fields

| Field | Type | Description |
|-------|------|-------------|
| `metadata.description` | string | Human-readable summary. |
| `metadata.tags` | list[string] | Labels for filtering or grouping in reports. |
| `spec.patch` | dict | Patch directives — what to change in the base MAS. See §5. |
| `spec.plugins` | list | Plugins to inject into all agents. |
| `spec.governance` | dict | Governance policies to inject. |

---

## 2. Registry and resolution

The runner **scans** `overlays/` (or the configured overlays directory) at
experiment load time and builds an in-memory registry:

```
{overlay_id → (file_path, parsed_spec)}
```

**Rules:**

1. Only files with `kind: Overlay` and a non-empty `metadata.id` are indexed.
2. Duplicate ids across files → **error** at load time.
3. The **filename is ignored**. You can name files however you want.
4. Subdirectories are scanned recursively.

This design ensures:

- **Single source of truth**: the id lives in the file, not in a filename or
  a reference elsewhere.
- **Refactoring-safe**: renaming a file does not break experiments.
- **Conflict detection**: duplicate ids fail early with a clear message.

---

## 3. Referencing overlays in experiments

Scenarios reference overlays **by id**, never by filename:

```yaml
# experiment.yaml
scenarios:
  - id: baseline
    overlays: [base]

  - id: cot-with-verifier
    overlays: [base, cot, verifier]
    description: "CoT + verifier stacked on baseline"
```

The `overlays:` field is a **list of overlay ids** to apply in order.

### No implicit resolution

There is **no fallback** that converts `id` to a filename. If you write:

```yaml
scenarios:
  - id: cot
```

…without an `overlays:` field, the scenario has **no overlays** (runs the
base MAS manifest as-is). This is intentional: explicit is better than
implicit.

---

## 4. Stacking order

Overlays are applied left-to-right:

```yaml
overlays: [base, cot, verifier]
```

1. Load base `mas.yaml`.
2. Apply `base` overlay patches.
3. Apply `cot` overlay patches (on top of step 2).
4. Apply `verifier` overlay patches (on top of step 3).

Later overlays can override earlier ones. This is the standard Kustomize
stacking model.

---

## 5. Patch semantics

The `spec.patch` section supports these directives:

| Directive | Behaviour |
|-----------|-----------|
| `workflow` | Replace the entire workflow topology. |
| `agents` | Per-agent patches keyed by agent id. Each patch is deep-merged into the matching agent. |
| `agents_add` | Append new agents (skipped if id already exists). |
| `agents_remove` | Remove agents by id before other patches. |
| `design_pattern` | Set `pattern_framework` + `pattern_params` on all agents. |
| `capabilities` | Merge into top-level `capabilities`. |
| `telemetry` | Merge into `mas.telemetry`. |
| `params` | Replace `params` (domain-specific key/values). |
| `tools_remove` | List of tool names to exclude. |
| `skills_exclude` | List of skill patterns to exclude. |
| `skills_include` | List of skills to add to all agents. |
| `plugins` | List of plugins to inject into all agents. |

See `lab/config.py:load_scenario_config` for the full implementation.

---

## 6. Validation rules

At experiment load time, the runner enforces:

| Rule | Error |
|------|-------|
| `kind: Overlay` missing | File ignored (warning logged). |
| `metadata.id` empty | `OverlayError: overlay file has no metadata.id` |
| Duplicate `metadata.id` | `OverlayError: duplicate overlay id '<id>' in <path1> and <path2>` |
| Unknown overlay id in `overlays: [...]` | `OverlayError: overlay '<id>' referenced by scenario '<scenario>' not found. Available: [...]` |
| Scenario with neither `overlays` nor standalone manifest | Runs base MAS as-is (no error). |

These checks happen **before any runs execute**, so misconfigured experiments
fail fast with actionable messages.

---

## 7. Migration from legacy format

### Old format (filename-based)

```yaml
# overlays/topo-verifier.yaml  ← filename == implicit id
apiVersion: mas/v1
kind: Patch
metadata:
  name: topo-verifier
spec:
  patch: { ... }
```

```yaml
# experiment.yaml
scenarios:
  - id: topo-verifier           # implicit: load overlays/topo-verifier.yaml
```

### New format (id-based)

```yaml
# overlays/topo-verifier.yaml  ← filename irrelevant
kind: Overlay
metadata:
  id: topo-verifier             # explicit id
  description: "Add a verifier agent"
spec:
  patch: { ... }
```

```yaml
# experiment.yaml
scenarios:
  - id: verifier-scenario       # scenario id, independent of overlay
    overlays: [topo-verifier]   # explicit reference by overlay id
```

### Migration checklist

1. **Overlay files**: change `kind: Patch` → `kind: Overlay`, ensure
   `metadata.id` is set.
2. **Experiment files**: replace implicit `id`-as-overlay with explicit
   `overlays: [ids]`.
3. **Remove `overlay:` (singular)**: the legacy singular form is no longer
   supported.

---

## 8. Full example

### Overlay files

```yaml
# overlays/base.yaml
kind: Overlay
metadata:
  id: base
  description: "Baseline configuration — no changes"
spec:
  patch: {}
```

```yaml
# overlays/design-cot.yaml
kind: Overlay
metadata:
  id: cot
  description: "Chain-of-thought prompting"
  tags: [design-pattern]
spec:
  patch:
    design_pattern:
      type: cot
```

```yaml
# overlays/topo-verifier.yaml
kind: Overlay
metadata:
  id: verifier
  description: "Add verifier agent to the workflow"
  tags: [topology]
spec:
  patch:
    workflow:
      type: dynamic
      entry: moderator
      nodes:
        - id: moderator
          delegates_to: [worker, verifier]
        - id: worker
        - id: verifier
    agents_add:
      - id: verifier
        ref: agents/verifier.yaml
```

### Experiment file

```yaml
# experiment.yaml
name: design-space-eval
mas:
  manifest: app: trip-planner  # resolves mas.yaml via mas.apps

scenarios:
  - id: baseline
    overlays: [base]
    description: "No modifications"

  - id: cot-only
    overlays: [base, cot]
    description: "Chain-of-thought on baseline"

  - id: cot-with-verifier
    overlays: [base, cot, verifier]
    description: "CoT + verifier topology"

dataset:
  path: ./datasets/queries.yaml
```

### Directory structure

```
labs/my-experiment/
  experiment.yaml
  datasets/
    queries.yaml
  overlays/
    base.yaml           # id: base
    design-cot.yaml     # id: cot
    topo-verifier.yaml  # id: verifier
```

---

## Related documentation

- [dataset.md](dataset.md) — dataset manifest format
- [architecture.md](architecture.md) — overall benchmark pipeline
- [plugins-reference.md](plugins-reference.md) — plugin injection via overlays
