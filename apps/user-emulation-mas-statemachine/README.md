# user-emulation-mas-statemachine

> **Advanced example.** Demonstrates how to load and use an **external design-pattern plugin**
> (`StatefulReact`) that is NOT part of `agent-runtime`'s built-in registry.

This MAS contains a single consumer agent that alternates between two states —
`QUERY` and `EVAL` — driven by an FSM-based ReAct extension implemented in
`artifacts/plugins/dp_stateful_react.py`. The agent calls the trip-planner MAS
as a downstream MCP tool, then rates the response quality.

---

## Canonical Identifiers

- Packaged URI: `pkg://user_emulation_mas_statemachine/mas.yaml`
- Source checkout manifest: `ctl/examples/user-emulation-mas-statemachine/mas.yaml`

Use the packaged URI in labs and shared documentation. Use the source checkout
path when you are running directly from this repository tree.

---

## Architecture

```text
consumer (StatefulReact FSM)
    │
    │  QUERY state → generate travel question → call trip_planner tool
    │  EVAL  state → rate response quality (4 dimensions)
    │  loop up to max_total_steps
    ▼
trip-planner MAS (external, via MCP)
```

The `StatefulReact` plugin is loaded at **runtime** via `plugin_path`:

```yaml
design_pattern:
  type: stateful_react
  plugin_path: ../../artifacts/plugins/dp_stateful_react.py
```

This is the recommended pattern for custom design patterns that are not yet
part of `agent-runtime`'s registry.

> ⚠️ The `StatefulReact` plugin is **not production-tested**. This example is
> intentionally labelled "advanced" to illustrate external plugin mechanics only.

---

## Files

```text
user-emulation-mas-statemachine/
├── mas.yaml                              # MAS manifest (App kind)
├── agents/
│   └── consumer/
│       └── agent.yaml                    # Consumer agent with external plugin
├── artifacts/
│   └── plugins/
│       └── dp_stateful_react.py          # FSM-based StatefulReact plugin
└── flavours/
    ├── local.yaml                         # Local LLM flavour
    └── mock.yaml                          # Mock flavour (no API calls)
```

---

## Prerequisites

- `uv pip install -e agent-runtime -e mas-ctl` from the workspace root
- A running trip-planner MAS (or mock it via `flavours/mock.yaml`)
- API key for the configured model (or use the mock flavour)

---

## Running

```bash
# From workspace root — uses mock LLM (no API key required)
mas-ctl run-mas mas-ctl/examples/user-emulation-mas-statemachine/mas.yaml \
  --flavour mas-ctl/examples/user-emulation-mas-statemachine/flavours/mock.yaml

# With real LLM
mas-ctl run-mas mas-ctl/examples/user-emulation-mas-statemachine/mas.yaml \
  --flavour mas-ctl/examples/user-emulation-mas-statemachine/flavours/local.yaml
```

---

## How External Plugins Work

`agent-runtime` resolves `plugin_path` relative to the `agent.yaml` that declares it.
The plugin file must expose a class that implements the `DesignPatternPlugin` protocol.

```text
agent.yaml
  └── design_pattern.plugin_path: ../../artifacts/plugins/dp_stateful_react.py
           └── class StatefulReactPlugin(DesignPatternPlugin):
                   def on_pre_llm_call(self, ctx) -> str: ...
```

The plugin is loaded via `importlib` at startup. No installation step is needed —
just point the path to the `.py` file. This makes it easy to prototype new patterns
without modifying `agent-runtime`.

---

## Related

- [`mas-ctl/examples/trip-planner/`](../trip-planner/) — the MAS called as a downstream tool
- [`agent-runtime/docs/design-patterns.md`](../../agent-runtime/docs/design-patterns.md) — design pattern reference
- [`agent-runtime/src/mas/runtime/plugins/`](../../agent-runtime/src/mas/runtime/plugins/) — built-in pattern registry
