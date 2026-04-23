"""
AgentCard Converter — generate an A2A AgentCard from a manifest.

An AgentCard is published at ``/.well-known/agent-card.json`` by a running
agent and describes its identity, capabilities, and endpoint to other agents.
It is a *runtime* artefact that can only be fully generated once the agent
has a deployed URL.

This converter produces the static portion from the manifest.  Pass ``url``
as a kwarg to fill the endpoint field.

Structure produced
------------------
{
    "name": str,
    "version": str,
    "url": str,           # deployment endpoint
    "description": str,
    "provider": {"organization": str},
    "capabilities": {"streaming": false, "pushNotifications": false},
    "defaultInputModes": ["text"],
    "defaultOutputModes": ["text"],
    "skills": [
        {
            "id": str,
            "name": str,
            "description": str,
            "tags": [...],
            "examples": []
        }
    ]
}

Keyword arguments
-----------------
url : str, optional
    Agent endpoint URL (default: ``""`` — fill before publishing).
organization : str, optional
    Provider organisation name.
entry_agent : str, optional
    ID of the agent within the workflow to use as the public-facing agent
    (default: first agent in the workflow, or entry from orchestration).
workflows : list[dict], optional
    Parsed ``kind: Workflow`` dicts — used to extract skills.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mas.runtime.converters import SpecConverter


def _skill_entry(ref: str) -> dict:
    stem = Path(ref).stem
    name = stem.replace("-", " ").title()
    return {
        "id": stem,
        "name": name,
        "description": f"Skill: {name}",
        "tags": [],
        "examples": [],
    }


class AgentCardConverter(SpecConverter):
    """Export ``kind: App`` + ``kind: Workflow`` manifests → A2A AgentCard."""

    schema_id = "agentcard"
    schema_version = "1.0"
    description = "A2A AgentCard — runtime identity and capability advertisement (a2a-protocol.org)"

    def export(self, manifest: dict, **kwargs: Any) -> dict:
        """
        Parameters
        ----------
        manifest:
            Parsed ``kind: App`` manifest dict.
        url:
            Deployed agent endpoint (e.g. ``https://sre.example.com``).
            Fill before publishing the card.
        organization:
            Provider organisation name.
        workflows:
            Parsed ``kind: Workflow`` dicts to extract skills from.
        entry_agent:
            Agent ID used as public-facing entry point.
        """
        meta = manifest.get("metadata", {})
        url: str = kwargs.get("url", "")
        organization: str = kwargs.get("organization", "")
        workflows: list[dict] = kwargs.get("workflows", [])
        entry_agent: str | None = kwargs.get("entry_agent")

        # Collect skills from the entry agent of each workflow, or all agents.
        skill_refs_seen: set[str] = set()
        skill_entries: list[dict] = []

        for wf in workflows:
            agents: list[dict] = wf.get("spec", {}).get("agents", [])
            # Resolve entry agent
            orch_entry = wf.get("spec", {}).get("orchestration", {}).get("entry")
            target_id = entry_agent or orch_entry

            candidates = (
                [a for a in agents if a.get("id") == target_id]
                if target_id
                else agents
            )
            for agent in candidates:
                for ref in agent.get("skills_refs", []):
                    if ref not in skill_refs_seen:
                        skill_refs_seen.add(ref)
                        skill_entries.append(_skill_entry(ref))

        provider: dict = {}
        if organization:
            provider["organization"] = organization

        return {
            "name": meta.get("name", ""),
            "version": meta.get("version", "0.0.0"),
            "url": url,
            "description": meta.get("description", "").strip(),
            "provider": provider,
            "capabilities": {
                "streaming": False,
                "pushNotifications": False,
            },
            "defaultInputModes": ["text"],
            "defaultOutputModes": ["text"],
            "skills": skill_entries,
        }
