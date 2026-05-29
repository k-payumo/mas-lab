"""Tests for benchmark dataset module."""

import tempfile
import yaml
from pathlib import Path

from mas.lab.benchmark import Dataset, DatasetItem


def test_dataset_item_from_dict():
    """Test DatasetItem creation from dictionary."""
    data = {
        "id": "001",
        "prompt": "What is 2+2?",
        "category": "math",
        "expected_answer": "4",
        "difficulty": "easy"
    }
    
    item = DatasetItem.from_dict(data)
    
    assert item.id == "001"
    assert item.prompt == "What is 2+2?"
    assert item.category == "math"
    assert item.expected_answer == "4"
    assert item.metadata["difficulty"] == "easy"


def test_dataset_from_yaml():
    """Test Dataset loading from flat YAML (legacy) and manifest format (v2)."""
    # ── Legacy flat format ────────────────────────────────────────────────
    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        data = {
            "name": "test_dataset",
            "version": "v1",
            "description": "Test dataset",
            "items": [
                {"id": "001", "prompt": "Q1", "category": "math"},
                {"id": "002", "prompt": "Q2", "category": "logic"}
            ]
        }
        yaml.dump(data, f)
        temp_path = Path(f.name)

    try:
        dataset = Dataset.from_yaml(temp_path)
        assert dataset.name == "test_dataset"
        assert dataset.version == "v1"
        assert len(dataset) == 2
        assert dataset[0].id == "001"
        assert dataset[1].prompt == "Q2"
    finally:
        temp_path.unlink()

    # ── Manifest format (apiVersion: lab/v1, kind: Dataset) ──────────────
    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        manifest = {
            "apiVersion": "lab/v1",
            "kind": "Dataset",
            "metadata": {
                "name": "manifest-dataset",
                "version": "2.0",
                "description": "Manifest-wrapped dataset",
                "tags": ["test"],
            },
            "spec": {
                "items": [
                    {"id": "m1", "prompt": "MQ1", "category": "travel"},
                    {"id": "m2", "prompt": "MQ2", "category": "travel"},
                    {"id": "m3", "prompt": "MQ3", "category": "tech"},
                ]
            },
        }
        yaml.dump(manifest, f)
        temp_path = Path(f.name)

    try:
        dataset = Dataset.from_yaml(temp_path)
        assert dataset.name == "manifest-dataset"
        assert dataset.version == "2.0"
        assert len(dataset) == 3
        assert dataset[0].id == "m1"
        assert dataset[2].category == "tech"
    finally:
        temp_path.unlink()


def test_dataset_filter():
    """Test dataset filtering."""
    items = [
        DatasetItem(id="001", prompt="Q1", category="math"),
        DatasetItem(id="002", prompt="Q2", category="logic"),
        DatasetItem(id="003", prompt="Q3", category="math"),
    ]
    
    dataset = Dataset(name="test", items=items)
    filtered = dataset.filter(category="math")
    
    assert len(filtered) == 2
    assert filtered[0].id == "001"
    assert filtered[1].id == "003"


def test_dataset_iteration():
    """Test dataset iteration."""
    items = [
        DatasetItem(id="001", prompt="Q1"),
        DatasetItem(id="002", prompt="Q2"),
    ]
    
    dataset = Dataset(name="test", items=items)
    
    item_ids = [item.id for item in dataset]
    assert item_ids == ["001", "002"]
