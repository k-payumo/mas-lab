import logging
import re
from typing import Any, Dict, List, Optional
try:
    from llama_index.core.tools import FunctionTool
except ImportError:
    class FunctionTool:
        @classmethod
        def from_defaults(cls, fn, name, description): return (fn, name, description)

logger = logging.getLogger(__name__)

# Subset of the schema for validation purposes
NDM_SCHEMA = {
    "collections": ["device", "acl", "interface", "network-instance", "platform", "performance"],
    "edges": ["ACL_owns", "NI_connect_to", "NI_owns", "COMMAND_OUTPUT_owns", "L3_connect_to", "L3_owns", "PLATFORM_owns", "per_flow_performance"],
    "properties": {
        "device": ["device_id", "device_name"],
        "acl": ["acl-sets", "interfaces"],
        "interface": ["name", "subinterfaces", "admin-status", "oper-status"],
        "network-instance": ["name", "protocols", "tables"]
    }
}

def validate_ndm_query_logic(query: str, schema: Dict[str, Any] = NDM_SCHEMA) -> Dict[str, Any]:
    """
    Validates a query string against the NDM schema.
    Returns a dict with 'valid' (bool) and 'suggestions' (list of strings).
    """
    suggestions = []
    
    # Check for collection names in the query
    found_collections = []
    tokens = re.findall(r'\b\w+\b', query)
    
    for token in tokens:
        # Check if token resembles a collection but is not quite right (simple fuzzy match/plural check)
        check_token = token.lower()
        
        # Exact match
        if check_token in schema["collections"]:
            found_collections.append(check_token)
            continue
            
        # Common mishaps
        for col in schema["collections"]:
            # Check for pluralization error (e.g. "devices" vs "device")
            if check_token == col + "s":
                suggestions.append(f"Found '{token}', did you mean collection '{col}'?")
            # Check for close misspelling (simplified)
            elif len(token) > 3 and col.startswith(token[:3]) and token != col:
                 # Very basic check, mainly to illustrate the point
                 pass

    # Basic structural check (AQL keywords)
    aql_keywords = ["FOR", "RETURN", "FILTER", "SEARCH", "COLLECT", "INSERT", "UPDATE", "REMOVE", "WITH"]
    found_keywords = [kw for kw in aql_keywords if kw in query.upper()]
    
    if len(found_keywords) == 0 and len(tokens) > 5: # Assuming it's AQL if long enough
         suggestions.append("Query seems to lack AQL keywords (FOR, RETURN, FILTER). Ensure it is valid AQL.")

    return {
        "valid": len(suggestions) == 0,
        "suggestions": suggestions
    }

def get_ndm_validation_tools() -> List[Any]:
    
    def validate_query(query: str) -> str:
        """
        Validates an AQL query against the NDM Schema.
        Use this tool when you get an empty result or a syntax error from NDM.
        It will analyze your query and suggest corrections based on the schema.
        
        Args:
            query: The AQL query string to validate.
        """
        result = validate_ndm_query_logic(query)
        if result["valid"]:
            return "Query format looks valid against schema known collections."
        else:
            return f"Query Validation Suggestions:\n" + "\n".join([f"- {s}" for s in result["suggestions"]])

    return [
        FunctionTool.from_defaults(fn=validate_query, name="validate_ndm_query", description="Validate AQL query against NDM schema")
    ]
