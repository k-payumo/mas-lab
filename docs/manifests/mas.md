# MAS manifest (`kind: MAS`)

**Package:** `mas-runtime` · **Schema:** `mas.schema.yaml` · **apiVersion:** `mas/v1`

Declares **multi-agent composition**: who participates, how control flows between agents,
and default resource hooks at the system level.

---

## Responsibilities

| Area | `spec` fields | Role |
|------|---------------|------|
| Participants | `agency.agents[]` | `id` + `ref` to agent manifests (or inline definitions) |
| Topology | `workflow` | `entry`, `nodes[].delegates_to`, optional `plugin` for custom WorkflowContract |
| Transport | `transport` | High-level comm mode (`local`, `a2a`, emulation flags) |
| Shared tools | `tools_ref` | Default logical tool-set (resolved via infra ToolRegistry) |
| Infra wiring | `infra_refs[]` | Paths to `infra/v1` manifests / bundles |
| Memory artifacts | `memory_stores` | Episodic / semantic / procedural store paths |
| Telemetry | `telemetry.path` | Default events.jsonl location |
| System intent | `intent` (top-level) | Summary for emulation / agent cards |

Inter-agent **delegation graph** lives here; per-agent **delegation policy** lives on
Agent `collaboration`.

---

## Mealy product view

```text
User input → workflow.entry agent → (delegation edges) → specialist agents
Each agent: own design_pattern Mealy machine + shared bus/transport
```

See [workflow-contract.md](../workflow-contract.md).

---

## Patches

Topology-switching overlays replace `spec.patch.workflow` or `spec.patch.agents` — see
[overlay.md](overlay.md) and [overlays.md](../overlays.md).

---

## Schema source

`GET /api/schemas/mas` · file `runtime/.../mas.schema.yaml`

---

## See also

- [Agent manifest](agent.md)
- [Tutorial: creating a MAS](../tutorials/02-creating-a-mas/README.md)
- [MAS topology (dev)](../../runtime/docs/dev/schemas/mas-topology.md)
