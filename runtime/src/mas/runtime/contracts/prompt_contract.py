"""Prompt Contract - Prompt template fetching interface.

Paper Reference: Section 4 (implicit in Tool/Message contracts)

The Prompt Contract provides:
1. Uniform prompt template access
2. Template versioning and schema
3. Parameter substitution
4. Prompt registry abstraction

This interface enables:
- Prompt portability across frameworks
- Template versioning and A/B testing
- Centralized prompt management
- Prompt governance (approval workflows)

Hook Usage:
- pre_prompt_build: Intercept BEFORE prompt construction
- post_prompt_build: Modify AFTER prompt construction (allows modification)

Implementations:
Implementations:
- FilePromptProvider: Local file-based prompts
- RegistryPromptProvider: Centralized registry (future)

Architecture Note:
    Prompts are NOT explicitly a separate contract in the paper's 5 core
    contracts, but they are a critical abstraction for tool-using agents.
    We model them as an interface to maintain consistency.
"""

from typing import Any, Dict

from mas.runtime.contracts.base import CapabilityContract, Cardinality  # L3->L3


class PromptContract(CapabilityContract):

    contract_id = "prompt"
    cardinality = Cardinality.EXACTLY_ONE
    """Base interface for prompt fetching using hooks.
    
    All prompt fetching SHOULD go through these hooks to enable:
    - Prompt versioning (A/B testing)
    - Governance (approval required prompts)
    - Observability (track prompt usage)
    - Caching (avoid redundant fetches)
    
    Subclasses MUST implement fetch_prompt().
    """
    
    def fetch_prompt(self, prompt_ref: Dict[str, Any]) -> str:
        """Fetch prompt template by reference.
        
        This method is called WITHIN the hook pipeline:
        1. pre_prompt_build hook fires (validation)
        2. fetch_prompt() executes (template retrieval)
        3. post_prompt_build hook fires (modification allowed)
        
        Args:
            prompt_ref: Prompt reference with format:
                {"id": "greeting"}              # by ID
                {"name": "greeting"}            # by name
                {"prompt_id": "greeting"}       # alternate key
                {"path": "/path/to/prompt.yaml"} # file path
        
        Returns:
            Prompt text (template with {placeholders})
        
        Raises:
            NotImplementedError: Must be implemented by subclass
            KeyError: If prompt not found
        """
        raise NotImplementedError(
            f"{self.__class__.__name__} must implement fetch_prompt(). "
            "This method is invoked within the hook pipeline."
        )
    
    # Hook methods (optional overrides)
    
    def pre_prompt_build(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Hook called BEFORE prompt construction.
        
        Override this to implement:
        - Prompt governance (approval required?)
        - Version selection (A/B test logic)
        - Access logging (who fetched what)
        
        Args:
            context: {
                "prompt_ref": dict,
                "agent_id": str,
                "session_id": str,
            }
        
        Returns:
            Modified context
        """
        return context
    
    def post_prompt_build(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Hook called AFTER prompt construction (ALLOWS MODIFICATION).
        
        Override this to implement:
        - Prompt injection detection
        - Token count limits
        - Content filtering
        - Dynamic parameter substitution
        
        Args:
            context: {
                "prompt_ref": dict,
                "prompt_text": str,
                "agent_id": str,
            }
        
        Returns:
            Modified context (can modify prompt_text)
        """
        return context
