"""Middleware chain for request/response interception.

Supports:
- Auditing
- Request modification
- Mock injection
- Policy enforcement
"""

from typing import Any, Callable, Dict, List


class MiddlewareChain:
    """Apply optional interceptors for auditing, injection, or mocking.
    
    Middleware handlers are executed in sequence, each receiving
    and potentially modifying the payload before passing to the next.
    """
    
    def __init__(self, handlers: List[Callable[[Dict[str, Any]], Dict[str, Any]]]) -> None:
        """Initialize middleware chain.
        
        Args:
            handlers: List of middleware functions to apply in order
        """
        self.handlers = handlers
    
    def apply(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Apply all middleware handlers to payload.
        
        Args:
            payload: Request/response payload to process
            
        Returns:
            Modified payload after all middleware
        """
        for handler in self.handlers:
            payload = handler(payload)
        return payload
