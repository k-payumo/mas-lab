# Policy: Knowledge Management Lifecycle

**Type**: Governance/Meta-Policy
**Purpose**: Defines how the Agent evolves Private Memory into Shared Skills.
**Goal**: Continuous Improvement without Pollution.

## The Knowledge Lifecycle

### 1. Episodic Experience (Input)
*Source*: `logs/agent_events.jsonl`, `output/{run_id}/`
The Agent executes a task. It succeeds or fails.
- **Example**: "I ran `check_reachability` on `ipt-lss933-o-dae-01` and got a failure: 'Null route'."
- **Status**: Raw, Private, Unstructured.

### 2. Local Insight (Analysis)
*Source*: `aether-analysis/{use_case}/oracle-*.md`
The Agent (or Human Operator) analyzes the episode to find the Root Cause.
- **Example**: "The Null route happened because `o-dae-01` advertised a summary but had no specific routes."
- **Status**: Structured Explanation, Case-Specific.

### 3. Concept Extraction (Generalization)
*Action*: Determine if the insight is Universal or Environmental.
- **Universal**: "Advertising a summary without backing routes is bad in IS-IS/SRv6."
    -> Goes to `skills/network/protocols/knowledge_srv6.md`
- **Environmental**: "In Swisscom topology, `o-dae` routers are boundaries."
    -> Goes to `skills/environment/knowledge_topology_naming.md`

### 4. Skill Promotion (Codification)
*Action*: Create a reusable executable skill (Python/Checklist).
- **Drafting**: Create a generic function `detect_hollow_summary()`.
- **Parameterization**: Remove hardcoded IPs (`fd7c...`). Use variables (`summary_prefix`).
- **Placement**: Save to `skills/checklists/check_isis_summarization.md`.

### 5. Environment Binding (Application)
*Action*: Link the Skill to the Environment via Policy.
- **Policy**: "On all Swisscom L1/L2 routers, run `detect_hollow_summary` daily."
- **Artifact**: `config/mas.json` or `skills/policies/policy_daily_checks.md`.

## Decision Matrix: Where does it go?

| Knowledge Type | Example | Destination | Scope |
|----------------|---------|-------------|-------|
| **Protocol Logic** | "OSPF requires Area 0" | `skills/network/protocols/` | Global (Shared) |
| **Bug Pattern** | "Cisco IOS-XR ECMP bug in v7.1" | `skills/network/devices/` | Vendor-Specific |
| **Site Fact** | "LSS933 is Lausanne" | `skills/environment/` | Local (Private) |
| **Process/Op** | "How to upgrade firmware" | `skills/procedures/` | Operational |
| **Rule/Limit** | "Max 50% link utilization" | `skills/policies/` | Governance |

## Anti-Patterns to Avoid
- **Hardcoding**: putting `fd7c:3f00...` in a Python script in `skills/network/`.
- **Over-Generalization**: Assuming all networks use `ipt-` naming.
- **Orphan Knowledge**: Leaving analysis in `logs/` without extracting the Skill.
