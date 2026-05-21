"""LLM model access plugins — OpenAI-compatible and mock."""

from mas.library.standard.plugins.llm.openai import OpenAIModelAccess
from mas.library.standard.plugins.llm.mock import MockModelAccess

__all__ = ["OpenAIModelAccess", "MockModelAccess"]
