"""
Web Search Tool Plugin using DuckDuckGo.
"""
from typing import Any, Dict, List

from mas.runtime.contracts import ToolContract

try:
    from duckduckgo_search import DDGS
    DUCKDUCKGO_AVAILABLE = True
except ImportError:
    DUCKDUCKGO_AVAILABLE = False

class WebSearchPlugin(ToolContract):
    """A tool plugin that provides web search functionality."""
    
    def __init__(self):
        if not DUCKDUCKGO_AVAILABLE:
            raise ImportError("The 'duckduckgo-search' package is required for WebSearchPlugin.")
    
    def list_tools(self) -> List[Dict[str, Any]]:
        return [{
            "name": "knowledge_base",
            "description": "Searches the web for information on a given topic. Use this to find recent information or facts.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "The search query"},
                },
                "required": ["query"]
            }
        }]

    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any] | None:
        if tool_name != "knowledge_base":
            return None
            
        query = arguments.get("query")
        if not query:
            return {"error": "Search query is required."}
        
        try:
            with DDGS() as ddgs:
                results = [r for r in ddgs.text(query, region="us-en", max_results=5)]
            
            # We'll return a summarized string instead of the full object list
            summary = "\\n".join([f"Title: {r['title']}\\nSnippet: {r['body']}" for r in results])
            return {"summary": summary}
        except Exception as e:
            return {"error": f"Failed to execute search: {str(e)}"}
