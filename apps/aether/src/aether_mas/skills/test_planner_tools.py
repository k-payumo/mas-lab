import logging
from typing import Any, List, Optional
try:
    from llama_index.core.tools import FunctionTool
except ImportError:
    class FunctionTool:
        @classmethod
        def from_defaults(cls, fn, name, description): return (fn, name, description)

logger = logging.getLogger(__name__)

def get_test_planner_tools(a2a_plugin: Any, tenant_id: str, snapshot_id: Optional[str] = None) -> List[Any]:
    
    async def ask_network_query_agent(query: str) -> str:
        """
        An expert network engineer who will use the Aether network digital map to answer questions about the production network.
        Keep questions simple and provide any details you already know as context in the question.
        They can only answer questions about the current state of the network, do not ask about how a change might affect things.
        They know nothing about the task so share everything you know, don't reference things but instead explain them.
        The query input should a sentence or question about the network.
        """
        if hasattr(a2a_plugin, "broadcast"):
            data = {
                "type": "network_query",
                "tenant_id": tenant_id,
                "input": query,
            }
            if snapshot_id:
                data["snapshot_id"] = snapshot_id
                
            await a2a_plugin.broadcast(content=data)
            return f"Query broadcasted: {query}"
        return "Network Query Unavailable"

    def final_answer(test_plan: str) -> str:
        """Provides the final test plan in markdown format.

        Use this tool when you have completed the test plan and can provide
        a complete impact assessment report with all required sections.

        Args:
            test_plan: The complete test plan in markdown format.

        Returns:
            The final test plan.
        """
        return test_plan

    return [
        FunctionTool.from_defaults(fn=ask_network_query_agent, name="ask_network_query_agent", description="Query network state"),
        FunctionTool.from_defaults(fn=final_answer, name="final_answer", description="Submit test plan")
    ]
