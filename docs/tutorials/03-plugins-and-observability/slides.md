# Tutorial 3 — Plugins & Observability

**From raw events to topology comparison**

`events.jsonl` → telemetry → knowledge graph → plots → evaluation → experiments

## Part A: The Universal Artifact

Every `agent-runtime` execution produces **one file**:

```
traces/events.jsonl
```

```json
{"kind": "execution_start", "agent_id": "qa", "input": "Calculate 17 * 23 ..."}
{"kind": "llm_call_start", "agent_id": "qa", "model": "azure/gpt-4o", ...}
{"kind": "tool_call_start", "tool_name": "calculator", "arguments": {"expression": "17 * 23"}}
{"kind": "tool_call_end",   "tool_name": "calculator", "result": {"result": 391.0}}
{"kind": "governance_checked", "agent_id": "qa", "rule": "tool-whitelist", ...}
```

56 events for a single ReAct run — every LLM call, tool invocation, governance check, and state transition.

## Step 1: Run the Benchmark

```bash
$ cd tutorials/03-plugins-and-observability
$ mas-lab benchmark run experiment.yaml --progress

Running MAS benchmark 't3-observability-patterns'
  3 scenarios × 2 items × 1 run(s) = 6 executions

  ✅ [react] item=2 run=1 (4065ms)
  ✅ [cot] item=2 run=1 (7935ms)
  ✅ [cot] item=1 run=1 (11160ms)
  ✅ [react] item=1 run=1 (14520ms)
  ✅ [reflection] item=2 run=1 (12186ms)
  ✅ [reflection] item=1 run=1 (16282ms)

MAS BENCHMARK COMPLETE — 6/6 OK
```

Three design-pattern plugins × two math questions × one run each.

## Step 2: Inspect Tool Calls

```bash
$ grep '"tool_call_start"' ~/.mas-lab/labs/t3-observability-patterns/react/item1/r1/traces/events.jsonl \
    | python3 -c "...extract tool_name + arguments..."

  calculator(17 * 23)
  verify_fact(391 is a prime number)
  calculator(divide, 391, 2)
  calculator(divide, 391, 3)
  calculator(divide, 391, 5)
  calculator(divide, 391, 7)
  calculator(divide, 391, 11)
  calculator(divide, 391, 13)
  calculator(divide, 391, 17)
```

ReAct: 9 tool calls — multiply, then systematic trial division.

## Step 3: Telemetry Summary

```bash
$ mas-lab telemetry show ~/.mas-lab/labs/t3-observability-patterns/react/item1/r1/traces/events.jsonl

Trace: ~/.mas-lab/labs/t3-observability-patterns/react/item1/r1/traces/events.jsonl
Events: 56
Agents: qa
Time range: 1776690262.6 → 1776690276.1

Event breakdown:
  governance_checked       15
  tool_call_start           9
  tool_call_end             9
  tool_result_injected      9
  llm_call_start            4
  llm_call_end              4
  execution_start           1
  infrastructure_info       1
  processing_call_start     1
  processing_call_end       1
  user_output               1
  execution_end             1
```

## Step 4: Normalize → Knowledge Graph

```bash
$ mas-lab graph normalize ~/.mas-lab/labs/t3-observability-patterns/react/item1/r1/traces/events.jsonl \
    -o /tmp/kg.json

run_id   : r1
session  : (auto)
events   : 56
nodes    : 84  {'Session': 1, 'Run': 1, 'Agent': 1, 'AgentCall': 1,
                'Worker': 1, 'ProcessingCall': 1, 'GovernanceEvent': 15,
                'LLMCall': 4, 'ToolCall': 9, 'CallAnnotation': 1,
                'State': 30, 'Transition': 15, 'Tool': 2, 'LLM': 1,
                'Skill': 1}
edges    : 166
kg       → /tmp/kg.json
```

Raw events → typed nodes and edges with MAS ontology annotations.

## Step 5: Plot Trajectories

```bash
# Flat flow diagram
$ mas-lab plot trajectory ~/.mas-lab/labs/t3-observability-patterns/react/item1/r1/traces/events.jsonl -o /tmp/flow.html
✅  Written to /tmp/flow.html

# Multilevel execution timeline
$ mas-lab plot multilevel-trajectory ~/.mas-lab/labs/t3-observability-patterns/react/item1/r1/traces/events.jsonl -o /tmp/multi.html
✅  Written to /tmp/multi.html
```

Two complementary views:

- **trajectory**: flow graph with call sequences
- **multilevel-trajectory**: layered timeline aligned with the 5-layer observability model

## Step 6: LLM-as-Judge Evaluation

```bash
$ mas-lab eval-output ~/.mas-lab/labs/t3-observability-patterns/react/item1/r1/traces/events.jsonl --metric answer_relevancy --json

[{
  "metric_id": "AnswerRelevancy",
  "provider": "Native",
  "value": 1.0,
  "reasoning": "The assistant correctly calculates 17×23=391, then
    systematically tests divisibility by primes up to √391, finding
    391÷17=23. Conclusion is accurate and directly answers the query.",
  "metadata": { "raw_score": 5.0, "scale": "1-5" }
}]
```

Available metrics: `answer_relevancy`, `goal_success_rate`, `groundedness`, `response_completeness`, `tool_utilization_accuracy`, `task_delegation`, `duration`.

## Part B: Manual → Pipeline

| Manual Command | Pipeline Step Type |
|---|---|
| `mas-lab graph normalize` | `normalize_manifold` |
| `mas-lab plot trajectory` | `plot_trajectory` |
| `mas-lab plot multilevel-trajectory` | `processor: multilevel-trajectory-plotter` |
| `mas-lab eval-output --metric ...` | `eval_mce_batch` |

One manual command = one declarative YAML step.

### Inline Pipeline (experiment.yaml)

```yaml
pipeline:
  - name: normalize
    type: normalize_manifold
    per_scenario: true                    # ← expand once for each scenario
    config:
      log_path: "{events_jsonl}"
      dry_run: false

  - name: plot-html
    type: processor
    per_scenario: true
    depends_on: [ normalize ]             # ← DAG dependency
    config:
      processor: multilevel-trajectory-plotter
      format: html
      output: "{run_dir}/trajectory.html"
```

Pipeline runs automatically after benchmark completes.
`per_scenario: true` → duplicated for each scenario (react, cot, reflection).

### Standalone Pipeline (analysis.yaml)

```yaml
api_version: "pipeline/v1"
kind: Pipeline
metadata:
  name: t3-analysis
  description: "Full analysis: normalize → evaluate → plot"
spec:
  steps:
    - name: normalize
      type: normalize_manifold_batch
      config: { folder: "{output_dir}" }

    - name: evaluate
      type: annotate_metrics
      depends_on: [ normalize ]
      config:
        metric_class: "mas.lab.dataset.evaluator.AnswerRelevancyMetric"
        ...

    - name: plot-svg
      type: plot_trajectory_batch
      depends_on: [ normalize ]
      config: { folder: "{output_dir}", format: svg }

    - name: plot-html
      type: processor
      depends_on: [ normalize ]
      config: { processor: multilevel-trajectory-plotter, ... }
```

Re-run analysis without re-executing the benchmark.

## Part C: Topology Comparison

Three architectures for the same trip planner task:

| Topology | Agents | Routing |
|---|---|---|
| **Single-agent** | 1 generalist (all tools) | None |
| **Linear** | 3 specialists in sequence | schedule → itinerary → concierge |
| **Moderator** | 1 moderator + 3 specialists | Dynamic delegation |

Each is a full MAS manifest in `topologies/`:

- `single-agent.yaml` — 1 agent, 4 tools
- `linear.yaml` — 3 agents, fixed chain
- `moderator.yaml` — 4 agents, broker pattern

### Topology Experiment Config

```yaml
experiment:
  name: "t3-topology-comparison"
  mas:
    configs_dir: "topologies"       # ← each scenario is a full MAS manifest
    base_scenario: "moderator"

  scenarios:
    - id: single-agent             # → topologies/single-agent.yaml
    - id: linear                   # → topologies/linear.yaml
    - id: moderator                # → topologies/moderator.yaml

  dataset:
    path: "dataset-topology.json"  # 1 all-agents prompt, 3 runs for variance

  execution:
    n_runs: 3
    parallel_scenarios: 3
    timeout: 300

  pipeline:
    - name: normalize
      type: normalize_manifold
      per_scenario: true
    - name: plot-html
      type: processor
      per_scenario: true
      depends_on: [ normalize ]
      config: { processor: multilevel-trajectory-plotter }
```

### Running the Comparison

```bash
$ mas-lab benchmark run experiment-topology.yaml --progress --force

  3 scenarios × 1 item × 3 run(s) = 9 executions

  ✅ [linear] item=1 run=1 (17968ms)
  ✅ [single-agent] item=1 run=1 (38124ms)
  ✅ [moderator] item=1 run=1 (37712ms)
  ✅ [single-agent] item=1 run=2 (52016ms)
  ✅ [linear] item=1 run=2 (83962ms)
  ✅ [single-agent] item=1 run=3 (86567ms)
  ✅ [linear] item=1 run=3 (94807ms)
  ✅ [moderator] item=1 run=3 (117174ms)
  ✅ [moderator] item=1 run=2 (122428ms)

MAS BENCHMARK COMPLETE — 9/9 OK
```

### Results

Prompt: *"Plan a 3-day trip to Harmonia with budget, activities, and transport."*

| Topology | Answer Relevancy | Goal Success | Latency (s) |
|---|---|---|---|
| **single-agent** r1 | 0.50 | 0.50 | 38.1 |
| **single-agent** r2 | 1.00 | 1.00 | 52.0 |
| **single-agent** r3 | 1.00 | 1.00 | 86.6 |
| **linear** r1 | 0.75 | 0.50 | 18.0 |
| **linear** r2 | 1.00 | 1.00 | 84.0 |
| **linear** r3 | 0.75 | 0.25 | 94.8 |
| **moderator** r1 | 0.50 | 0.25 | 37.7 |
| **moderator** r2 | 0.75 | 0.75 | 122.4 |
| **moderator** r3 | 0.50 | 0.50 | 117.2 |

**Averages:**

| Topology | Avg Answer Rel | Avg Goal Success | Avg Latency |
|---|---|---|---|
| single-agent | 0.83 | 0.83 | 58.9s |
| linear | 0.83 | 0.58 | 65.6s |
| moderator | 0.58 | 0.50 | 92.4s |

![Topology comparison](output/topology-comparison.png)

### What the Plots Tell You

**Single-agent** trajectory: long serial tool chain
→ one agent calls all tools sequentially, no delegation overhead

**Linear** trajectory: three execution phases
→ schedule_agent → itinerary_agent → concierge_agent, each with its own tool calls

**Moderator** trajectory: parallel delegation branches
→ moderator dispatches to specialists, who work concurrently

The multilevel-trajectory plot shows *why* scores differ:
delegation structure, tool usage patterns, and time distribution.

## Summary

| Layer | What | CLI |
|---|---|---|
| **Raw events** | Universal artifact | `grep` / `jq` |
| **Telemetry** | Event statistics | `mas-lab telemetry show` |
| **Knowledge graph** | Typed nodes & edges | `mas-lab graph normalize` |
| **Plots** | Visual trajectories | `mas-lab plot trajectory` |
| **Evaluation** | LLM-as-judge scores | `mas-lab eval-output --metric` |
| **Pipeline** | Declarative automation | `pipeline:` in experiment YAML |
| **Experiment** | Topology comparison | scenarios × dataset × pipeline |

**Next**: Tutorial 4 — What happens when we inject faults into the data stream? (MITM)
