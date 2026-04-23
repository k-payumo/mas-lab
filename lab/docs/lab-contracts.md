# Lab Contracts Reference

Developer documentation for building lab plugins and custom artifacts.

## Overview

Lab contracts define interfaces for extending the experimentation framework:

- **BlockerContract** — Define test/scenario blockers and dependencies
- **ExperimentContract** — Custom experiment types and metadata
- **ArtifactContract** — Custom result storage formats
- **ProcessorContract** — Post-processing pipeline steps
- **ComparatorContract** — Custom metrics and comparison logic

## BlockerContract

Define blockers that prevent runs based on conditions.

### Interface

```python
from mas.lab.contracts import BlockerContract

class MyBlocker(BlockerContract):
    name = "my_blocker"
    
    def check(self, scenario: dict, run_config: dict) -> bool:
        """Return False to block run, True to allow."""
        # Example: block if scenario requires unimplemented feature
        if scenario.get("requires_feature") == "streaming":
            return False
        return True
```

### Usage in Experiment

```yaml
blockers:
  - name: "my_blocker"
    module_path: "my_company.blockers.MyBlocker"
    config:
      feature_flags: ["streaming", "rag"]
```

Blocker runs before each test; if `check()` returns False, the run is skipped.

---

## ArtifactContract

Custom artifact types beyond DataFrameArtifact.

### Interface

```python
from mas.lab.contracts import ArtifactContract
from pathlib import Path

class CustomArtifact(ArtifactContract):
    name = "custom"
    
    def __init__(self, path: Path, config: dict):
        self.path = path
        self.config = config
    
    def load(self):
        """Load artifact data."""
        # Read from self.path
        return load_custom_format(self.path)
    
    def save(self, data):
        """Persist artifact data."""
        save_custom_format(data, self.path)
```

### Built-in Artifacts

| Artifact | Purpose | Interface |
| --- | --- | --- |
| `DataFrameArtifact` | Parquet-backed tabular results | `load()` → DataFrame |
| `KnowledgeGraph` | Execution trace as graph | `.data` dict |
| `PlotFile` | Visualization (PNG/SVG/HTML) | `display()` |

### Custom Artifact Example

```python
# my_company/artifacts/video_artifact.py
from mas.lab.contracts import ArtifactContract
import json

class VideoArtifact(ArtifactContract):
    name = "video"
    
    def __init__(self, path, config=None):
        self.path = path
        self.metadata = config or {}
    
    def load(self):
        """Load video metadata."""
        meta_path = self.path.with_suffix(".json")
        with open(meta_path) as f:
            return json.load(f)
    
    def save(self, metadata):
        """Save video metadata."""
        meta_path = self.path.with_suffix(".json")
        with open(meta_path, "w") as f:
            json.dump(metadata, f)
```

---

## ExperimentContract

Define custom experiment types with specialized logic.

### Interface

```python
from mas.lab.contracts import ExperimentContract

class CustomExperiment(ExperimentContract):
    type_name = "custom"
    
    def validate(self, spec: dict) -> bool:
        """Validate experiment configuration."""
        return all(k in spec for k in ["scenarios", "metrics"])
    
    def prepare(self, spec: dict) -> dict:
        """Prepare experiment before running."""
        # Modify spec if needed
        spec["prepared"] = True
        return spec
```

### Usage

```yaml
apiVersion: "mas.framework/v1"
kind: "Experiment"
metadata:
  name: "my-custom-exp"
spec:
  type: "custom"  # Uses CustomExperiment
  # ... experiment config ...
```

---

## ProcessorContract

Pipeline steps for post-processing.

### Interface

```python
from mas.lab.pipeline import PipelineStep
import pandas as pd

class MyProcessor(PipelineStep):
    name = "my_processor"
    
    def __init__(self, config: dict):
        self.config = config
    
    def process(self, runs_df: pd.DataFrame) -> pd.DataFrame:
        """Transform runs dataframe."""
        df = runs_df.copy()
        
        # Processing logic
        df["new_col"] = df["metric"].apply(self.config.get("transform"))
        
        return df
```

### Processing Patterns

#### Per-Run Transformation

```python
class NormalizeScores(PipelineStep):
    name = "normalize_scores"
    
    def process(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        
        # Min-max normalize
        for col in self.config.get("score_cols", []):
            min_val = df[col].min()
            max_val = df[col].max()
            df[col] = (df[col] - min_val) / (max_val - min_val)
        
        return df
```

#### Grouped Aggregation

```python
class GroupedAggregate(PipelineStep):
    name = "grouped_agg"
    
    def process(self, df: pd.DataFrame) -> pd.DataFrame:
        group_by = self.config.get("group_by", ["scenario"])
        agg_funcs = self.config.get("agg_funcs", ["mean", "std"])
        
        return df.groupby(group_by).agg(agg_funcs)
```

#### Cross-Run Comparison

```python
class CompareToBaseline(PipelineStep):
    name = "compare_baseline"
    
    def process(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        baseline = self.config.get("baseline", "baseline_scenario")
        
        baseline_df = df[df["scenario"] == baseline]
        for metric in self.config.get("metrics", []):
            baseline_val = baseline_df[metric].mean()
            df[f"{metric}_delta"] = (
                (df[metric] - baseline_val) / baseline_val * 100
            )
        
        return df
```

---

## ComparatorContract

Custom metrics and comparison logic.

### Interface

```python
from mas.lab.contracts import ComparatorContract

class CustomComparator(ComparatorContract):
    name = "my_comparator"
    
    def compare(
        self,
        output: str,
        expected: str,
        config: dict
    ) -> float:
        """Compare output vs expected, return 0.0-1.0 score."""
        # Custom comparison logic
        if output == expected:
            return 1.0
        if similar(output, expected):
            return 0.8
        return 0.0
```

### Built-in Comparators

| Comparator | Logic | Output |
| --- | --- | --- |
| `exact_match` | `output == expected` | 1.0 or 0.0 |
| `similarity` | Embedding-based semantic similarity | 0.0–1.0 |
| `levenshtein` | Edit distance | 0.0–1.0 |
| `rouge` | ROUGE score (NLG evaluation) | 0.0–1.0 |

### Custom Comparator Example

```python
# my_company/comparators/domain_comparator.py
from mas.lab.contracts import ComparatorContract

class DomainComparator(ComparatorContract):
    name = "domain"
    
    def compare(self, output: str, expected: str, config: dict) -> float:
        """Domain-specific comparison."""
        extractors = config.get("extractors", {})
        
        # Extract domain-specific fields
        output_fields = self._extract_fields(output, extractors)
        expected_fields = self._extract_fields(expected, extractors)
        
        # Compare field-by-field
        matches = sum(
            1 for k in output_fields
            if output_fields[k] == expected_fields[k]
        )
        
        return matches / len(output_fields) if output_fields else 0.0
    
    def _extract_fields(self, text: str, extractors: dict) -> dict:
        """Extract domain fields using regex or models."""
        fields = {}
        for field_name, pattern in extractors.items():
            import re
            match = re.search(pattern, text)
            fields[field_name] = match.group(1) if match else None
        return fields
```

---

## Registering Custom Contracts

### Via Module Path (in YAML)

```yaml
# experiment.yaml
spec:
  pipeline:
    - step: "my_company.processors.CustomProcessor"
      config: { ... }
  
  blockers:
    - name: "my_blocker"
      module_path: "my_company.blockers.MyBlocker"
```

### Via Python

```python
from mas.lab.labs import Lab
from my_company.artifacts import CustomArtifact

lab = Lab()
lab.register_artifact(CustomArtifact)

# Now available in experiments
art = exp.artifacts(kind="custom")
```

---

## Complete Example: Custom Metric Pipeline

```python
# my_company/pipeline/semantic_score.py
from mas.lab.pipeline import PipelineStep
from sentence_transformers import SentenceTransformer
import pandas as pd

class SemanticScoringStep(PipelineStep):
    name = "semantic_scoring"
    
    def __init__(self, config: dict):
        self.config = config
        self.model = SentenceTransformer(
            config.get("model", "all-MiniLM-L6-v2")
        )
    
    def process(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        
        # Compute semantic similarity for each run
        def compute_score(row):
            if pd.isna(row.get("expected")):
                return None  # Skip if no expected output
            
            output_emb = self.model.encode(row["output"])
            expected_emb = self.model.encode(row["expected"])
            
            # Cosine similarity
            return float(
                (output_emb @ expected_emb) /
                (len(output_emb) * len(expected_emb))
            )
        
        df["semantic_score"] = df.apply(compute_score, axis=1)
        return df
```

Use in experiment:

```yaml
pipeline:
  - step: "my_company.pipeline.semantic_score.SemanticScoringStep"
    config:
      model: "all-mpnet-base-v2"
```

---

## Testing Custom Contracts

```python
import pytest
from my_company.pipeline import MyProcessor
import pandas as pd

def test_my_processor():
    processor = MyProcessor({"param": "value"})
    
    # Create test dataframe
    df = pd.DataFrame({
        "run_id": [1, 2, 3],
        "metric": [10, 20, 30],
    })
    
    result = processor.process(df)
    
    assert "processed_metric" in result.columns
    assert len(result) == 3
```

---

For complete API details, see:

- [API Reference](../api-reference/mas-lab-api.md)
- [Pipeline Design](developer-guide.md#pipeline-design)
