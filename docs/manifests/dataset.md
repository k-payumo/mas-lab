# Dataset manifest (`kind: Dataset`)

**Package:** `mas-lab-bench` · **Schema:** `dataset.schema.yaml` · **apiVersion:** `lab/v1`

Collection of **inputs** to MAS/agents for benchmarks: prompts, multi-turn dialogue, memory
seeds, HITL fixtures, and governance test fields.

The **detailed field reference** lives in [../dataset.md](../dataset.md) (memory seeds, merge
order, session continuity). This page only anchors the manifest in the hub.

---

## Role in the run tuple

```text
run = (mas_config, flavour, memory_state, user_query, turns[, fixtures])
         ↑ experiment    ↑ CLI    ↑ dataset    ↑ dataset   ↑ overlay.params / items
```

Scenario-level memory (e.g. extensions.lab `spec.memory_seed` in overlays) is separate from
per-item `memory_seeds` on dataset items.

---

## Schema highlights

| Field | Purpose |
|-------|---------|
| `spec.items[].prompt` | Initial user message |
| `spec.items[].turns` | Multi-turn; `role: hitl` for operator input |
| `spec.items[].memory_seeds` | Inline list or path to seed YAML |
| `spec.items[].hitl_responses` | Pre-scripted governance approvals (lifecycle-control lab) |
| `spec.items[].ground_truth` | Evaluation reference (alias: `expected_answer`) |
| `spec.items[].trigger` / `expected_governance` | Lifecycle governance benchmarks |

Contract boundaries are expressed through these fields and experiment overlays — there is no
separate `spec.contracts` list on datasets.

---

## Resolution

| Field | Resolution |
|-------|------------|
| `dataset.name` | Global registry → `{lab}/datasets/{name}.yaml` |
| `dataset.app` + `name` | `{app_root}/datasets/{name}.yaml` |
| `dataset.path` | Explicit path (wins) |

---

## See also

- [../dataset.md](../dataset.md) — full reference
- [experiment.md](experiment.md)
- [overlay.md](overlay.md) — scenario memory seeds and params
