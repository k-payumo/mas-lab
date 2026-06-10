# Flavour manifest (`kind: Flavour`)

**Package:** `mas-runtime` · **Schema:** `flavour.schema.yaml` · **apiVersion:** `flavour/v1` (or `mas/v1`)

Sits **between** application manifests and infrastructure: deployment profile for protocol,
observability, tool policy, and RAG/skills backend — **without** owning model names or API URLs.

---

## Two aspects (your model)

| Aspect | Flavour sections | Examples |
|--------|------------------|----------|
| **Control / observation** | `observability`, `telemetry`, `tools` (MCP enable, allow-list), `mocking` | OTel backend, span export path, deny dangerous tools |
| **Protocol / comm** | `agent_comm` | `protocol: local \| grpc \| hybrid`, `mode`, `emulation` |

Governance plugins that **alter trajectory** are usually declared on **Agent `plugins[]`** or
via **Patch**; flavour configures the **runtime plane** they attach to.

---

## What does not belong here

| Forbidden in Flavour | Belongs in |
|---------------------|------------|
| `model`, `api_base` | Agent `models` + infra `LLMProxy` |
| `infra_refs` | `mas-workspace.yaml`, MAS `infra_refs`, CLI `--infra-ref` |

Enforced by `FlavourSeparationValidator` and `mas-lab check-config`.

---

## Selection at run time

```bash
mas-ctl run-mas mas.yaml --flavour local --infra-ref ./infra/prod-bundle.yaml
```

`metadata.default_flavour` on MAS provides the default name.

---

## See also

- [Infra manifests](infra.md)
- [Runtime tutorial: flavours](../../runtime/docs/tutorials/05-flavours.md)
- [plugin-flavours.md](../../runtime/docs/plugin-flavours.md)
