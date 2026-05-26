"""Memory Plugin - Conversation management and token tracking.

Inspired by aether-agents Memory system. Manages conversation history,
token counting, context window management, and memory truncation strategies.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Literal, Optional, Union

from mas.runtime.contracts.base import BasePlugin
from mas.runtime.contracts.content_types import (
    Content,
    content_to_api,
    content_to_str,
    estimate_content_tokens,
)

logger = logging.getLogger(__name__)


class MemoryBlock:
    """Immutable block of conversation history.
    
    Supports both text-only (str) and multimodal (list of ContentPart) content.
    Text-only content is stored as a plain string for backwards compatibility.
    """
    
    def __init__(
        self,
        role: Literal["system", "user", "assistant", "tool"],
        content: Content,
        name: Optional[str] = None,
        token_count: Optional[int] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ):
        self.role = role
        self.content = content
        self.name = name
        self.token_count = token_count or estimate_content_tokens(content)
        self.metadata = metadata or {}
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to OpenAI-compatible message dict."""
        msg: Dict[str, Any] = {"role": self.role, "content": content_to_api(self.content)}
        if self.name:
            msg["name"] = self.name
        return msg
    
    def __repr__(self) -> str:
        text = content_to_str(self.content)
        preview = text[:50] + "..." if len(text) > 50 else text
        return f"MemoryBlock(role={self.role!r}, tokens={self.token_count}, content={preview!r})"


class Memory:
    """Conversation memory with token management."""
    
    def __init__(
        self,
        max_tokens: int = 128_000,
        system_prompt: Optional[str] = None,
        truncation_strategy: Literal["fifo", "keep_recent", "summarize"] = "keep_recent",
    ):
        """Initialize memory manager.
        
        Args:
            max_tokens: Maximum context window size
            system_prompt: System prompt (preserved during truncation)
            truncation_strategy: How to handle overflow:
                - fifo: Drop oldest messages first
                - keep_recent: Keep system + recent messages
                - summarize: Summarize old messages (requires LLM call)
        """
        self.max_tokens = max_tokens
        self.truncation_strategy = truncation_strategy
        self._blocks: List[MemoryBlock] = []
        self._system_block: Optional[MemoryBlock] = None
        
        if system_prompt:
            self.set_system_prompt(system_prompt)
    
    def set_system_prompt(self, prompt: str) -> None:
        """Set or update system prompt (always preserved)."""
        self._system_block = MemoryBlock(role="system", content=prompt)
        logger.debug("Set system prompt (%s tokens)", self._system_block.token_count)
    
    def add(
        self,
        role: Literal["user", "assistant", "tool"],
        content: str,
        name: Optional[str] = None,
        **metadata: Any,
    ) -> MemoryBlock:
        """Add a message to memory.
        
        Args:
            role: Message role
            content: Message content
            name: Optional name for tool messages
            **metadata: Additional metadata
        
        Returns:
            Created MemoryBlock
        """
        block = MemoryBlock(role=role, content=content, name=name, metadata=metadata)
        self._blocks.append(block)
        
        # Trigger truncation if needed
        self._maybe_truncate()
        
        logger.debug("Added %s message (%s tokens, total: %s)", role, block.token_count, self.total_tokens())
        return block
    
    def get_messages(self) -> List[Dict[str, Any]]:
        """Get all messages in OpenAI-compatible format."""
        messages = []
        if self._system_block:
            messages.append(self._system_block.to_dict())
        messages.extend(block.to_dict() for block in self._blocks)
        return messages
    
    def total_tokens(self) -> int:
        """Calculate total token count."""
        system_tokens = self._system_block.token_count if self._system_block else 0
        conversation_tokens = sum(block.token_count for block in self._blocks)
        return system_tokens + conversation_tokens
    
    def _maybe_truncate(self) -> None:
        """Truncate memory if over max_tokens."""
        if self.total_tokens() <= self.max_tokens:
            return
        
        logger.warning(
            f"Memory overflow: {self.total_tokens()} > {self.max_tokens} tokens. "
            f"Applying {self.truncation_strategy} strategy"
        )
        
        if self.truncation_strategy == "fifo":
            self._truncate_fifo()
        elif self.truncation_strategy == "keep_recent":
            self._truncate_keep_recent()
        elif self.truncation_strategy == "summarize":
            logger.warning("Summarization not implemented, falling back to keep_recent")
            self._truncate_keep_recent()
    
    def _truncate_fifo(self) -> None:
        """Drop oldest messages until under max_tokens."""
        system_tokens = self._system_block.token_count if self._system_block else 0
        budget = self.max_tokens - system_tokens
        
        cumulative = 0
        keep_from = len(self._blocks)
        
        # Scan from end to start
        for i in range(len(self._blocks) - 1, -1, -1):
            cumulative += self._blocks[i].token_count
            if cumulative > budget:
                keep_from = i + 1
                break
        
        dropped = len(self._blocks) - keep_from
        self._blocks = self._blocks[keep_from:]
        
        if dropped > 0:
            logger.info("Dropped %s oldest messages", dropped)
    
    def _truncate_keep_recent(self) -> None:
        """Keep system prompt + recent messages that fit."""
        system_tokens = self._system_block.token_count if self._system_block else 0
        budget = self.max_tokens - system_tokens
        
        # Always keep last 10 messages or whatever fits
        keep_count = min(10, len(self._blocks))
        recent_tokens = sum(
            block.token_count for block in self._blocks[-keep_count:]
        )
        
        while recent_tokens > budget and keep_count > 1:
            keep_count -= 1
            recent_tokens = sum(
                block.token_count for block in self._blocks[-keep_count:]
            )
        
        dropped = len(self._blocks) - keep_count
        self._blocks = self._blocks[-keep_count:]
        
        if dropped > 0:
            logger.info("Dropped %s old messages, kept %s recent", dropped, keep_count)
    
    def clear(self, keep_system: bool = True) -> None:
        """Clear conversation history.
        
        Args:
            keep_system: Whether to preserve system prompt
        """
        self._blocks = []
        if not keep_system:
            self._system_block = None
        logger.info("Cleared conversation memory")
    
    def get_blocks(self) -> List[MemoryBlock]:
        """Get raw memory blocks (for inspection/debugging)."""
        return list(self._blocks)
    
    def __len__(self) -> int:
        """Return number of conversation messages (excluding system)."""
        return len(self._blocks)


class MemoryPlugin(BasePlugin):
    """Plugin that adds memory management to an agent.
    
    Features:
    - Conversation history with token tracking
    - System prompt preservation
    - Automatic truncation strategies
    - Token budget management
    
    Example:
        >>> plugin = MemoryPlugin(max_tokens=8000)
        >>> plugin.memory.set_system_prompt("You are a helpful assistant")
        >>> plugin.memory.add("user", "Hello!")
        >>> plugin.memory.add("assistant", "Hi there!")
        >>> messages = plugin.memory.get_messages()
    """
    
    def __init__(
        self,
        max_tokens: int = 128_000,
        system_prompt: Optional[str] = None,
        truncation_strategy: Literal["fifo", "keep_recent", "summarize"] = "keep_recent",
    ):
        """Initialize memory plugin.
        
        Args:
            max_tokens: Maximum context window
            system_prompt: Initial system prompt
            truncation_strategy: Truncation strategy on overflow
        """
        self.memory = Memory(
            max_tokens=max_tokens,
            system_prompt=system_prompt,
            truncation_strategy=truncation_strategy,
        )
    
    def add_user_message(self, content: str, **metadata: Any) -> MemoryBlock:
        """Add user message to memory.
        
        Hooks: pre_agent_state_update, post_agent_state_update
        """
        # Pre-hook: L9/L8 Intra-Agent State Update
        if hasattr(self, "registry") and self.registry:
            context = {
                "operation": "update",
                "target": "memory",
                # Explicit Source and Destination
                "source_id": self.agent_id,
                "target_id": "conversation_history",
                "key": "conversation_history",
                "value": {"role": "user", "content": content},
                "agent_id": self.agent_id,
            }
            context = self.registry.execute_hooks("pre_agent_state_update", context)
            
            if context.get("blocked"):
                raise PermissionError(f"Memory update blocked: {context.get('reason', 'Policy violation')}")
        
        # Execute operation
        block = self.memory.add("user", content, **metadata)
        
        # Post-hook: Telemetry
        if hasattr(self, "registry") and self.registry:
            self.registry.execute_hooks("post_agent_state_update", {
                "operation": "update",
                "target": "memory",
                "key": "conversation_history",
                "status": "success",
                "delta_tokens": block.token_count,
            })
        
        return block
    
    def add_assistant_message(self, content: str, **metadata: Any) -> MemoryBlock:
        """Add assistant message to memory.
        
        Hooks: pre_agent_state_update, post_agent_state_update
        """
        if hasattr(self, "registry") and self.registry:
            context = {
                "operation": "update",
                "target": "memory",
                "key": "conversation_history",
                "value": {"role": "assistant", "content": content},
                "agent_id": self.agent_id,
            }
            context = self.registry.execute_hooks("pre_agent_state_update", context)
            
            if context.get("blocked"):
                raise PermissionError(f"Memory update blocked: {context.get('reason', 'Policy violation')}")
        
        # Execute operation
        block = self.memory.add("assistant", content, **metadata)
        
        if hasattr(self, "registry") and self.registry:
            self.registry.execute_hooks("post_agent_state_update", {
                "operation": "update",
                "target": "memory",
                "status": "success",
                "delta_tokens": block.token_count,
            })
        
        return block
    
    def add_tool_message(
        self,
        content: str,
        name: str,
        **metadata: Any,
    ) -> MemoryBlock:
        """Add tool output to memory.
        
        Hooks: pre_agent_state_update, post_agent_state_update
        """
        if hasattr(self, "registry") and self.registry:
            context = {
                "operation": "update",
                "target": "memory",
                "key": "conversation_history",
                "value": {"role": "tool", "name": name, "content": content},
                "agent_id": self.agent_id,
            }
            context = self.registry.execute_hooks("pre_agent_state_update", context)
            
            if context.get("blocked"):
                raise PermissionError("Memory update blocked: Policy violation")

        # Execute operation
        block = self.memory.add("tool", content, name=name, **metadata)
        
        if hasattr(self, "registry") and self.registry:
            self.registry.execute_hooks("post_agent_state_update", {
                "operation": "update",
                "target": "memory",
                "status": "success",
                "delta_tokens": block.token_count,
            })
        
        return block
    
    def get_messages(self) -> List[Dict[str, Any]]:
        """Get all messages for LLM call."""
        return self.memory.get_messages()
    
    def set_system_prompt(self, prompt: str) -> None:
        """Set or update system prompt."""
        self.memory.set_system_prompt(prompt)
    
    def clear_conversation(self, keep_system: bool = True) -> None:
        """Clear conversation history."""
        self.memory.clear(keep_system=keep_system)
    
    def total_tokens(self) -> int:
        """Get total token count."""
        return self.memory.total_tokens()
    
    def __repr__(self) -> str:
        return (
            f"MemoryPlugin(messages={len(self.memory)}, "
            f"tokens={self.total_tokens()}/{self.memory.max_tokens})"
        )
