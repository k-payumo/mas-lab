"""AgentLoader — AgentManifestLoader for the ``agent/v1`` YAML format.

Reads ``agent.yaml`` files with ``api_version: agent/v1, kind: Agent`` and
produces an AgentManifest.  Also accepts pre-parsed dicts for in-memory use.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Union

import yaml

from mas.runtime.manifest.agent_manifest import AgentManifest
from mas.runtime.manifest.contract import AgentManifestLoader
from mas.runtime.manifest.validator import validate_manifest


class AgentLoader(AgentManifestLoader):
    """Loads AgentManifest from ``agent/v1`` YAML files."""

    def load_agent(
        self,
        source: Union[str, Path, Dict[str, Any]],
        *,
        validate: bool = True,
    ) -> AgentManifest:
        """Load from a YAML file or a pre-parsed dict.

        Args:
            source: Path (str or Path) to a ``*.yaml`` file, or a dict.
            validate: When ``True`` (default), enforce schema and separation
                rules and raise :class:`~mas.runtime.manifest.validator.
                ManifestValidationError` on violation.
        """
        if isinstance(source, dict):
            data = source
            label = "<inline>"
        else:
            path = Path(source)
            with open(path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
            if not isinstance(data, dict):
                raise ValueError(f"AgentLoader: expected YAML dict in {path}, got {type(data)}")
            label = str(path)

        validate_manifest(data, source=label, kind="agent", strict=validate)

        return AgentManifest.from_dict(data)
