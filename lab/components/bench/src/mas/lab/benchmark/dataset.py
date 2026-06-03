"""
Dataset management for benchmarks.

Provides simple, declarative dataset loading from YAML.

Unified dataset manifest — all input types in one place:

    items:
      - id: "001"
        prompt: "Single-turn question"
        category: arithmetic
        expected_answer: "42"
        memory_seeds:                   # inline list  OR  path string
          - source: "user_history"
            content: "User prefers window seats."
            target_agent: "concierge"   # optional; absent = all agents
        metadata: {group: baseline}

      - id: "002"
        prompt: "Start of a multi-turn conversation"
        turns:
          - role: user
            content: "Follow-up question"
          - role: hitl
            content: "Operator correction"
        memory_seeds: "./seeds/user_bob.yaml"   # path reference

      - id: "003"
        prompt: "Conversation with fixed session"
        session_id: "abc-123"
        turns:
          - role: user
            content: "Continue here"
"""

from pathlib import Path
from typing import List, Dict, Any, Optional, Iterator
from dataclasses import dataclass, field


def _resolve_seeds(
    seeds_val: "Optional[str | list]",
    base_path: Optional[Path] = None,
) -> Optional[List[Dict[str, Any]]]:
    """Resolve ``memory_seeds`` from either an inline list or a file-path reference.

    - ``None``  → ``None``
    - ``list``  → returned as-is (already inline)
    - ``str``   → loaded from *seeds_val* relative to *base_path* (or cwd).
                  The seed file may be a bare list, or a dict with a
                  ``seeds`` / ``items`` / ``memory_seeds`` key.
    """
    if seeds_val is None:
        return None
    if isinstance(seeds_val, list):
        return seeds_val or None
    if isinstance(seeds_val, str):
        import yaml as _yaml
        seed_path = Path(seeds_val)
        if base_path and not seed_path.is_absolute():
            seed_path = base_path / seed_path
        with open(seed_path) as _f:
            data = _yaml.safe_load(_f)
        if isinstance(data, list):
            return data or None
        for key in ("seeds", "items", "memory_seeds"):
            if key in data:
                return data[key] or None
        return None
    return None


@dataclass
class DatasetItem:
    """Single evaluation item — unified input tuple ``(prompt, turns, memory_state)``.

    Fields
    ------
    ``prompt``
        Initial (or only) user message.
    ``turns``
        Optional additional turns for multi-turn / HITL scenarios.
        Each turn: ``{role: user|hitl, content: str}``.
        ``role: hitl`` simulates human-operator input.
    ``session_id``
        Optional fixed conversation-id (useful for session-aware memory replay).
    ``memory_seeds``
        Second element of the ``(prompt, memory_state)`` input tuple.
        Either an inline list of seed dicts or a path string pointing to a
        seed file.  Each seed: ``{source, content, target_agent?, metadata?}``.
        - ``target_agent`` set   → seed that specific agent's memory backend.
        - ``target_agent`` absent → seed ALL agents (global / shared-memory).
    """
    id: str
    prompt: str
    category: Optional[str] = None
    expected_answer: Optional[str] = None
    turns: Optional[List[Dict[str, Any]]] = None
    session_id: Optional[str] = None
    memory_seeds: Optional[List[Dict[str, Any]]] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(
        cls,
        data: Dict[str, Any],
        base_path: Optional[Path] = None,
    ) -> "DatasetItem":
        """Create from dictionary.

        *base_path* is the directory of the dataset file, used to resolve
        ``memory_seeds`` path references.
        """
        _reserved = {
            "id", "prompt", "category", "expected_answer",
            "turns", "session_id", "memory_seeds",
        }
        return cls(
            id=str(data["id"]),
            prompt=data["prompt"],
            category=data.get("category"),
            expected_answer=data.get("expected_answer"),
            turns=data.get("turns"),
            session_id=data.get("session_id"),
            memory_seeds=_resolve_seeds(data.get("memory_seeds"), base_path),
            metadata={k: v for k, v in data.items() if k not in _reserved},
        )

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary (seeds always serialised as inline list)."""
        result: Dict[str, Any] = {
            "id": self.id,
            "prompt": self.prompt,
        }
        if self.category:
            result["category"] = self.category
        if self.expected_answer:
            result["expected_answer"] = self.expected_answer
        if self.turns:
            result["turns"] = self.turns
        if self.session_id:
            result["session_id"] = self.session_id
        if self.memory_seeds:
            result["memory_seeds"] = self.memory_seeds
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
        base_path = Path(path).parent
        items = [DatasetItem.from_dict(item, base_path=base_path) for item in raw_items]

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
