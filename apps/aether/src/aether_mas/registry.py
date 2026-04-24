from typing import Dict, Type
from aether_mas.manifest import AgentManifest
from aether_mas.agents.assistant import AssistantManifest
# from aether_mas.agents.impact_assessment import ImpactAssessmentManifest
# from aether_mas.agents.test_planner import TestPlannerManifest

REGISTRY: Dict[str, Type[AgentManifest]] = {
    "assistant": AssistantManifest,
    # "impact_assessment": ImpactAssessmentManifest,
    # "test_planner": TestPlannerManifest
}

def get_manifest(agent_id: str) -> AgentManifest:
    if agent_id not in REGISTRY:
        raise ValueError(f"Agent {agent_id} not found in registry. Available: {list(REGISTRY.keys())}")
    return REGISTRY[agent_id]()

def list_agents():
    return list(REGISTRY.keys())
