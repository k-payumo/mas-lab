# Designing MAS Experiments

This guide covers how to design, structure, and run experiments in the MAS
Framework lab system.  It is the reference for Copilot skill `experiment-design`.

---

## 1. Core concept: what is an experiment?

An **experiment** is a declarative description of how to run a set of MAS
scenarios and collect measurements.  It has three components:

| Component | Description | File |
|-----------|-------------|------|
| **Scenarios** | Named MAS configurations (overlays applied to a base manifest) | `experiment.yaml` |
| **Dataset** | Input prompts / incident fixtures | `datasets/<name>.json` |
| **Execution** | Run count, parallelism, timeout | `experiment.yaml` |

Post-run scoring and pipeline steps are defined separately (or inline in the
experiment) and run via `mas-lab benchmark pipeline run`.

---

## 2. Experiment types

There are three standard experiment patterns in this project:

### 2.1 Exploration / Ablation

**Question**: do individual challenges exist and are they measurable?

- **Starting state**: `baseline` (all capabilities OFF)
- **One scenario per challenge**: each adds one capability or removes one
- **Control**: `baseline` (lower bound) + `full` (upper bound)
- **Attribution**: correlational (challenge co-activation possible)

### 2.2 Fault Injection

**Question**: which metric is causally sensitive to challenge C_k?

- **Starting state**: `full` (all capabilities ON)
- **One scenario per challenge**: each adds one fault plugin
- **Control**: `full` (upper bound) + `inject-all-faults` (lower bound)
- **Attribution**: interventional (single-fault isolation)

Reference example: [`mas-lab/examples/fault-injection.lab/`](../examples/fault-injection.lab/)

### 2.3 Shapley / Capability Decomposition

**Question**: what is the marginal contribution of each capability?

- **Starting state**: all 2^n vertices of the capability grid
- **One scenario per vertex**: capability subsets {}, {M}, {O}, {S}, {M,O}, …
- **Attribution**: Shapley value φ_i computed from all vertices

---

## 3. Experiment file structure

Every experiment lives in its own directory under
`<your-lab>/experiments/<NN>-<name>/`:

```
<NN>-<name>/
  README.md        ← required: describes experiment, manifest, overlays, plugins, expected results
  experiment.yaml  ← required: declarative experiment definition
  Taskfile.yml     ← required: three execution modes (run / smoke / final)
  output/          ← auto-created by mas-lab benchmark run
```

### Numbering convention

- `01-exploration` — static ablation (correlational)
- `02-injection`   — fault injection (interventional / causal)
- `03-shapley`     — capability Shapley decomposition
- `NN+1-<name>`    — next experiment, numbered sequentially

## 4. experiment.yaml format

Minimal structure:

```yaml
experiment:
  name: "<lab-name>-<NN>-<name>"
  version: "v1"
  description: "One-paragraph summary of what the experiment measures."

  mas:
    manifest: "<relative-path>/mas.yaml"
    configs_dir: "<relative-path>/overlays"    # optional: auto-discovered from manifest location
    base_scenario: "baseline"                  # default overlay if scenario lists only an id

  dataset:
    path: "../../datasets/scenario-a.json"

  scenarios:
    - id: "baseline"
      description: "Lower bound reference."
      tags: ["reference", "lower-bound"]

    - id: "full"
      description: "Upper bound reference."
      tags: ["reference", "upper-bound"]

    - id: "my-scenario"
      description: "What this specific overlay tests."
      tags: ["experiment-type", "challenge-id"]

  evaluation:
    method: "trace_only"   # or "ioc_score" if inline scoring is configured

  execution:
    n_runs: 1              # smoke: 1; final: 5 (set via Taskfile)
    parallel_scenarios: 1  # bump to 2-4 for final runs
    timeout: 300
    pause_between_runs: 2.0
```

**Naming rule for experiment**: `<lab-name>-<NN>-<name>` where NN is the
two-digit experiment number.  Names must be unique across the lab.

---

## 5. Overlay design

Overlays live in the directory referenced by `configs_dir` in `experiment.yaml`.

### Overlay types

| Type | Starting state | Purpose |
|------|---------------|---------|
| `reference` | N/A | `baseline` (all caps OFF) and `full` (all caps ON) |
| `mitigate` | `baseline` + one fix | Measure marginal contribution of one mitigation |
| `challenge` | `full` + one removal | Amplify one challenge by removing its mitigation |
| `fault_injection` | `full` + one fault plugin | Causal attribution via plugin injection |
| `shapley-<vertex>` | Specific 2^n vertex | Shapley capability decomposition |

### Capability flags

```yaml
spec:
  capabilities:
    memory: true              # C1: EpisodicMemoryPlugin
    ontology_alignment: true  # C2: OntologyInjectorPlugin
    skills: true              # C3-C6: LlamaIndexSkillPlugin (all skills)
    mcp_tools: false          # MCP tool server (off by default)
```

### Fault injection flags

```yaml
spec:
  capabilities:
    fault_common_ground: true     # C1
    fault_ontology: true          # C2
    fault_knowledge_gap: true     # C3
    fault_orchestration: true     # C4
    fault_communication: true     # C5
    fault_verification: true      # C6
    fault_blind_confidence: true  # C7
    fault_all: true               # shorthand: all 7
```

---

## 6. Taskfile modes (required)

Every experiment directory must have a `Taskfile.yml` with exactly three modes:

| Task | Purpose | n_runs | Duration |
|------|---------|--------|---------|
| `task run` | Single scenario sanity check via `mas-ctl` | 1 | ~30–60 s |
| `task smoke` | All scenarios, 1 run each | 1 | ~5–20 min |
| `task final` | All scenarios, N_RUNS each (default 5) | 5 | ~1–2 h |

**Why three distinct modes?**

- `run` — validates LLM connectivity, plugin loading, and overlay parsing
  *before* committing to a full experiment run.  Use after any code or overlay
  change.  No experiment runner overhead.
- `smoke` — validates the complete scenario matrix and checks that all traces
  land.  Use in CI or before a paper submission run.  Uses the experiment runner
  (dependency tracking, resume-on-failure).
- `final` — produces research-grade results with enough repetitions for
  statistical significance (Spearman correlations, 95% CIs).  Parameterisable
  via `N_RUNS=<n>`.

### Template Taskfile

```yaml
version: "3"

vars:
  EXPERIMENT: "<path/to/experiment.yaml>"
  MAS_MANIFEST: "<path/to/mas.yaml>"
  DEFAULT_PROMPT: "Your default input prompt here."

tasks:
  run:
    desc: "Single scenario sanity check (fastest, no experiment runner)"
    dir: "../../../.."
    vars:
      SCENARIO: '{{.SCENARIO | default "full"}}'
    cmds:
      - >
        mas-ctl -v run-mas {{.MAS_MANIFEST}}
        --scenario {{.SCENARIO}}
        --prompt "{{.PROMPT | default .DEFAULT_PROMPT}}"

  smoke:
    desc: "All scenarios, n_runs=1 (validates matrix + traces)"
    dir: "../../../.."
    cmds:
      - mas-lab benchmark run {{.EXPERIMENT}}

  final:
    desc: "All scenarios, N_RUNS=5 (research grade, 95% CIs)"
    dir: "../../../.."
    vars:
      N_RUNS: '{{.N_RUNS | default "5"}}'
    cmds:
      - >
        python3 -c "
        import yaml, subprocess, sys, os
        from pathlib import Path
        p = Path('{{.EXPERIMENT}}')
        cfg = yaml.safe_load(p.read_text())
        cfg['experiment']['execution']['n_runs'] = int('{{.N_RUNS}}')
        cfg['experiment']['execution']['parallel_scenarios'] = 2
        tmp = p.parent / f'_final_{os.getpid()}.yaml'
        tmp.write_text(yaml.dump(cfg, default_flow_style=False))
        try:
            sys.exit(subprocess.run(['mas-lab', 'benchmark', 'run', str(tmp)]).returncode)
        finally:
            tmp.unlink(missing_ok=True)
        "

  default:
    cmds:
      - task --list
```

---

## 7. README.md requirements

Every experiment README must contain:

1. **Objective** — one paragraph, the research question being answered
2. **Why this experiment exists** — how it differs from / complements others
3. **Structure** — directory tree with file descriptions
4. **MAS manifest** — path to `mas.yaml` + capability flag table
5. **Overlays** — table of all scenario overlays with flag and description
6. **Plugins** — table of plugins used or introduced, with link to plugin README
7. **Dataset** — path and brief description
8. **Pipelines** — how to score after running (even if just `mas-lab eval-ioc`)
9. **Expected results** — table of primary metric per scenario + cascade expectations
10. **Running** — the three task commands
11. **Related experiments** — cross-reference table

---

## 8. Execution workflow

```
1. Design: write README.md (research question → what do I need to vary?)
2. Overlays: create overlay files in <your-lab>/overlays/
3. experiment.yaml: declare scenarios
4. Taskfile.yml: run / smoke / final
5. task run         → sanity check (1 scenario, ~30s)
6. task smoke       → validate full matrix (all scenarios × 1 run)
7. task final       → research runs (all scenarios × 5 runs)
8. task score       → metric battery on all traces
9. Analysis: per-challenge delta table, statistical summaries
```

---

## 9. Statistical considerations

**Minimum runs for meaningful CIs**: n_runs=5 gives 95% CIs assuming ~20%
coefficient of variation in IoC metrics (typical in LLM experiments with fixed
seeds).  If variance is high (CV > 30%), use n_runs=10.

**Granger causality**: to make a formal causal claim from injection results,
run n_runs=10 and build an $(C_k, \mu_j)$ effect matrix.  Test off-diagonal
entries are near zero (single-fault isolation hypothesis).  Publish the diagonal
as the causal attribution vector.

**Single-fault principle**: one `fault_*: true` per injection overlay.  Multiple
simultaneous faults violate the single-fault principle and prevent causal
attribution.  The `inject-all-faults` overlay is for lower-bound estimation only.

---

## 10. Running the tutorial example

```bash
# From workspace root

# Fault injection tutorial (fault-injection.lab) — all 11 scenarios × 1 run
mas-lab benchmark run mas-lab/examples/fault-injection.lab/experiment.yaml --progress

# Dry-run first (validates config, no LLM calls)
mas-lab benchmark run mas-lab/examples/fault-injection.lab/experiment.yaml --dry-run
```

See [`mas-lab/examples/fault-injection.lab/README.md`](../examples/fault-injection.lab/README.md)
for the full walkthrough.

---

## See also

- [fault-injection.lab](../examples/fault-injection.lab/README.md)
- [mas-lab benchmark reference](benchmark.md)
- [multi-scenario format](multi-scenario-format.md)
