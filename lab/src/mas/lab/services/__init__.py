"""mas.lab.services — declarative service catalogue for mas-lab.

Provides a built-in catalogue of Docker Compose-based services (Neo4j,
OTel collector, …) that can be started transparently from any mas-lab command.

Usage::

    from mas.lab.services import CatalogueRegistry

    reg = CatalogueRegistry()
    reg.start("neo4j")          # starts container, injects NEO4J_* env vars
    # ... use the service ...
    reg.stop("neo4j")

CLI (via mas-lab)::

    mas-lab graph push kg.json --service neo4j
    mas-lab services start neo4j
    mas-lab services status neo4j
"""
from mas.lab.services.registry import (
    CatalogueRegistry,
    KubeForwardRegistry,
    load_workspace_service_spec,
    list_workspace_services,
)
from mas.lab.services.auth import resolve_auth, load_dotenv

__all__ = [
    "CatalogueRegistry",
    "KubeForwardRegistry",
    "load_workspace_service_spec",
    "list_workspace_services",
    "resolve_auth",
    "load_dotenv",
]
