# Lab manifests (`mas-lab-bench`)

Benchmark and analysis manifests. Authoritative schemas:
`lab/components/bench/src/mas/lab/manifests/schema/`.

Validated by `mas.lab.manifests.validator` and `mas-lab benchmark run --dry-run`.

---

## Manifest index

| Manifest | Schema file | Reference |
|----------|-------------|-----------|
| Experiment | `experiment.schema.yaml` | [experiment.md](experiment.md) |
| Dataset | `dataset.schema.yaml` | [dataset.md](dataset.md) → [../dataset.md](../dataset.md) |
| Post-processing pipeline | `pipeline.schema.yaml` | [pipeline.md](pipeline.md#post-processing-pipeline) |
| Pipeline library file | `pipeline-manifest.schema.json` | [pipeline.md](pipeline.md#pipeline-library-kind-pipeline) |
| Lab config | `lab-config.schema.yaml` | [user-config.md](../user-config.md) |

API ids (controller): `experiment`, `dataset`, `pipeline-post`, `pipeline`.

---

## Experiment lifecycle model

```text
experiment
├── application   pre/post  (once per experiment)
├── scenario      pre/post  (per scenario column)
├── test          pre/post  (per scenario × dataset item)
└── run           pre/post  (per run index; declares n_runs)
```

Each `pre:` / `post:` entry is a **list of pipelines** (inline steps, file `ref`, or library `{id:}`).

---

## Relationship to runtime manifests

| Lab concept | Runtime manifest |
|-------------|------------------|
| `applications[].manifest` | `kind: MAS` path |
| `scenarios[].overlays` | `kind: Overlay` stack |
| `dataset` | `kind: Dataset` |
| Benchmark flavour / infra | CLI flags + experiment YAML → resolve to Flavour / infra_refs |

---

## Further reading

- [Benchmark guide](../../lab/components/bench/README.md)
- [PIPELINE_DESIGN.md](../../lab/components/bench/src/mas/lab/benchmark/PIPELINE_DESIGN.md)
- [Tutorial 03](../tutorials/03-experiments-and-analysis/README.md)
