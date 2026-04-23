"""File-based Prompt Provider Plugin.

Loads prompts from JSON files in the filesystem.
Supports both inline prompts and MCP server references.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict

from mas.runtime.contracts.prompt_contract import PromptContract

logger = logging.getLogger(__name__)


class FilePromptProvider(PromptContract):
    """Load prompts from JSON files or provide inline prompts."""
    
    def __init__(self, base_dir: Path | str | None = None):
        """Initialize file prompt provider.
        
        Args:
            base_dir: Base directory for resolving relative prompt paths
        """
        super().__init__()
        self.base_dir = Path(base_dir) if base_dir else Path.cwd()
        self._cache: Dict[str, str] = {}
        
    def fetch_prompt(self, prompt_ref: Dict[str, Any]) -> str:
        """Fetch prompt from file or return inline prompt.
        
        Args:
            prompt_ref: Prompt reference dict with "path", "inline", or "prompt_id"
            
        Returns:
            Prompt string
        """
        # Case 1: Inline prompt provided
        if "inline" in prompt_ref:
            return prompt_ref["inline"]
        
        # Case 2: Prompt file path
        if "path" in prompt_ref:
            prompt_path = self.base_dir / prompt_ref["path"]
            return self._load_prompt_from_file(prompt_path)
        
        # Case 3: Prompt ID (for MCP server reference — not supported)
        if "prompt_id" in prompt_ref or "mcp_server" in prompt_ref:
            raise ValueError(
                f"MCP prompt reference is not supported by FilePromptProvider: {prompt_ref}. "
                f"Configure a McpPromptProvider instead."
            )
        
        # Case 4: No usable reference
        raise ValueError(
            f"No valid prompt reference found in: {prompt_ref!r}. "
            f"Provide 'inline', 'path', or configure a system_prompt in the agent manifest."
        )
    
    def _load_prompt_from_file(self, prompt_path: Path) -> str:
        """Load prompt from JSON file.
        
        Args:
            prompt_path: Path to prompt JSON file
            
        Returns:
            Prompt string
        """
        # Check cache
        cache_key = str(prompt_path)
        if cache_key in self._cache:
            return self._cache[cache_key]
        
        if not prompt_path.exists():
            raise FileNotFoundError(
                f"Prompt file not found: {prompt_path}"
            )
        
        with open(prompt_path) as f:
            data = json.load(f)
        
        # Support both {"prompt": "..."} and {"system_prompt": "..."} formats
        prompt_text = (
            data.get("prompt") or
            data.get("system_prompt") or
            data.get("content")
        )
        if not prompt_text:
            raise ValueError(
                f"Prompt file {prompt_path} does not contain 'prompt', "
                f"'system_prompt', or 'content' key."
            )
        
        self._cache[cache_key] = prompt_text
        logger.debug("Loaded prompt from %s", prompt_path)
        return prompt_text
    
    def clear_cache(self):
        """Clear the prompt cache."""
        self._cache.clear()
