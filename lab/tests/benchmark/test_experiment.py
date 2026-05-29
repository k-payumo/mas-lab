"""Tests for ExperimentConfig — specifically name-based dataset resolution."""
import tempfile
import textwrap
import yaml
from pathlib import Path

from mas.lab.benchmark.experiment import _resolve_dataset_by_name


def _make_dataset_manifest(tmpdir: Path, filename: str, name: str, items: list) -> Path:
    """Write a minimal Dataset manifest to *tmpdir/datasets/<filename>*."""
    datasets_dir = tmpdir / "datasets"
    datasets_dir.mkdir(parents=True, exist_ok=True)
    path = datasets_dir / filename
    manifest = {
        "apiVersion": "lab/v1",
        "kind": "Dataset",
        "metadata": {"name": name, "version": "1.0"},
        "spec": {"items": items},
    }
    path.write_text(yaml.dump(manifest, allow_unicode=True, sort_keys=False))
    return path


def test_resolve_dataset_by_name_in_datasets_folder():
    """A manifest in datasets/ is resolved by metadata.name."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        _make_dataset_manifest(
            base, "trip-queries.yaml", "trip-planner-queries",
            [{"id": "q1", "prompt": "Plan a trip"}],
        )
        resolved = _resolve_dataset_by_name(base, "trip-planner-queries")
        assert resolved == base / "datasets" / "trip-queries.yaml"


def test_resolve_dataset_by_name_root_fallback():
    """A manifest at base_dir root (no datasets/ subfolder) is found as fallback."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        path = base / "dataset.yaml"
        manifest = {
            "apiVersion": "lab/v1", "kind": "Dataset",
            "metadata": {"name": "my-eval"},
            "spec": {"items": [{"id": "1", "prompt": "Q"}]},
        }
        path.write_text(yaml.dump(manifest))
        resolved = _resolve_dataset_by_name(base, "my-eval")
        assert resolved == path


def test_resolve_dataset_by_name_stem_fallback():
    """An unlabelled file (no metadata.name) is matched by stem == name."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        datasets_dir = base / "datasets"
        datasets_dir.mkdir()
        path = datasets_dir / "my-eval.yaml"
        path.write_text(yaml.dump({"items": [{"id": "1", "prompt": "Q"}]}))
        resolved = _resolve_dataset_by_name(base, "my-eval")
        assert resolved == path


def test_resolve_dataset_not_found_raises():
    """FileNotFoundError is raised when no match is found."""
    import pytest
    with tempfile.TemporaryDirectory() as tmp:
        with pytest.raises(FileNotFoundError, match="no-such-dataset"):
            _resolve_dataset_by_name(Path(tmp), "no-such-dataset")


def test_resolve_dataset_multiple_manifests_correct_one():
    """The correct manifest is found when multiple manifests exist in datasets/."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        _make_dataset_manifest(base, "a.yaml", "dataset-alpha", [{"id": "a1", "prompt": "PA"}])
        _make_dataset_manifest(base, "b.yaml", "dataset-beta", [{"id": "b1", "prompt": "PB"}])
        _make_dataset_manifest(base, "c.yaml", "dataset-gamma", [{"id": "c1", "prompt": "PC"}])

        assert _resolve_dataset_by_name(base, "dataset-alpha") == base / "datasets" / "a.yaml"
        assert _resolve_dataset_by_name(base, "dataset-beta") == base / "datasets" / "b.yaml"
        assert _resolve_dataset_by_name(base, "dataset-gamma") == base / "datasets" / "c.yaml"
