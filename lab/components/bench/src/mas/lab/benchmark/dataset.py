"""
Dataset management for benchmarks.

Provides simple, declarative dataset loading from YAML.
"""

from pathlib import Path
from typing import List, Dict, Any, Optional, Iterator
from dataclasses import dataclass, field


@dataclass
class DatasetItem:
    """Single evaluation item."""
    id: str
    prompt: str
    category: Optional[str] = None
    expected_answer: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DatasetItem":
        """Create from dictionary."""
        return cls(
            id=str(data["id"]),
            prompt=data["prompt"],
            category=data.get("category"),
            expected_answer=data.get("expected_answer"),
            metadata={k: v for k, v in data.items() 
                     if k not in ["id", "prompt", "category", "expected_answer"]}
        )
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        result = {
            "id": self.id,
            "prompt": self.prompt,
        }
        if self.category:
            result["category"] = self.category
        if self.expected_answer:
            result["expected_answer"] = self.expected_answer
        result.update(self.metadata)
        return result


class Dataset:
    """
    Evaluation dataset.

    Example YAML format:

    name: math_reasoning
    version: v1
    description: Multi-step math problems
    items:
      - id: '001'
        prompt: Calculate 2 + 2
        category: arithmetic
        expected_answer: '4'
    """
    
    def __init__(
        self,
        name: str,
        items: List[DatasetItem],
        version: str = "v1",
        description: str = "",
        metadata: Optional[Dict[str, Any]] = None
    ):
        self.name = name
        self.version = version
        self.description = description
        self.items = items
        self.metadata = metadata or {}
    
    @classmethod
    def from_yaml(cls, path: Path) -> "Dataset":
        """Load dataset from YAML file."""
        import yaml
        with open(path) as f:
            data = yaml.safe_load(f)

        # Support both flat {items: [...]} and kind:Dataset manifest {spec: {items: [...]}}
        raw_items = (
            data.get("spec", {}).get("items")
            or data.get("items")
            or []
        )
        items = [DatasetItem.from_dict(item) for item in raw_items]

        meta = data.get("metadata") or {}
        spec = data.get("spec") or {}
        return cls(
            name=meta.get("name") or data.get("name") or data.get("dataset") or path.stem,
            version=meta.get("version") or data.get("version", "v1"),
            description=meta.get("description") or data.get("description", ""),
            items=items,
            metadata={k: v for k, v in data.items()
                     if k not in ["apiVersion", "kind", "metadata", "spec",
                                  "name", "dataset", "version", "description", "items"]}
        )

    def to_yaml(self, path: Path) -> None:
        """Save dataset to YAML file."""
        import yaml
        data = {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "items": [item.to_dict() for item in self.items],
            **self.metadata
        }
        with open(path, "w") as f:
            yaml.dump(data, f, allow_unicode=True, default_flow_style=False, sort_keys=False, width=120)
    
    def filter(self, **kwargs) -> "Dataset":
        """Filter items by metadata fields."""
        filtered_items = []
        for item in self.items:
            match = True
            for key, value in kwargs.items():
                if key == "category":
                    if item.category != value:
                        match = False
                        break
                elif item.metadata.get(key) != value:
                    match = False
                    break
            if match:
                filtered_items.append(item)
        
        return Dataset(
            name=f"{self.name}_filtered",
            items=filtered_items,
            version=self.version,
            description=f"Filtered: {self.description}",
            metadata=self.metadata
        )
    
    def __len__(self) -> int:
        return len(self.items)
    
    def __iter__(self) -> Iterator[DatasetItem]:
        return iter(self.items)
    
    def __getitem__(self, idx: int) -> DatasetItem:
        return self.items[idx]
