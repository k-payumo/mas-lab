# Telemetry Attribute Reference

> **Note:** Claris platform integration (ClickHouse storage, `mas-lab oxp` CLI)
> is provided by proprietary extensions not shipped in this open-source
> repository. This document describes the full attribute contract;
> open-source users can ignore Claris-specific sections.

This document defines **which OTel span attributes are required or recommended**
at each conformance level (L1–L4), explains how the ClickHouse storage layer
derives materialized columns, and shows the exact coverage provided by each MAS
telemetry component.

---

## 1. Architecture Overview

```
MAS Runtime                   OTel Pipeline                  Claris
─────────────────────────     ─────────────────────────     ─────────────────
ObserveSDKPlugin (live)  ──►  OTel Collector → ClickHouse ─► claris-api
                                otel_traces table              (UI, oxp apps list)
MasOtelConverter (batch) ──►                                   claris-lib/dal
  mas-lab telemetry push                                        (KG, metrics workers)
SpanSpec Validator        ◄── validates JSONL before push
```

The **ClickHouse `otel_traces` table** materializes three derived columns at
insert time from `SpanAttributes` — these are what Claris queries directly:

| Derived column    | Expression                                                   |
|-------------------|--------------------------------------------------------------|
| `application_id`  | `SpanAttributes['application_id']`                           |
| `agent_id`        | `SpanAttributes['agent_id']`                                 |
| `session_id`      | UUID portion of `session.id` (substring after first `_`)     |

The `session_id` derivation:

```sql
DEFAULT multiIf(
  position(SpanAttributes['session.id'], '_') > 0,
  substring(SpanAttributes['session.id'], position(SpanAttributes['session.id'], '_') + 1),
  SpanAttributes['session.id']
)
```

So a value like `my-app_64002d33-6bae-40fb-86db-d16d4203a84e` yields
`session_id = 64002d33-6bae-40fb-86db-d16d4203a84e`.

---

## 2. Span Naming Convention

Claris identifies span types by the **suffix after the last dot** in `SpanName`:

| Suffix    | Span type  | Example `SpanName`           | What Claris does                  |
|-----------|------------|------------------------------|-----------------------------------|
| `.agent`  | Agent call | `trip-planner.agent`         | Lists as agent, extracts I/O      |
| `.chat`   | LLM call   | `ChatOpenAI.chat`            | Token counting, model listing     |
| `.tool`   | Tool call  | `search_web.tool`            | Tool detail UI                    |
| (other)   | Internal   | `session.end`, `LLMCallEnd`  | No Claris feature triggered       |

---

## 3. Conformance Levels

### L1 — GenAI Semantic Conventions

Required for any span that involves an LLM call.

| Attribute                      | Type   | Required for               |
|--------------------------------|--------|----------------------------|
| `gen_ai.system`                | string | Chat (`.chat`) spans       |
| `gen_ai.operation.name`        | string | Chat spans                 |
| `gen_ai.request.model`         | string | LLM identification in UI   |
| `gen_ai.usage.prompt_tokens`   | int    | Token cost computation     |
| `gen_ai.usage.completion_tokens` | int  | Token cost computation     |
| `gen_ai.prompt.{i}.role`       | string | Chat span detail UI        |
| `gen_ai.prompt.{i}.content`    | string | Chat span detail UI        |
| `gen_ai.completion.{i}.role`   | string | Chat span detail UI        |
| `gen_ai.completion.{i}.content`| string | Chat span detail UI        |

Fallback token key also read: `llm.usage.total_tokens`.

### L2 — Claris Minimum (Apps List)

Required on **every span** for Claris to recognize the session.

| Attribute       | Type   | Required value format         | Why it matters                                     |
|-----------------|--------|-------------------------------|----------------------------------------------------|
| `application_id`| string | App name (e.g. `my-mas-app`)  | `application_id` derived column ≠ '' → app visible |
| `session.id`    | string | `{app_name}_{uuid4}`          | `session_id` derived column ≠ '' → session counted |

The app name prefix in `session.id` is stripped by ClickHouse.
All Claris `WHERE session_id != ''` and `WHERE application_id != ''` filters
rely on these two attributes.

### L3 — Claris Full Feature Set

Required for agents listing, token metrics, and span detail UI.

#### Agent spans (`SpanName LIKE '%.agent'`)

| Attribute                    | Type   | Required | Notes                                          |
|------------------------------|--------|----------|------------------------------------------------|
| `application_id`             | string | yes      | Inherited via L2                               |
| `session.id`                 | string | yes      | Inherited via L2                               |
| `agent_id`                   | string | **yes**  | Populates `agent_id` derived column; used in agents-per-app query. Value should be `{agent_name}` (without `.agent` suffix) or `{agent_name}.agent` — Claris splits on `.` to extract base name. |
| `ioa_observe.entity.input`   | string | rec.     | Agent input shown in span detail UI            |
| `ioa_observe.entity.output`  | string | rec.     | Agent output shown in span detail UI           |
| `ioa_observe.entity.name`    | string | rec.     | Human-readable agent name                      |
| `ioa_observe.span.kind`      | string | rec.     | `agent`                                        |
| `mas.agent.id`               | string | rec.     | MAS-native agent identifier               |
| `mas.boundary`               | string | rec.     | `AgentCall`                                    |

#### LLM/chat spans (`SpanName LIKE '%.chat'`)

| Attribute                        | Type   | Required | Notes                                    |
|----------------------------------|--------|----------|------------------------------------------|
| `application_id`                 | string | yes      | Inherited via L2                         |
| `session.id`                     | string | yes      | Inherited via L2                         |
| `agent_id`                       | string | yes      | Links LLM call to parent agent           |
| `gen_ai.request.model`           | string | **yes**  | Model listing in app overview            |
| `gen_ai.usage.prompt_tokens`     | int    | **yes**  | Token cost calculation (ClickHouse expr: `toFloat64OrZero(SpanAttributes['gen_ai.usage.prompt_tokens'])`) |
| `gen_ai.usage.completion_tokens` | int    | **yes**  | Token cost calculation                   |
| `gen_ai.system`                  | string | rec.     | e.g. `openai`, `anthropic`               |
| `gen_ai.prompt.{i}.role`         | string | rec.     | Conversation turn display                |
| `gen_ai.prompt.{i}.content`      | string | rec.     | Conversation turn display                |
| `gen_ai.completion.{i}.role`     | string | rec.     | Response display                         |
| `gen_ai.completion.{i}.content`  | string | rec.     | Response display                         |
| `mas.llm.model`                  | string | rec.     | MAS-native (complement to gen_ai)        |
| `mas.boundary`                   | string | rec.     | `LLMCall`                                |

#### Tool spans (`SpanName LIKE '%.tool'`)

| Attribute                    | Type   | Required | Notes                                         |
|------------------------------|--------|----------|-----------------------------------------------|
| `application_id`             | string | yes      | Inherited via L2                              |
| `session.id`                 | string | yes      | Inherited via L2                              |
| `agent_id`                   | string | yes      | Links tool call to parent agent               |
| `ioa_observe.entity.input`   | string | **yes*** | Tool input shown in span detail UI — **only if `ScopeName = "ioa.observe.tracer"`**. Otherwise Claris looks for `traceloop.entity.input`. |
| `ioa_observe.entity.output`  | string | **yes*** | Tool output in span detail UI                 |
| `traceloop.entity.input`     | string | alt.     | Used when `ScopeName ≠ "ioa.observe.tracer"`  |
| `traceloop.entity.output`    | string | alt.     | Used when `ScopeName ≠ "ioa.observe.tracer"`  |
| `mas.tool.name`              | string | rec.     | MAS-native tool identifier                    |
| `mas.boundary`               | string | rec.     | `ToolCall`                                    |

> **Critical:** Claris selects the input/output attribute key based on
> `ScopeName`. The ioa_observe path is triggered by `ScopeName = "ioa.observe.tracer"`.

### L4 — MAS Full Taxonomy

For complete Knowledge Graph construction and performance scoring.

| Attribute                              | Spans          | Notes                                     |
|----------------------------------------|----------------|-------------------------------------------|
| `mas.boundary`                         | all            | `AgentCall`, `LLMCall`, `ToolCall`, etc.  |
| `mas.agent.id`                         | all            | Stable agent identifier                   |
| `mas.run.id`                           | all            | Run/invocation UUID                       |
| `mas.session.id`                       | all            | Session UUID (same as uuid in session.id) |
| `mas.llm.model`                        | LLM spans      |                                           |
| `mas.llm.messages`                     | LLM spans      | Encoded prompt history                    |
| `mas.llm.response`                     | LLM spans      | Response text                             |
| `mas.llm.finish_reason`                | LLM spans      |                                           |
| `mas.llm.temperature`                  | LLM spans      |                                           |
| `mas.llm.max_tokens`                   | LLM spans      |                                           |
| `metrics.token.input`                  | LLM spans      | MAS-native token count (complement to gen_ai) |
| `metrics.token.output`                 | LLM spans      | MAS-native token count                    |
| `mas.tool.name`                        | Tool spans     |                                           |
| `mas.tool.input`                       | Tool spans     |                                           |
| `mas.tool.output`                      | Tool spans     |                                           |
| `mas.tool.category`                    | Tool spans     |                                           |
| `mas.memory.type`                      | Memory spans   |                                           |
| `mas.memory.operation`                 | Memory spans   | `read` / `write`                          |
| `mas.transition.type`                  | Transition spans|                                          |
| `ioa_observe.agent.sequence`           | Agent spans    | Ordering within session                   |
| `ioa_observe.agent.previous`           | Agent spans    | Previous agent in chain                   |
| `ioa_observe.association.properties.*`| Agent spans    | LangGraph node/step metadata              |
| `session.ended_at`                     | `session.end`  | For waterfall viewer end anchor           |
| `ioa_start_time`                       | all            | Wall-clock start for waterfall positioning |

---

## 4. Component Coverage Matrix

### 4.1 ObserveSDKPlugin (live runtime, `observe_sdk/plugin.py`)

Tracer name: `"mas-observe-sdk"` → `ScopeName = "mas-observe-sdk"`.

| Attribute                      | L  | Emitted? | Notes                                                        |
|--------------------------------|----|----------|--------------------------------------------------------------|
| `application_id`               | L2 | ✅ yes   | `_L2SpanProcessor.on_start` injects on every span           |
| `session.id`                   | L2 | ✅ yes   | `_L2SpanProcessor.on_start` injects on every span           |
| `agent_id`                     | L3 | ❌ no    | Needs `SpanAttributes['agent_id']`; plugin only sets `mas.agent.id` |
| SpanName `%.agent`             | L3 | ✅ yes   | `{agent_id}.agent` format used                              |
| SpanName `%.chat`              | L3 | ✅ yes   | `{ModelClass}.chat` format (e.g. `ChatOpenAI.chat`)         |
| SpanName `%.tool`              | L3 | ✅ yes   | `{tool_name}.tool` format                                   |
| `gen_ai.request.model`         | L1 | ❌ no    | Uses `mas.llm.model` instead                                |
| `gen_ai.usage.prompt_tokens`   | L1 | ❌ no    | Uses `mas.llm.usage.prompt_tokens` instead                  |
| `gen_ai.usage.completion_tokens`| L1| ❌ no    | Uses `mas.llm.usage.completion_tokens` instead              |
| `gen_ai.prompt.{i}.role`       | L1 | ❌ no    | Not emitted                                                 |
| `gen_ai.completion.{i}.role`   | L1 | ❌ no    | Not emitted                                                 |
| `ioa_observe.entity.input`     | L3 | ✅ yes   | On agent and tool spans                                     |
| `ioa_observe.entity.output`    | L3 | ✅ yes   | On agent and tool spans                                     |
| `ScopeName = "ioa.observe.tracer"` | L3 | ❌ no | Scope is `mas-observe-sdk` → Claris uses traceloop path for tools |
| `ioa_observe.span.kind`        | L3 | ✅ yes   | `agent`, `tool`, `workflow`                                 |
| `mas.agent.id`                 | L4 | ✅ yes   |                                                             |
| `mas.boundary`                 | L4 | ✅ yes   | `AgentCall`, `LLMCall`, `ToolCall`, etc.                    |
| `mas.llm.model`                | L4 | ✅ yes   | MAS-native; not read by Claris for metrics                  |
| `ioa_start_time`               | L4 | ❓ ?     | Needs verification                                          |
| `session.ended_at`             | L4 | ❓ ?     | Needs verification                                          |

**Known gaps for ObserveSDKPlugin:**

1. **`agent_id` SpanAttribute missing** → agents not listed in `oxp apps list` app detail  
2. **`gen_ai.*` attributes missing** → no token/cost charts in Claris dashboard  
3. **`ScopeName` mismatch** → tool span input/output not shown in Claris UI (Claris looks for `traceloop.entity.*` because scope ≠ `"ioa.observe.tracer"`)

### 4.2 MasOtelConverter (batch replay, `otel/converter.py`)

| Attribute                      | L  | Emitted? | Notes                                                        |
|--------------------------------|----|----------|--------------------------------------------------------------|
| `application_id`               | L2 | ✅ yes   | Injected in `_open()` when `_app_name` is set               |
| `session.id`                   | L2 | ✅ yes   | Injected as `{app_name}_{run_id}` in `_open()`              |
| `agent_id`                     | L3 | ❌ no    | Uses `mas.agent.id`; no `agent_id` SpanAttribute            |
| SpanName `%.agent`             | L3 | ❌ no    | Uses `AgentCall`, `AgentCallEnd` etc.                       |
| SpanName `%.chat`              | L3 | ❌ no    | Uses `LLMCall`, `LLMCallEnd` etc.                           |
| SpanName `%.tool`              | L3 | ❌ no    | Uses `ToolCall`, `ToolCallEnd` etc.                         |
| `gen_ai.request.model`         | L1 | ❌ no    | Uses `mas.llm.model`                                        |
| `gen_ai.usage.prompt_tokens`   | L1 | ❌ no    | Uses `metrics.token.input`                                  |
| `gen_ai.usage.completion_tokens`| L1| ❌ no    | Uses `metrics.token.output`                                 |
| `gen_ai.prompt.{i}.role`       | L1 | ❌ no    | Uses `mas.llm.messages` (encoded full history)              |
| `ioa_observe.entity.input`     | L3 | ❌ no    | Uses `mas.input` / `mas.output`                             |
| `ioa_observe.entity.output`    | L3 | ❌ no    |                                                             |
| `mas.agent.id`                 | L4 | ✅ yes   |                                                             |
| `mas.boundary`                 | L4 | ✅ yes   |                                                             |
| `mas.llm.model`                | L4 | ✅ yes   |                                                             |
| `mas.llm.messages`             | L4 | ✅ yes   |                                                             |
| `mas.llm.response`             | L4 | ✅ yes   |                                                             |
| `metrics.token.input`          | L4 | ✅ yes   |                                                             |
| `metrics.token.output`         | L4 | ✅ yes   |                                                             |

**Known gaps for MasOtelConverter:**

1. **Span name convention** → no `.agent`/`.chat`/`.tool` suffix → no Claris feature activates
2. **`agent_id` missing** → agents list empty in Claris  
3. **`gen_ai.*` attributes missing** → no token/cost metrics in Claris
4. **`ioa_observe.entity.*` missing** → no input/output in span detail UI

> `MasOtelConverter` uses the MAS-native naming convention (`mas.*`).
> It does not produce ioa_observe-compatible or GenAI semconv spans.
> Data pushed with `mas-lab telemetry push` will appear in `oxp apps list`
> (apps + sessions counted) but will have no agents, tokens, or span details.

### 4.3 SpanSpec Validator

The validator checks spans before or after push. Current level coverage:

| Level | Rule checked                                             | Status |
|-------|----------------------------------------------------------|--------|
| L1    | `gen_ai.system` present on GenAI spans                  | ✅     |
| L1    | `gen_ai.operation.name` present on GenAI spans          | ✅     |
| L2    | `application_id` on **every** span                      | ✅     |
| L2    | `session.id` on **every** span                          | ✅     |
| L3    | `agent_id` SpanAttribute on agent spans                 | ❌ not checked |
| L3    | SpanName ends in `.agent`/`.chat`/`.tool`               | ❌ not checked |
| L3    | `gen_ai.usage.prompt_tokens` on LLM spans               | ❌ not checked |
| L3    | `gen_ai.request.model` on LLM spans                     | ❌ not checked |
| L3    | `ioa_observe.entity.input/output` on agent/tool spans   | ❌ not checked |
| L4    | `mas.boundary` on all spans                             | ✅ (AgentCall shape) |
| L4    | `mas.agent.id` on all spans                             | ✅ (AgentCall shape) |

---

## 5. Gap Analysis and Recommendations

### Gap 1: `agent_id` SpanAttribute not set by plugin or converter

**Impact:** `agent_id` derived column = `""` → `applications_with_sessions_and_tokens_query` returns empty agents array → app detail page shows no agents.

**Fix for ObserveSDKPlugin:** Add `agent_span.set_attribute("agent_id", f"{agent_id}.agent")` on agent span creation (line ~299 in `plugin.py`). Also set on LLM and tool child spans: `span.set_attribute("agent_id", f"{agent_id}.agent")`.

**Fix for MasOtelConverter:** Add `"agent_id": f"{ev.get('agent_id', '')}.agent"` to agent span attrs in `_agent_call_start()` and child spans.

### Gap 2: `gen_ai.*` attributes missing from both components

**Impact:** `toFloat64OrZero(SpanAttributes['gen_ai.usage.prompt_tokens'])` → always 0 → token/cost charts show zero. `SpanAttributes['gen_ai.request.model']` → empty → LLM list missing.

**Fix for ObserveSDKPlugin (LLM spans):**

```python
# In on_llm_end / on_chat_model_end callback:
llm_span.set_attribute("gen_ai.request.model", str(data.get("model", "")))
for token_key, gen_ai_key in [
    ("prompt_tokens", "gen_ai.usage.prompt_tokens"),
    ("completion_tokens", "gen_ai.usage.completion_tokens"),
]:
    if token_key in usage:
        llm_span.set_attribute(gen_ai_key, int(usage[token_key]))
```

**Fix for MasOtelConverter (LLM spans):**

```python
attrs["gen_ai.request.model"] = ev.get("model") or "unknown"
if tokens := ev.get("tokens", {}):
    if "prompt_tokens" in tokens:
        attrs["gen_ai.usage.prompt_tokens"] = int(tokens["prompt_tokens"])
    if "completion_tokens" in tokens:
        attrs["gen_ai.usage.completion_tokens"] = int(tokens["completion_tokens"])
```

### Gap 3: Span name convention — MasOtelConverter uses MAS-native names

**Impact:** Claris queries `SpanName LIKE '%.chat'` to find LLM spans and `SpanName LIKE '%.agent'` to find agent spans. `MasOtelConverter` emits `LLMCall`, `AgentCall`, etc. — none match.

**Options:**

- **Option A (recommended):** Add Claris-compatible aliases as secondary span names by changing `MasOtelConverter` span name pattern: use `{agent_id}.agent` for agent spans, `{model}.chat` for LLM spans, `{tool_name}.tool` for tool spans.
- **Option B:** Extend Claris query to also match MAS-native span names via `OR SpanName IN ('AgentCall', ...)`.

Option A is preferred — it makes batch-pushed traces fully compatible with Claris without touching Claris code.

### Gap 4: `ScopeName` mismatch for tool span details

**Impact:** ObserveSDKPlugin tracer name is `"mas-observe-sdk"`. Claris checks `ScopeName = "ioa.observe.tracer"` to select the tool I/O attribute key. With the wrong scope name, Claris looks for `traceloop.entity.input/output`, which the plugin doesn't emit → tool span detail UI shows no input/output.

**Fix:** Either change the tracer name to `"ioa.observe.tracer"`:

```python
def _get_tracer() -> trace_api.Tracer:
    return trace_api.get_tracer("ioa.observe.tracer")
```

Or add `traceloop.entity.input/output` as aliases alongside `ioa_observe.entity.input/output` in the plugin.

### Gap 5: SpanSpec L3 rules not implemented

**Impact:** `mas-lab telemetry validate --level L2` passes, but L3 gaps (missing `gen_ai.*`, wrong span names, missing `agent_id` SpanAttribute) are not detected.

**Fix:** Add L3 shape checks to the span validator:

- `AgentCall` shape: require `agent_id` attribute
- `LLMCall` shape: require `gen_ai.request.model`, `gen_ai.usage.prompt_tokens`, `gen_ai.usage.completion_tokens`
- SpanName pattern rule: spans with `mas.boundary = LLMCall` should have SpanName ending in `.chat`

---

## 6. Quick Reference Card

| I need Claris to…                    | Required attributes                                                      |
|--------------------------------------|--------------------------------------------------------------------------|
| Show my app in `oxp apps list`       | `application_id` + `session.id` on **every span**                       |
| Count sessions for my app            | (same as above)                                                          |
| List agents in app detail            | `agent_id` SpanAttribute on agent/child spans + SpanName `%.agent`      |
| Show token/cost charts               | SpanName `%.chat` + `gen_ai.usage.prompt_tokens/completion_tokens`       |
| Show LLM names used                  | SpanName `%.chat` + `gen_ai.request.model`                               |
| Show agent input/output in span UI   | SpanName `%.agent` + `ioa_observe.entity.input/output`                   |
| Show tool input/output in span UI    | SpanName `%.tool` + ScopeName `"ioa.observe.tracer"` + `ioa_observe.entity.input/output` |
| Show chat turns in span UI           | SpanName `%.chat` + `gen_ai.prompt.{i}.role/content` + `gen_ai.completion.{i}.role/content` |
| Enable performance scoring (KG)      | All of the above + `mas.boundary` + `mas.agent.id` + session graph complete |
| Show waterfall timeline              | `ioa_start_time` on all spans + `session.end` span with `session.ended_at` |

---

## 7. Validation Commands

```bash
# Check L2 compliance (application_id + session.id on every span)
mas-lab telemetry validate events.jsonl --level L2

# Check L1 compliance (GenAI semconv for LLM spans)
mas-lab telemetry validate events.jsonl --level L1

# Strict mode: treat warnings as errors
mas-lab telemetry validate events.jsonl --level L2 --strict

# Push and verify app appears in Claris
mas-lab telemetry push events.jsonl --app-name my-app
mas-lab oxp apps list
```
