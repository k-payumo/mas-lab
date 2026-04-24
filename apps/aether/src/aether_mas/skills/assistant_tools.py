import logging
from typing import Any, List, Optional
try:
    from llama_index.core.tools import FunctionTool
except ImportError:
    # FunctionTool fallback if not available in dev environment
    class FunctionTool:
        @classmethod
        def from_defaults(cls, fn, name, description):
            return (fn, name, description)

logger = logging.getLogger(__name__)

def get_assistant_tools(a2a_plugin: Any, tenant_id: str) -> List[Any]:
    """
    Creates and returns a list of tools for the Assistant agent.
    These tools allow interaction with the network via A2A messaging.
    """

    async def ask_network_query_agent(query: str) -> str:
        """
        Useful for running queries against the production network data.
        Only use this tool if the user's question is about network data.
        They know nothing about the task so share everthing you know, don't reference things but instead explain them.
        The query input should a sentence or question about the network.
        """
        if hasattr(a2a_plugin, "broadcast"):
            # Use broadcast for query
            await a2a_plugin.broadcast(
                content={"query": query, "tenant_id": tenant_id, "type": "network_query"},
            )
            return f"Query broadcasted to network: {query}. Please wait for results."
        return "Network Query Unavailable (A2A Plugin missing)"

    async def ask_impact_assessment_agent(
        network_change_description: str, change_id: str
    ) -> str:
        """
        An expert network engineer who specialises in assessing the impact of a network change.
        The network_change_description should be a full explanation of the change being proposed.
        """
        if hasattr(a2a_plugin, "broadcast"):
             await a2a_plugin.broadcast(
                content={
                    "tenant_id": tenant_id,
                    "network_change_description": network_change_description,
                    "change_id": change_id,
                    "type": "impact_assessment"
                }
            )
             return f"Impact Assessment requested for change {change_id}."
        return "Impact Assessment Unavailable"

    async def ask_test_planner_agent(test_planner_input: str) -> str:
        """
        An expert network engineer who specialises in creating test plans.
        """
        if hasattr(a2a_plugin, "broadcast"):
            await a2a_plugin.broadcast(
                content={
                    "tenant_id": tenant_id,
                    "description": test_planner_input,
                    "type": "test_planner"
                }
            )
            return "Test Plan generation requested."
        return "Test Planner Unavailable"

    return [
        FunctionTool.from_defaults(
            fn=ask_network_query_agent,
            name="ask_network_query_agent",
            description="Query production network data."
        ),
        FunctionTool.from_defaults(
            fn=ask_impact_assessment_agent,
            name="ask_impact_assessment_agent",
            description="Assess impact of network changes."
        ),
        FunctionTool.from_defaults(
            fn=ask_test_planner_agent,
            name="ask_test_planner_agent",
            description="Create or update test plans."
        ),
    ]
