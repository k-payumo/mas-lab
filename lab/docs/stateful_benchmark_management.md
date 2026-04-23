# Stateful Benchmark Management

MAS-Lab benchmarks sont maintenant stateful avec support de resume pour les exécutions interrompues.

## Fonctionnalités

### 🆔 Identification Unique
- Chaque run a un UUID unique + timestamp
- Short ID (8 caractères) pour référence rapide
- Stockage organisé dans `~/.mas-lab/benchmarks/`

### 📊 Tracking État Complet
- Metadata YAML : nom, description, status, progress, ressources
- State JSON : scénarios pending/completed avec résultats
- Sauvegardes périodiques (toutes les 10 scénarios)

### ⏸️ Resume Capability
- Reprendre un run interrompu (Ctrl+C, crash, timeout)
- Seulement les scénarios pending sont réexécutés
- Support resume du dernier run ou d'un run spécifique

### 📁 Organisation Propre
```
~/.mas-lab/benchmarks/
  └─ 2026-02-18_14-30-15_a1b2c3d4/
      ├─ metadata.yaml       # Métadonnées du run
      ├─ state.json          # État des scénarios
      ├─ results.csv         # Résultats bruts
      └─ plots/              # Visualisations
          ├─ accuracy_by_variant.png
          ├─ latency_distribution.png
          └─ pareto_frontier.png
```

## Commandes

### `mas-lab benchmark run <experiment.yaml>`

Lance un nouveau benchmark run.

```bash
# Run nouveau benchmark
mas-lab benchmark run experiments/design-patterns/experiment.yaml

# Avec progress bar (défaut)
mas-lab benchmark run experiments/design-patterns/experiment.yaml --progress

# Sans progress bar
mas-lab benchmark run experiments/design-patterns/experiment.yaml --no-progress
```

**Comportement** :
- Crée un UUID + timestamp unique
- Crée le dossier de run dans `~/.mas-lab/benchmarks/`
- Écrit `metadata.yaml` initial (status=running)
- Lance l'exécution avec scheduler
- Met à jour state.json et metadata.yaml périodiquement
- Marque comme completed/failed/interrupted à la fin

**Output** :
```
Benchmark ID: a1b2c3d4
Run directory: ~/.mas-lab/benchmarks/2026-02-18_14-30-15_a1b2c3d4
[████████████░░░░] 45.2% │ 81/180 scenarios │ ...
```

### `mas-lab benchmark run <experiment.yaml> --resume`

Reprend le dernier run interrompu.

```bash
# Resume dernier run interrompu
mas-lab benchmark run experiments/design-patterns/experiment.yaml --resume

# Resume run spécifique par ID
mas-lab benchmark run experiments/design-patterns/experiment.yaml --benchmark-id a1b2c3d4 --resume

# Resume avec ID court (8 chars)
mas-lab benchmark run experiments/design-patterns/experiment.yaml --benchmark-id a1b2c3d4 --resume
```

**Comportement** :
- Trouve le run à reprendre (dernier interrompu ou ID spécifique)
- Charge state.json pour identifier scénarios pending
- Exécute seulement les scénarios qui n'ont pas été complétés
- Met à jour les compteurs et metadata
- Préserve les résultats déjà obtenus

**Use Cases** :
- Benchmark interrompu par Ctrl+C
- Process killé (crash système, out of memory)
- Timeout atteint avant fin
- Changement de paramètres execution (max_parallel) sans rerun complet

### `mas-lab benchmark list`

Liste tous les benchmark runs.

```bash
# Liste tous les runs
mas-lab benchmark list

# Limite à 10 runs
mas-lab benchmark list --limit 10

# Filtre par status
mas-lab benchmark list --status interrupted
mas-lab benchmark list --status completed
mas-lab benchmark list --status running
mas-lab benchmark list --status failed
```

**Output** :
```
========================================================================================================================
Status ID       │ Timestamp           │ Experiment                      │ Status      │ Progress
========================================================================================================================
⏸️  a1b2c3d4 │ 2026-02-18 14:30:15 │ Design Patterns Evaluation      │ interrupted │  45.0% (81/180)
✅ b2c3d4e5 │ 2026-02-18 12:15:30 │ Model Comparison                │ completed   │ 100.0% (120/120)
🔄 c3d4e5f6 │ 2026-02-18 10:00:00 │ Scaling Analysis                │ running     │  67.5% (54/80)
❌ d4e5f6g7 │ 2026-02-17 16:45:00 │ Tool Integration Test           │ failed      │  12.5% (5/40)
========================================================================================================================
Total: 4 runs
```

### `mas-lab benchmark show <id>`

Affiche détails complets d'un run.

```bash
# Affiche par ID complet ou short (8 chars)
mas-lab benchmark show a1b2c3d4
```

**Output** :
```
================================================================================
Benchmark Run: a1b2c3d4-5678-90ab-cdef-1234567890ab
================================================================================
Short ID:     a1b2c3d4
Timestamp:    2026-02-18T14:30:15.123456
Status:       interrupted

Experiment:
  Name:        Design Patterns Evaluation
  Description: Compare CoT vs ReAct with tools
  YAML:        /path/to/experiment.yaml

Progress:
  Total:       180 scenarios
  Completed:   81 (45.0%)
  Failed:      3
  Success:     96.3%

Resources:
  Tokens:      142,350 (85,410 in, 56,940 out)
  Cost:        $0.0256
  Duration:    7m23s

Paths:
  Run dir:     ~/.mas-lab/benchmarks/2026-02-18_14-30-15_a1b2c3d4
  Results:     ~/.mas-lab/benchmarks/2026-02-18_14-30-15_a1b2c3d4/results.csv
  Plots:       ~/.mas-lab/benchmarks/2026-02-18_14-30-15_a1b2c3d4/plots
================================================================================

State:
  Pending:    99 scenarios
  Completed:  81 scenarios
  Successful: 78 scenarios
  Failed:     3 scenarios

⏸️  This run can be resumed with:
   mas-lab benchmark run <yaml> --benchmark-id a1b2c3d4 --resume
```

## Fichiers de Métadonnées

### `metadata.yaml`

Métadonnées complètes du run.

```yaml
benchmark_id: a1b2c3d4-5678-90ab-cdef-1234567890ab
timestamp: '2026-02-18T14:30:15.123456'
experiment_name: Design Patterns Evaluation
experiment_description: Compare CoT vs ReAct with tools
experiment_yaml_path: /path/to/experiment.yaml
status: interrupted
total_scenarios: 180
completed_scenarios: 81
failed_scenarios: 3
started_at: '2026-02-18T14:30:15.123456'
completed_at: '2026-02-18T14:37:38.654321'
duration_seconds: 443.5
total_tokens_input: 85410
total_tokens_output: 56940
total_tokens: 142350
estimated_cost_usd: 0.0256
run_dir: ~/.mas-lab/benchmarks/2026-02-18_14-30-15_a1b2c3d4
results_file: ~/.mas-lab/benchmarks/2026-02-18_14-30-15_a1b2c3d4/results.csv
plots_dir: ~/.mas-lab/benchmarks/2026-02-18_14-30-15_a1b2c3d4/plots
metadata: {}
```

### `state.json`

État d'exécution des scénarios.

```json
{
  "benchmark_id": "a1b2c3d4-5678-90ab-cdef-1234567890ab",
  "total_scenarios": 180,
  "pending": [
    "cot_balanced_standard_item3_run1",
    "cot_balanced_standard_item3_run2",
    ...
  ],
  "completed": {
    "cot_balanced_standard_item1_run1": {
      "scenario_id": "cot_balanced_standard_item1_run1",
      "success": true,
      "score": 0.92,
      "tokens_input": 1234,
      "tokens_output": 567,
      "tokens_total": 1801,
      "duration_seconds": 2.3,
      "error": null,
      "result": {...}
    },
    ...
  }
}
```

## Status Lifecycle

```
┌─────────┐
│ running │ ──┬──► Ctrl+C ──────────► ┌──────────────┐
└─────────┘   │                        │ interrupted  │
              │                        └──────────────┘
              │                               │
              ├──► Success ─────────► ┌───────────┐   │
              │                        │ completed │   │
              │                        └───────────┘   │
              │                                        │
              └──► Exception ───────► ┌────────┐      │
                                       │ failed │      │
                                       └────────┘      │
                                                       │
                                        ◄──────────────┘
                                        resume --benchmark-id
```

## Cas d'Usage

### 1. Exécution complète sans interruption

```bash
# Lance un nouveau run
mas-lab benchmark run experiment.yaml

# [████████████████] 100% │ 180/180 scenarios │ ...
# Benchmark completed: a1b2c3d4
#   Results: ~/.mas-lab/benchmarks/2026-02-18_14-30-15_a1b2c3d4/results.csv
```

### 2. Interruption volontaire (Ctrl+C)

```bash
# Lance run
mas-lab benchmark run experiment.yaml

# [████████░░░░░░░░] 45% │ 81/180 scenarios │ ...
# ^C (Ctrl+C)
# Benchmark interrupted: a1b2c3d4

# Reprend plus tard
mas-lab benchmark list --status interrupted
# ⏸️  a1b2c3d4 │ ... │ interrupted │ 45.0% (81/180)

mas-lab benchmark run experiment.yaml --resume
# Resuming benchmark: a1b2c3d4
#   Progress: 81/180 scenarios
# Resuming 99 pending scenarios
# [████████████████] 100% │ 180/180 scenarios │ ...
```

### 3. Crash système

```bash
# Lance run
mas-lab benchmark run experiment.yaml

# [███████░░░░░░░░░] 35% │ 63/180 scenarios │ ...
# <système crash>

# Après redémarrage
mas-lab benchmark list
# 🔄 a1b2c3d4 │ ... │ running │ 35.0% (63/180)

mas-lab benchmark run experiment.yaml --resume
# Found resumable run: a1b2c3d4
# Resuming 117 pending scenarios
```

### 4. Comparaison de runs

```bash
# Liste tous les runs
mas-lab benchmark list

# Compare deux runs
mas-lab benchmark show a1b2c3d4
mas-lab benchmark show b2c3d4e5

# Accès direct aux résultats
cat ~/.mas-lab/benchmarks/2026-02-18_14-30-15_a1b2c3d4/results.csv
open ~/.mas-lab/benchmarks/2026-02-18_14-30-15_a1b2c3d4/plots/pareto_frontier.png
```

### 5. Cleanup old runs

```bash
# Liste les runs (par défaut 20 derniers)
mas-lab benchmark list

# Suppression manuelle
rm -rf ~/.mas-lab/benchmarks/2026-02-17_*

# Ou garde seulement completed
mas-lab benchmark list --status failed
mas-lab benchmark list --status interrupted
# Delete manually les runs non-completed
```

## Configuration

### Emplacement par défaut

```python
# ~/.mas-lab/benchmarks/
benchmarks_root = Path.home() / ".mas-lab" / "benchmarks"
```

### Personnalisation (API Python)

```python
from mas.lab.benchmark.run_manager import BenchmarkRunManager

# Custom root
manager = BenchmarkRunManager(benchmarks_root=Path("/custom/path"))

# Créer run
metadata, state, run_dir = manager.create_run(
    experiment_name="My Experiment",
    experiment_description="Description",
    experiment_yaml_path=Path("experiment.yaml"),
    total_scenarios=100,
)
```

## Compatibilité

### Backward Compatibility

Le système est entièrement backward compatible :
- Anciens scripts fonctionnent toujours (ils créent des runs avec UUID)
- Pas besoin de --resume si vous ne voulez pas utiliser cette fonctionnalité
- Les outputs sont dans `~/.mas-lab/benchmarks/` au lieu de `./output/`

### Migration depuis ancien système

Pas de migration nécessaire - les anciens outputs dans `./output/` restent intacts.

Nouveaux runs utilisent `~/.mas-lab/benchmarks/`.

### Taskfile compatibilité

```yaml
# Ancien format (toujours valide avec folder)
benchmark:
  cmds:
    - mas-lab benchmark paper-agent-runtime-cais26/code/exp-design-patterns/

# Nouveau format recommandé (avec YAML)
benchmark:
  cmds:
    - mas-lab benchmark run paper-agent-runtime-cais26/code/exp-design-patterns/experiment.yaml
```

## Troubleshooting

### Run non trouvé

```bash
$ mas-lab benchmark show xyz123
ERROR: Benchmark run not found: xyz123

# Liste tous les runs pour trouver le bon ID
$ mas-lab benchmark list
```

### Pas de run resumable

```bash
$ mas-lab benchmark run experiment.yaml --resume
ERROR: No resumable benchmark runs found
Tip: Use 'mas-lab benchmark list' to see all runs

# Vérifier le status
$ mas-lab benchmark list
# Tous les runs sont en status "completed" - rien à reprendre
```

### State file corrompu

```bash
$ mas-lab benchmark run experiment.yaml --benchmark-id a1b2c3d4 --resume
WARNING: Failed to load state from state.json
ERROR: Failed to load benchmark state

# Solution : relancer sans --resume (nouveau run)
$ mas-lab benchmark run experiment.yaml
```

### Espace disque

Les runs occupent ~1-10 MB chacun (résultats + plots).

Pour cleanup :
```bash
# Voir taille totale
du -sh ~/.mas-lab/benchmarks/

# Supprimer runs spécifiques
rm -rf ~/.mas-lab/benchmarks/2026-02-17_*

# Ou garder seulement N derniers
ls -t ~/.mas-lab/benchmarks/ | tail -n +21 | xargs rm -rf
```

## Future Work

### Cache system (non implémenté)

Le système de resume et le cache sont orthogonaux :
- **Resume** : reprendre un run interrompu (même expérience, même UUID)
- **Cache** : éviter de réexécuter un test identique (entre différents runs)

Cache futur :
- Hash (manifest + prompt) → result cached
- Détection automatique lors de l'exécution
- Invalidation sur changement de manifest
- `--no-cache` flag pour forcer réexécution

### Auto-cleanup policy

Configuration future :
```yaml
benchmarks:
  retention_policy:
    max_runs: 100
    max_age_days: 30
    auto_cleanup: true
    keep_completed: true
    delete_failed: false
```

### Run comparison tool

```bash
# Future command
mas-lab benchmark compare a1b2c3d4 b2c3d4e5

# Side-by-side comparison
# Diff metrics, plots overlay, statistical tests
```

## Voir Aussi

- [Multi-Scenario Format](multi-scenario-format.md) - Format YAML pour plusieurs scenarios
- [Deduplication System](../src/mas/lab/benchmark/deduplication.py) - Tests partagés entre scenarios
- [Progress Tracking](../src/mas/lab/benchmark/progress.py) - Barres de progression

