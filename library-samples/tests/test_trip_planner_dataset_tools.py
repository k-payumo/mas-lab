"""Trip planner fixture resolution tests (no runtime dependency)."""

from pathlib import Path
import sys


REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_ROOT = REPO_ROOT / "library-samples" / "apps" / "trip-planner"
if str(EXAMPLE_ROOT) not in sys.path:
    sys.path.insert(0, str(EXAMPLE_ROOT))

from tools._scene import load_network, resolve_dataset_path  # type: ignore[import-not-found]


def test_resolve_dataset_path_is_relative_to_example_root() -> None:
    resolved = resolve_dataset_path("fixtures/arborian-network.yaml")
    assert resolved.name == "arborian-network.yaml"
    assert resolved.exists()


def test_load_network_uses_explicit_dataset_path() -> None:
    network = load_network("fixtures/arborian-network.yaml")
    assert "routes" in network
    assert network["routes"]
