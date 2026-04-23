"""
AgentSpec Converter — export a ``kind: Workflow`` manifest as Oracle AgentSpec.

AgentSpec is a portable JSON/YAML component language: ONNX for agents.
It describes individual agents and flows independently of any runtime.
(https://oracle.github.io/agent-spec/)

This converter produces one AgentSpec component per agent in the workflow.
Multi-agent topologies are mapped to AgentSpec multi-agent primitives:

- ``type: solo``            → single ``Agent`` component
- ``type: hierarchical``    → ``ManagerWorkers`` (manager + workers list)
- ``type: swarm`` (future)  → ``Swarm``

The resulting dict has a top-level ``components`` key containing the list,
plus an ``agentspec_version`` field.

Note: ``system_prompt`` and ``llm_config`` are left as placeholder stubs
because they require loading ``role_ref`` YAML files and a flavour file.
Pass ``roles`` dict (role_id → parsed role YAML) and ``llm_config`` dict
as kwargs to fill them.

Structure produced
------------------
{
    "agentspec_version": "26.2.0",
    "components": [
        {
            "component_type": "Agent" | "ManagerWorkers",
            "id": str,
            "name": str,
            "description": str,
            "system_prompt": str,    # from role_ref, or ""
            "tools": [...],
            "inputs": [],
            "outputs": [],
            "llm_config": {...}      # stub or from flavour
        }
    ]
}

Keyword arguments
-----------------
roles : dict[str, dict], optional
    Map of role_ref path → parsed role YAML (for system_prompt resolution).
llm_config : dict, optional
    LLM config dict in AgentSpec format (from flavour).
agentspec_version : str, optional
    AgentSpec version to embed (default: ``"26.2.0"``).
"""

from __future__ import annotations

from typing import Any

from mas.runtime.converters import SpecConverter


def _tool_component(tool_id: str) -> dict:
    return {
        "component_type": "ClientTool",
        "id": tool_id,
        "name": tool_id,
        "description": f"Tool: {tool_id}",
        "inputs": [],
        "outputs": [],
    }


def _agent_component(
    agent: dict,
    roles: dict[str, dict],
    llm_config: dict,
) -> dict:
    role_ref: str = agent.get("role_ref", "")
    role_data: dict = roles.get(role_ref, {})
    system_prompt: str = role_data.get("spec", {}).get("system_prompt", "")

    tools = [_tool_component(t) for t in agent.get("tools", [])]

    return {
        "component_type": "Agent",
        "id": agent["id"],
        "name": role_data.get("metadata", {}).get("name", agent["id"]),
        "description": role_data.get("metadata", {}).get("description", ""),
        "human_in_the_loop": False,
        "system_prompt": system_prompt,
        "llm_config": llm_config,
        "tools": tools,
        "inputs": [],
        "outputs": [],
    }


class AgentSpecConverter(SpecConverter):
    """Export ``kind: Workflow`` manifest → Oracle AgentSpec components."""

    schema_id = "agentspec"
    schema_version = "26.2.0"
    description = "Oracle AgentSpec — portable agent component format (ONNX for agents)"

    def export(self, manifest: dict, **kwargs: Any) -> dict:
        """
        Parameters
        ----------
        manifest:
            Parsed ``kind: Workflow`` manifest dict.
        roles:
            Dict mapping ``role_ref`` path strings to their parsed YAML dicts.
            Used to resolve ``system_prompt``.
        llm_config:
            AgentSpec-format LLM config dict.  If not provided, a stub is used.
        agentspec_version:
            AgentSpec spec version to embed (default ``"26.2.0"``).
        """
        spec = manifest.get("spec", {})
        agency = spec.get("agency", {})
        agents_raw: list[dict] = spec.get("agents", [])
        orch = spec.get("orchestration", {})

        roles: dict[str, dict] = kwargs.get("roles", {})
        agentspec_version: str = kwargs.get("agentspec_version", self.schema_version)
        llm_config: dict = kwargs.get("llm_config", {
            "component_type": "OpenAiCompatibleConfig",
            "id": "llm_config",
            "name": "LLM",
            "model_id": "",
            "url": "",
        })

        agency_type: str = agency.get("type", "solo")
        components: list[dict] = []

        if agency_type == "solo":
            # Single agent — emit one Agent component.
            for agent in agents_raw:
                components.append(_agent_component(agent, roles, llm_config))

        elif agency_type == "hierarchical":
            # Entry agent becomes manager; others become workers.
            entry_id: str = orch.get("entry", agents_raw[0]["id"] if agents_raw else "")
            manager_raw = next((a for a in agents_raw if a["id"] == entry_id), agents_raw[0])
            workers_raw = [a for a in agents_raw if a["id"] != entry_id]

            manager_comp = _agent_component(manager_raw, roles, llm_config)
            worker_comps = [_agent_component(a, roles, llm_config) for a in workers_raw]

            components.append({
                "component_type": "ManagerWorkers",
                "id": f"{entry_id}_mas",
                "name": manifest.get("metadata", {}).get("display_name", entry_id),
                "description": manifest.get("metadata", {}).get("description", ""),
                "group_manager": {"$component_ref": manager_comp["id"]},
                "workers": [{"$component_ref": w["id"]} for w in worker_comps],
                "inputs": [],
                "outputs": [],
            })
            components.append(manager_comp)
            components.extend(worker_comps)

        else:
            # Fallback: emit flat Agent components.
            for agent in agents_raw:
                components.append(_agent_component(agent, roles, llm_config))

        return {
            "agentspec_version": agentspec_version,
            "components": components,
        }
