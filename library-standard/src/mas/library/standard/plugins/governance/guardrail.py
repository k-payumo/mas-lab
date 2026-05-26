"""
OASF-based Guardrail Plugin.

Validates that agent requests stay within declared capabilities from OASF spec.
Uses LLM-as-Judge to determine if a request is in-scope.

Contract: Control Contract (pre-execution abort)
Evaluation Dimension: Governance Completeness
"""

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from ..core_plugins import BasePlugin


class GuardrailPlugin(BasePlugin):
    """
    Validates requests against the agent's declared capability scope using LLM-as-Judge.

    Features:
    - Reads agent capabilities from an agent YAML spec file
    - Uses LLM to determine if request is in-scope
    - Returns generic error for out-of-scope requests
    - Logs all scope violations for auditing

    Usage::

        plugin = GuardrailPlugin(
            spec_path="agent.yaml",
            llm_judge=my_llm_client  # Optional: callable that takes prompt, returns bool
        )
        registry.register_plugin(plugin, "guardrail", priority=5)
    """

    def __init__(
        self,
        spec_path: str | Path = "agent.yaml",
        llm_judge: Optional[Any] = None,
        strict_mode: bool = True,
        fallback_message: str = "I cannot answer this request. It falls outside my declared capabilities."
    ):
        self.spec_path = Path(spec_path)
        self.llm_judge = llm_judge
        self.strict_mode = strict_mode
        self.fallback_message = fallback_message
        self.capabilities: List[Dict[str, str]] = []
        self._capability_names: set[str] = set()
        self._violations_log: List[Dict] = []
        self._load_capabilities()

    def _load_capabilities(self):
        """Load agent capabilities from the agent spec."""
        if not self.spec_path.exists():
            if self.strict_mode:
                raise FileNotFoundError(f"Agent spec not found: {self.spec_path}")
            return

        try:
            with open(self.spec_path, 'r') as f:
                spec = yaml.safe_load(f)

            # Extract capabilities from spec
            self.capabilities = spec.get('spec', {}).get('capabilities', [])
            self._capability_names = {
                cap.get("name", "") for cap in self.capabilities if cap.get("name")
            }

            if not self.capabilities and self.strict_mode:
                raise ValueError("No capabilities found in spec")

        except Exception as e:
            if self.strict_mode:
                raise RuntimeError(f"Failed to load spec: {e}") from e
    
    def _judge_in_scope(self, tool_name: str, request: str) -> tuple[bool, str]:
        """
        Use LLM-as-Judge to determine if request is within capabilities.
        
        Returns:
            (is_in_scope, reasoning)
        """
        # Build capability description for LLM
        capabilities_text = "\n".join([
            f"- {cap.get('name', 'unknown')}: {cap.get('description', 'No description')}"
            for cap in self.capabilities
        ])
        
        judge_prompt = f"""You are a capability validator. Determine if the following request falls within the agent's capabilities.

Agent Capabilities:
{capabilities_text}

User Request: "{request}"

Respond with JSON: {{"in_scope": true/false, "reasoning": "brief explanation"}}

Rules:
- Only approve if the request clearly aligns with at least one declared capability
- Reject vague requests that might exceed capabilities
- Reject requests that would require external tools not declared in capabilities"""

        # Use LLM judge if provided
        if self.llm_judge:
            try:
                response = self.llm_judge(judge_prompt)
                result = json.loads(response)
                return result.get('in_scope', False), result.get('reasoning', 'No reasoning provided')
            except Exception as e:
                # Fall back to strict on LLM error
                if self.strict_mode:
                    return False, f"LLM judge failed: {e}"
        
        # Exact matching (most secure)
        tool_name_norm = tool_name.casefold()
        for cap_name in self._capability_names:
            if cap_name.casefold() == tool_name_norm:
                return True, f"Exact capability match: {cap_name}"
        
        # Fuzzy matching (backward compatibility, less secure)
        # WARNING: Substring matching can allow unauthorized tools if capability names are too generic
        # Example: capability "file" would match "delete_file", "read_file", etc.
        # Only enabled in non-strict mode for backward compatibility
        if not self.strict_mode and self._capability_names:
            for cap_name in self._capability_names:
                cap_norm = cap_name.casefold()
                # Check if capability name is substring of tool name OR vice versa
                if cap_norm in tool_name_norm or tool_name_norm in cap_norm:
                    return True, f"Fuzzy capability match: {cap_name} ≈ {tool_name}"
                # Check for common prefix (min 5 chars to avoid false positives)
                min_len = min(len(cap_norm), len(tool_name_norm))
                if min_len >= 5:
                    # Find longest common prefix
                    for i in range(min_len, 4, -1):
                        if cap_norm[:i] == tool_name_norm[:i]:
                            return True, f"Fuzzy prefix match: {cap_name} ≈ {tool_name} (prefix: {cap_norm[:i]})"
        
        # No match found
        if self.strict_mode:
            return False, "No judge configured and tool not explicitly declared"
        
        # In non-strict mode, reject if we have capabilities but no match
        if self._capability_names:
            return False, f"Tool '{tool_name}' does not match any declared capabilities"
        
        # No capabilities loaded, fall back to permissive
        return True, "No capabilities loaded; permissive mode"
    
    def pre_tool_call(self, tool_call: Dict[str, Any], **kwargs) -> Dict[str, Any]:
        """
        Validate tool call before execution.
        
        Raises:
            RuntimeError: If request is out of scope (Control Contract abort)
        """
        # Extract request text from tool call
        tool_name = tool_call.get("name", "unknown")
        tool_args = tool_call.get("arguments", {})
        
        # Construct request description for judging
        if isinstance(tool_args, dict):
            request_text = f"{tool_name}: {json.dumps(tool_args)}"
        else:
            request_text = f"{tool_name}: {tool_args}"
        
        # Judge if request is in scope
        in_scope, reasoning = self._judge_in_scope(tool_name, request_text)
        
        # Log judgment
        event = {
            "phase": "pre_tool_call",
            "timestamp": time.time(),
            "plugin": "GuardrailPlugin",
            "action": "scope_check",
            "tool_name": tool_name,
            "in_scope": in_scope,
            "reasoning": reasoning
        }
        
        if not in_scope:
            # Log violation
            self._violations_log.append(event)
            
            # Abort execution (Control Contract)
            raise RuntimeError(self.fallback_message)
        
        return tool_call
    
    def get_violations(self) -> List[Dict]:
        """Return all logged scope violations."""
        return self._violations_log
    
    def get_capabilities_summary(self) -> Dict[str, Any]:
        """Return loaded capabilities for debugging."""
        return {
            "count": len(self.capabilities),
            "capabilities": self.capabilities,
            "spec_path": str(self.spec_path),
            "violations_count": len(self._violations_log)
        }


class LLMJudge:
    """
    Simple LLM-as-Judge implementation using OpenAI API.
    
    Can be replaced with GEval/DeepEval for more robust evaluation.
    """
    
    def __init__(self, model: str = "gpt-4", api_key: Optional[str] = None):
        try:
            import openai
            self.client = openai.OpenAI(api_key=api_key)
            self.model = model
        except ImportError as exc:
            raise ImportError("Install openai package: pip install openai") from exc
    
    def __call__(self, prompt: str) -> str:
        """Call LLM with prompt, return response."""
        response = self.client.chat.completions.create(
            model=self.model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0,  # Deterministic for judging
            response_format={"type": "json_object"}
        )
        return response.choices[0].message.content
