import logging
from typing import Any, List, Optional
try:
    from llama_index.core.tools import FunctionTool
except ImportError:
    class FunctionTool:
        @classmethod
        def from_defaults(cls, fn, name, description): return (fn, name, description)

logger = logging.getLogger(__name__)

def get_impact_assessment_tools(a2a_plugin: Any, tenant_id: str, ndm_snapshot_id: str) -> List[Any]:
    
    async def ask_network_query_agent(query: str) -> str:
        """
        An expert network engineer who will use the Aether network digital map to answer questions about the production network.
        Keep questions simple and provide any details you already know as context in the question.
        They know nothing about the task so share everything you know, don't reference things, explain them instead.
        The query input should be a sentence or question about the network.
        """
        if hasattr(a2a_plugin, "broadcast"):
             # Assuming broadcast/delegate pattern
             await a2a_plugin.broadcast(
                 content={
                     "type": "network_query",
                     "tenant_id": tenant_id,
                     "input": query,
                     "snapshot_id": ndm_snapshot_id
                 }
             )
             return f"Query sent to NDM: {query}"
        return "NDM Query Unavailable"

    def final_answer(impact_assessment: str) -> str:
        """Provides the final impact assessment report in markdown format.
        Use this tool when you have completed the impact assessment and can provide
        a complete impact assessment report with all required sections.
        Args:
            impact_assessment: The complete impact assessment report in markdown format.
        """
        return impact_assessment

    return [
        FunctionTool.from_defaults(fn=ask_network_query_agent, name="ask_network_query_agent", description="Query network map"),
        FunctionTool.from_defaults(fn=final_answer, name="final_answer", description="Submit final assessment")
    ]
