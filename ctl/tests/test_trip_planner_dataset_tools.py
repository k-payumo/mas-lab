"""Trip planner tool tests for explicit dataset configuration."""

from pathlib import Path
import sys


REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_TOOLS = REPO_ROOT / "mas-ctl" / "examples" / "trip-planner" / "tools"
if str(EXAMPLE_TOOLS.parent) not in sys.path:
    sys.path.insert(0, str(EXAMPLE_TOOLS.parent))

from tools._scene import load_network, resolve_dataset_path  # type: ignore[import-not-found]
from tools.get_fares import GetFaresTool  # type: ignore[import-not-found]
from tools.lookup_schedule import LookupScheduleTool  # type: ignore[import-not-found]
from tools.query_graph_database import QueryGraphDatabaseTool  # type: ignore[import-not-found]


def test_resolve_dataset_path_is_relative_to_example_root() -> None:
    resolved = resolve_dataset_path("datasets/arborian-network.yaml")
    assert resolved.name == "arborian-network.yaml"
    assert resolved.exists()


def test_load_network_uses_explicit_dataset_path() -> None:
    network = load_network("datasets/arborian-network.yaml")
    assert "routes" in network
    assert network["routes"]


def test_query_graph_database_tool_uses_dataset_param() -> None:
    tool = QueryGraphDatabaseTool(dataset_path="datasets/arborian-network.yaml")
    result = tool.on_execute_tool(
        "query_graph_database",
        {"origin": "Celestia", "destination": "Aurelia"},
    )
    assert result["found"] is True


def test_lookup_schedule_tool_uses_dataset_param() -> None:
    tool = LookupScheduleTool(dataset_path="datasets/arborian-network.yaml")
    result = tool.on_execute_tool(
        "lookup_schedule",
        {"origin": "Celestia", "destination": "Aurelia", "travel_mode": "any"},
    )
    assert result["found"] is True


def test_get_fares_tool_uses_dataset_param() -> None:
    tool = GetFaresTool(dataset_path="datasets/arborian-network.yaml")
    result = tool.on_execute_tool(
        "get_fares",
        {"route_id": "CV", "travel_class": "Standard"},
    )
    assert result["fare_usd"] > 0