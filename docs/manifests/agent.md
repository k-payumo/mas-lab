# Agent manifest (`kind: Agent`)

**Package:** `mas-runtime` · **Schema:** `agent.schema.yaml` · **apiVersion:** `mas/v1`

Declares one **Mealy machine** participant: how it reasons, what it can call, what context it
sees, and which plugins hook its trajectory.

---

## Responsibilities

| Area | `spec` fields | Trajectory impact |
|------|---------------|-------------------|
| Reasoning loop | `design_pattern` | Selects DesignPatternContract (ReAct, CoT, …) — intra-agent δ transitions |
| Delegation | `collaboration` | How to pick among `delegates_to` peers (topology is on MAS) |
| Context window | `context_manager` | Stack / sliding-window / summarising |
| Prompt / role | `role`, `context`, `intent` | System prompt assembly |
| Models | `models[]` | LLM routing (ids, temperature, max_tokens) |
| Tools | `tools`, `tools_ref` | ToolContract surface |
| Skills | `skills`, `context_manager.skills` | Context facets + `consult_skills` |
| Memory | `memory`, `memory_seed` | Stores + startup seeds |
| Hooks | `plugins[]` | Governance, guardrails, telemetry plugins on hook plane |
| Execution bounds | `execution` | Timeouts, retries |

---

## Composition

- **Standalone:** single `agent.yaml` run via `mas-ctl` / `mas-lab run`.
- **In a MAS:** referenced by `MAS.spec.agency.agents[].ref`.
- **Inline:** full agent spec embedded in MAS (studio export) — same fields under agent entry.
- **Patched:** `Patch.spec.patch.agents.<id>` or global `design_pattern` / `tools_remove`.

---

## Reference forms

```yaml
design_pattern:
  ref: module://my_pkg.patterns.MyCoT   # plugin locator
  # or type: react
skills:
  - triage-protocol
  - "@sre-skills/memory-protocol"       # library id
role:
  instructions_ref: "./prompts/broker.md"
```

---

## Schema source

```bash
# From installed package
python -c "from mas.lab.schemas.paths import runtime_schema_dir; print(runtime_schema_dir() / 'agent.schema.yaml')"

# From controller
curl http://localhost:9000/api/schemas/agent
```

---

## See also

- [MAS manifest](mas.md) — topology and transport
- [Overlay manifest](overlay.md) — overrides
- [Tutorial: building an agent](../tutorials/01-building-an-agent/README.md)
- [Design patterns](../../runtime/docs/design-patterns.md)
