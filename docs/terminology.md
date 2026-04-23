# Terminology & Telemetry Identifiers (Runtime + Controller)

**Purpose**: reconcile overloaded terms (task/skill/prompt/pattern/state machine) and define a stable terminology for observability.

This document is runtime- and controller-centric. Application-specific examples belong in separate use-case docs.

---

## 1) The four concepts that must be decoupled

We routinely mix these four, but they are separable layers:

1) **System prompt (LLM safety + operating constraints)**
- A provider/model-facing instruction layer.
- Examples: safety posture, response format requirements, tool-calling schema constraints.
- **Should not encode business logic**.

2) **Role / Intent prompt (business intent)**
- What the agent is supposed to do in the domain.
- Examples: “triage support requests”, “write an impact assessment”, “prepare a test plan”.

3) **Design Pattern (DP) / Reasoning Strategy**
- A control policy over primitives: how the agent sequences `llm_call`, `tool_call`, `memory_*`, `send_*`.
- Examples: ReAct, Plan-and-Execute, Tree-of-Thoughts (ToT), Reflexion.
- The DP may ship **protocol prompts** (how to structure actions / plans), but it is not the business role.

4) **Main loop + State machine (orchestration skeleton)**
- The lifecycle controller that receives events, applies transitions, runs hooks, and dispatches primitives.
- This is where correlation IDs and invariants live.

**Rule of thumb**:
- Prompts = *text resources* (system or role or protocol)
- DP = *strategy* (decides next intended action)
- State machine = *control-flow model* (what phases exist / allowed transitions)
- Main loop = *implementation* of orchestration (execute the model + hooks + primitives)

---

## 2) Canonical runtime vocabulary (with French synonyms)

| Canonical term | French synonym(s) | What it is | What it is NOT |
|---|---|---|---|
| **Session** | session | A user-facing interaction context (may span multiple tasks) | Not a run; not a DP |
| **Run** / **MAS Run** | exécution, run | One execution instance (monolith or distributed) | Not a task |
| **Agent Run** | exécution d’agent | One agent’s execution slice within a run | Not “the agent definition” |
| **Task** (Work Unit) | tâche (unité de travail) | A unit of work assigned to an agent; TBAC can authorize at this boundary | Not a DP step |
| **DP (Design Pattern)** | pattern de raisonnement | A strategy used inside a task to decide next actions | Not the role prompt |
| **DP phase / step** | phase/itération | Internal DP progression (plan, execute, critique, finalize…) | Not the task itself |
| **Workflow** | workflow, chaîne | A higher-level structured procedure (often a DP variant) | Not necessarily a state machine |
| **Skill** | compétence | A named capability bundle (often a *toolset* + constraints) | Not a task |
| **Tool** | outil | A callable capability (local function or remote via MCP) | Not a DP |
| **Memory** | mémoire | State store mediated by contracts (read/write/checkpoint) | Not “the prompt” |

### Key disambiguations

- **Task vs Skill**:
  - Task = *what is assigned* (work unit).
  - Skill = *what is available* (capability bundle).

- **Tool vs Skill**:
  - Tool = one callable.
  - Skill = a named set of tools + constraints + prompt fragments (optional).

- **Workflow vs DP**:
  - DP is the “control policy”.
  - Workflow is a *structured procedure* that a DP may implement (e.g., Plan-and-Execute is both a DP and a workflow).

- **Workflow vs controller agent**:
  - A workflow is often best understood as the declaration of a controller
    agent's orchestration surface.
  - The controller may be fully deterministic, fully agentic, or mixed.
  - A separate workflow engine is therefore optional infrastructure, not the
    canonical semantic model.

- **Deterministic workflow vs deterministic agent**:
  - They should be treated as the same architectural extreme.
  - A deterministic workflow is a controller agent whose delegation,
    context-selection, and transition logic are fixed by declaration.

---

## 3) Business logic vs deployment logic (declarative separation)

### Business logic (should be stable across environments)
- role/intent prompt resources
- tool schemas and tool implementations (domain logic)
- policies (allowlists, redaction, memory retention)
- DP selection constraints (allowed patterns)

### Deployment logic (should be swappable via flavours)
- communication transport (A2A/SLIM, message bus, local CLI IO)
- tool transport (local call vs MCP)
- telemetry backend (JSONL vs OTel)
- credentials, endpoints, ports

**Example**: “needs A2A” is almost always a *deployment* concern.
- In business logic you declare: “requires Communication Plane” (semantic contract).
- In deployment you choose: A2A vs another transport.

---

## 4) Observability: what we want to reconstruct

Given only telemetry, we may want to reconstruct:
- **Session type**: conversational session, batch run, evaluation run
- **Workflow type**: plan-execute, react-loop, critique-then-finalize
- **DP identity**: which pattern was used
- **Task boundaries**: the unit relevant for TBAC and audit

There are two approaches:

1) **Explicit reconstruction (preferred)**
- DP/workflow/session are emitted as first-class attributes.
- No heuristics needed.

2) **Heuristic reconstruction (fallback)**
- Infer DP/workflow from call sequences and payload shapes.
- Useful for legacy traces, but brittle.

**Recommendation**: standardize identifiers so explicit instrumentation is cheap and consistent.

---

## 5) Standard identifiers (recommended)

We recommend URN-like identifiers (aligned with `docs/semantic-protocols.md` guidance).

### Core correlation IDs
- `session.id`: e.g., `session:customer-123:2026-02-15T10:22Z`
- `run.id` / `mas_run.id`: e.g., `run:005727d4-...`
- `agent_run.id`: e.g., `agent_run:run:...:agent:support_triage`
- `task.id`: e.g., `task:run:...:0007`

### Agent + artifacts
- `agent.id`: `agent:support_triage`
- `agent.version`: semantic version of the agent artifact
- `manifest.id`: `manifest:agent:support_triage@1.2.0`

### DP / workflow
- `dp.id`: `dp:react@v1`, `dp:plan_execute@v1`, `dp:tot@v1`
- `dp.phase`: `decide`, `plan`, `execute`, `critique`, `finalize`
- `dp.step_id`: `step:003` (scoped to task)
- `workflow.id` (optional): `wf:incident_triage@v2`

### Calls (primitives)
- `llm.call_id`, `tool.call_id`, `memory.op_id`, `comm.msg_id`
- Each call should carry: `task.id`, `dp.id` (if known), `dp.phase`, `dp.step_id`

---

## 6) How TBAC fits

**TBAC (Task-Based Access Control)** is naturally expressed at the **Task** boundary.

- A policy plugin can authorize a task at start (`pre_task_start`).
- Tool-level enforcement remains necessary (`pre_tool_call`), but TBAC gives a higher-level gate:
  - “this task is allowed to open tickets”
  - “this task is read-only”

Telemetry implication:
- `task.id` must exist.
- Policy decisions should be emitted with `task.id` and `policy.decision_id`.

---

## 7) Minimal telemetry fields to standardize (ontology)

If we standardize only a handful of fields, we get most of the reconstruction power:

- **Identity/correlation**: `timestamp`, `run.id`, `agent.id`, `agent_run.id`, `task.id`
- **Control**: `state` (Mealy state), `event.type`
- **DP**: `dp.id`, `dp.phase`, `dp.step_id`
- **Primitive**: `primitive.type` in `{llm_call, tool_call, memory_op, comm_op}`
- **Outcome**: `status` in `{ok, error, blocked}`

Optional but valuable:
- `workflow.id`
- `session.id`
- `manifest.id`

---

## 8) Practical guidance: avoid mixing names across layers

Common anti-patterns:
- Calling a **toolset** a “task” (should be a skill).
- Calling a **unit of work** a “skill” (should be a task).
- Encoding DP mechanics inside the role prompt.
- Encoding deployment transports (A2A) inside business manifests.

Recommended naming convention in code/docs:
- `Task` for work units.
- `SkillSet` or `ToolSet` for capability bundles.
- `Tool` for callables.
- `ReasoningPattern` (or `DesignPattern`) for DPs.
- `MealyState` / `LifecycleState` for state machine.
- `Orchestrator` for the main loop.

---

## 9) Relationship to OASF

OASF currently captures agent metadata and high-level capabilities (e.g., “llm”, “memory”, “MCP access”).

Recommendation:
- Keep OASF at the *artifact capability* level.
- Put runtime observability identifiers (run/task/dp/step) into telemetry events, not the OASF agent card.

If needed, OASF can reference:
- default `dp.id`
- allowed `dp.id` list

…but correlation IDs remain runtime concerns.
