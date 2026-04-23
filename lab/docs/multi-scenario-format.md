# Multi-Scenario Experiment Format

## Overview

Extension du format YAML permettant de définir plusieurs scenarios dans un seul fichier avec déduplication automatique des tests.

## Format

### Structure hiérarchique

```
Experiment
  └─ Scenarios (named groups)
      └─ Configurations (scenario × flavour)
          └─ Tests (configuration + dataset_item)
              └─ Runs (repetitions)
```

### Déduplication automatique

**Test unique = hash(base_manifest + overlay_manifest + prompt)**

Si deux scenarios partagent le même test :
- ✅ Le test s'exécute une seule fois
- ✅ Les résultats sont réutilisés pour tous les scenarios concernés
- ✅ Économie de tokens/temps/coût

## Exemples

### Format single-scenario (backward compatible)

```yaml
experiment:
  name: "Design Patterns Evaluation"
  description: "Compare CoT vs ReAct"
  
  dataset:
    path: "../dataset.json"
  
  agent:
    base_manifest: "agent_base.yaml"
    scenarios:
      cot_basic:
        manifest_path: "patterns/cot_basic.yaml"
      react_baseline:
        manifest_path: "patterns/react_baseline.yaml"
  
  flavours:
    - name: standard
      config: {}
  
  execution:
    n_runs: 3
    parallel_scenarios: 25
```

### Format multi-scenarios (nouveau)

```yaml
experiment:
  name: "Design Patterns Deep Analysis"
  description: "Multi-dimensional comparison"
  
  dataset:
    path: "../dataset.json"
  
  scenarios:
    # Scenario 1: Baseline comparison
    baseline:
      agent:
        base_manifest: "agent_base.yaml"
        scenarios:
          react:
            manifest_path: "patterns/react_baseline.yaml"
          cot:
            manifest_path: "patterns/cot_basic.yaml"
    
    # Scenario 2: Vary CoT steps
    cot_scaling:
      agent:
        base_manifest: "agent_base.yaml"
        scenarios:
          cot_3steps:
            manifest_path: "patterns/cot_3steps.yaml"
          cot_5steps:
            manifest_path: "patterns/cot_5steps.yaml"
          cot_10steps:
            manifest_path: "patterns/cot_10steps.yaml"
    
    # Scenario 3: Vary models
    model_comparison:
      agent:
        base_manifest: "agent_base.yaml"
        scenarios:
          react_gpt4:
            manifest_path: "patterns/react_gpt4.yaml"
          react_claude:
            manifest_path: "patterns/react_claude.yaml"
          react_gemini:
            manifest_path: "patterns/react_gemini.yaml"
  
  flavours:
    - name: standard
      config: {}
  
  execution:
    n_runs: 3
    parallel_scenarios: 25
```

### Déduplication en action

Exemple : baseline ReAct vs cot_scaling vs model_comparison

**Scenario "baseline"** : 2 scenarios (react, cot) × 5 items × 3 runs = 30 slots  
**Scenario "cot_scaling"** : 3 scenarios × 5 items × 3 runs = 45 slots  
**Scenario "model_comparison"** : 3 scenarios × 5 items × 3 runs = 45 slots

**Total slots** : 120  
**Tests uniques** (après dédup) : Dépend des overlaps

Si "baseline.react" == "model_comparison.react_gemini" (même manifest):
- Test exécuté 1 fois
- Résultat réutilisé pour 2 scenarios × 5 items × 3 runs = 30 slots  
- **Économie: 29 runs évités**

## CLI Usage

### Exécuter tous les scenarios

```bash
mas-lab benchmark experiments/design-patterns/experiment.yaml
```

### Exécuter scenarios spécifiques

```bash
# Un seul scenario
mas-lab benchmark experiment.yaml --scenarios baseline

# Plusieurs scenarios
mas-lab benchmark experiment.yaml --scenarios baseline,cot_scaling
```

### Options de progression

```bash
# Avec barre de progression (défaut)
mas-lab benchmark experiment.yaml --progress

# Sans barre de progression
mas-lab benchmark experiment.yaml --no-progress
```

## Sortie

### Fichier results.csv

Colonnes étendues avec `scenario_name` :

```csv
scenario_name,scenario,flavour,dataset_id,run_id,success,score,tokens,duration
baseline,react,standard,item1,1,true,0.85,1234,2.3
baseline,cot,standard,item1,1,true,0.92,2345,3.1
cot_scaling,cot_3steps,standard,item1,1,true,0.88,1890,2.7
cot_scaling,cot_5steps,standard,item1,1,true,0.93,2567,3.4
...
```

### Plots

Chaque plot peut grouper par scenario :

```yaml
plots:
  - name: accuracy_by_scenario
    type: bar
    x: scenario_name
    y: score
    aggregate: mean
    error_bars: confidence_interval_95
    
  - name: tokens_vs_accuracy
    type: scatter
    x: tokens
    y: score
    color: scenario_name
    
  - name: scaling_analysis
    type: line
    x: scenario  # cot_3steps, cot_5steps, cot_10steps
    y: score
    filter:
      scenario_name: cot_scaling
```

## Statistiques de déduplication

En fin d'exécution, résumé :

```
Deduplication Statistics:
  Total scenario slots: 120
  Unique tests executed: 87
  Tests reused: 33
  Deduplication ratio: 27.5%
  Token savings: ~45,000 tokens ($0.13)
  Time saved: ~8.3 minutes
```

## Contraintes et validations

### Validations automatiques

- ✅ Au moins un scenario défini (soit `agent`, soit `scenarios`)
- ✅ Chemins de manifests résolus en absolu
- ✅ Dataset accessible
- ✅ Noms de scenarios uniques
- ✅ Hash collisions détectées et rapportées

### Contraintes

- ❌ Impossible de mélanger `agent` et `scenarios` (choisir un format)
- ❌ Noms de scenarios ne peuvent pas contenir `/` ou `\` (utilisés dans paths)

## Migration depuis single-scenario

**Pas de changement nécessaire** : ancien format reste valide.

Pour migrer vers multi-scenarios :

```diff
  experiment:
    name: "..."
    
-   agent:
-     base_manifest: "..."
-     scenarios:
-       v1: ...
-       v2: ...
+   scenarios:
+     default:
+       agent:
+         base_manifest: "..."
+         scenarios:
+           v1: ...
+           v2: ...
```

Ou regroupe logiquement :

```yaml
scenarios:
  baseline:
    agent:
      scenarios:
        react: ...
        cot: ...
  
  advanced:
    agent:
      scenarios:
        reflexion: ...
        self_refine: ...
```

## Implémentation

### Composants

1. **ExperimentConfig** : Extension avec champ `scenarios: Dict[str, AgentSpec]`
2. **TestDeduplicator** : Calcul des tests uniques et mapping slots→tests
3. **BenchmarkScheduler** : Exécution des tests uniques uniquement
4. **ResultsReplicator** : Réplication des résultats vers tous les slots

### État d'implémentation

- ✅ ExperimentConfig étendu
- ✅ TestDeduplicator implémenté
- 🔄 Intégration dans scheduler (en cours)
- ✅ CLI --scenarios flag
- ⏳ ResultsReplicator (à faire)

## Notes

- **Performance** : Déduplication = gain linéaire (plus d'overlaps = plus de gains)
- **Cache** : Système orthogonal (cache sur disque, dedup en mémoire)
- **Lineage** : Système orthogonal (ciblage de plots, dedup sur exécution complète)
