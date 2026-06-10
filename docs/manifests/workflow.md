# Workflow manifest (`kind: Workflow`, `workflow/v1`)

**Package:** `mas-runtime` · **Schema:** `workflow.schema.yaml`

Alternate **topology document** using explicit `nodes` and `edges` (graph form). Distinct from
`MAS.spec.workflow` (agent-id delegation lists) but serves the same orchestration role.

Used when:

- Exporting studio / visual editor graphs
- Custom `workflow/v1` automata (see schema for node types)

`MAS` manifests with `apiVersion: mas/v1` and embedded `spec.workflow` are the common case for
deployed apps.

---

## Relation to WorkflowContract

Implementation modules register via `WorkflowContract.register_impl()`. MAS may point to a
custom plugin:

```yaml
spec:
  workflow:
    plugin: ./workflows/my_topology.py
    entry: coordinator
```

Built-ins: dynamic (delegation tools), sequential, moderator — see
[workflow-contract.md](../workflow-contract.md).

---

## API

`GET /api/schemas/workflow`

---

## See also

- [MAS manifest](mas.md)
- [workflow-contract.md](../workflow-contract.md)
