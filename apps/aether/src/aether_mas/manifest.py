from abc import ABC, abstractmethod
from typing import Dict, Any, Union
from mas.runtime.base_agent import BaseAgent

class AgentManifest(ABC):
    """
    Defines a deployable agent configuration.
    """
    @property
    @abstractmethod
    def agent_id(self) -> str:
        """The identifier/type of this agent (e.g., 'assistant')."""
        pass

    @property
    @abstractmethod
    def description(self) -> str:
        """Human-readable description."""
        pass

    @abstractmethod
    async def create_runtime(self, dependencies: Dict[str, Any]) -> BaseAgent:
        """
        Creates an executable instance of the agent.
        """
        pass
