"""JSONMASLoader — MASManifestLoader for the current cognitive-mas JSON format.

Reads ``configs/*.json`` files (used throughout cognitive-mas/examples/) and
produces a MASManifest with:
- One AgentManifest per entry in ``agents[]``
- A WorkflowSpec from the optional ``workflow`` key, OR auto-derived
  from ``mas.entry_agent`` for backward compatibility with existing configs.

The loader is intentionally permissive — unknown keys in the source JSON are
silently stored in ``_raw`` so nothing breaks when the format evolves.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Union

from mas.runtime.manifest.agent_manifest import AgentManifest
from mas.runtime.manifest.contract import MASManifestLoader
from mas.runtime.manifest.mas_manifest import MASManifest
from mas.runtime.manifest.workflow import WorkflowSpec


class JSONMASLoader(MASManifestLoader):
    """Loads MASManifest from the current cognitive-mas JSON config format."""

    def load_mas(self, source: Union[str, Path, Dict[str, Any]]) -> MASManifest:
        """Load from a JSON file or a pre-parsed dict.

        Args:
            source: Path (str or Path) to a ``*.json`` file, or a plain dict.
        """
        if isinstance(source, dict):
            data = source
            source_path: Path | None = None
        else:
            source_path = Path(source)
            with open(source_path, "r", encoding="utf-8") as f:
                data = json.load(f)

        mas_block = data.get("mas", {})

        # --- agents ---
        agents: list[AgentManifest] = []
        for agent_data in data.get("agents", []):
            agents.append(AgentManifest.from_inline_dict(agent_data))

        # --- workflow (optional) ---
        workflow: WorkflowSpec | None = None
        if "workflow" in data:
            workflow = WorkflowSpec.from_dict(data["workflow"])

        manifest = MASManifest(
            mas_id=mas_block.get("id", ""),
            version=mas_block.get("version", "0.1.0"),
            description=mas_block.get("description", ""),
            entry_agent=mas_block.get("entry_agent", ""),
            agents=agents,
            workflow=workflow,
            capabilities=data.get("capabilities", {}),
            transport=mas_block.get("transport", {}),
            telemetry=mas_block.get("telemetry", {}),
            source_path=source_path,
            _raw=data,
        )

        # Fallback: derive description from entry-agent name/description when absent.
        # This ensures the MAS always has a human-readable description for UI and
        # tool-spec surfaces even when the config does not declare one explicitly.
        if not manifest.description:
            entry = manifest.entry_agent_manifest()
            if entry:
                agent_desc = entry.description or entry.name or entry.agent_id
                manifest.description = (
                    f"Multi-agent system orchestrated by {agent_desc}."
                )
            else:
                manifest.description = f"Multi-agent system: {manifest.mas_id}"

        # Ensure workflow is always populated (auto-derive if missing)
        manifest.ensure_workflow()

        return manifest
