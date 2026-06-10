# Runtime manifests (`mas-runtime`)

Execution manifests consumed by **mas-runtime** and **mas-ctl**. Authoritative schemas:
`runtime/src/mas/runtime/manifest/schema/*.schema.yaml`.

Validated by `mas.runtime.manifest.validator` and `mas-lab check`.

---

## Manifest index

| Manifest | Schema file | Reference page |
|----------|-------------|----------------|
| Agent | `agent.schema.yaml` | [agent.md](agent.md) |
| MAS | `mas.schema.yaml` | [mas.md](mas.md) |
| Overlay | `overlay.schema.yaml` | [overlay.md](overlay.md) |
| Workflow topology | `workflow.schema.yaml` | [workflow.md](workflow.md) |
| Flavour | `flavour.schema.yaml` | [flavour.md](flavour.md) |
| Infrastructure | Python models (`infra_manifest.py`) | [infra.md](infra.md) |
| Tool | `tool.schema.yaml` | below |
| ToolBundle | `tool_bundle.schema.yaml` | below |
| PromptBundle | `prompt_bundle.schema.yaml` | below |
| Workspace | `workspace.py` + docs | [user-config.md](../user-config.md) |

API id (controller): `agent`, `mas`, `overlay`, `workflow`, `flavour`, `tool`, `tool-bundle`, `prompt-bundle`.

---

## Tool family

| Kind | Purpose |
|------|---------|
| `Tool` | Single tool definition (parameters, implementation ref) |
| `ToolBundle` | Bundle of tool entries |
| `PromptBundle` | Named prompts for `instructions_ref` XPointer / `@lib#key` |

Agents reference tools by **semantic name** or inline definition; infra `ToolRegistry` maps
logical ids to JSON index files.

---

## Separation rules (config hygiene)

Enforced by `mas-lab check-config` and flavour separation validators:

| Concern | Belongs in |
|---------|------------|
| Model id, temperature | `Agent.spec.models` |
| API base, API keys | `infra/v1` `LLMProxy` (via `infra_refs`) |
| Topology, delegation graph | `MAS.spec.workflow` |
| Protocol / OTel defaults | `Flavour` |
| Scenario-specific behaviour | `Patch` |

---

## Contracts and plugins

Formal **contracts** (hook interception, protocol validation, governance) are documented under
[runtime contracts](../../runtime/docs/dev/contracts/index.md). In manifests, trajectory-shaping
logic is declared primarily via:

- `spec.design_pattern` — intra-agent Mealy step selection
- `spec.collaboration` — delegation decision engine
- `spec.plugins[]` — hook-plane plugins (module_path + class_name)
- MAS `spec.workflow.plugin` — custom `WorkflowContract` registration

---

## Further reading

- [MAS topology (dev)](../../runtime/docs/dev/schemas/mas-topology.md) — narrative reference (verify against schema)
- [Agent manifest (dev)](../../runtime/docs/dev/schemas/agent-manifest.md) — **legacy**; prefer [agent.md](agent.md)
- [Tool definition](../../runtime/docs/dev/schemas/tool-definition.md)
