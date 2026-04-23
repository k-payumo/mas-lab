"""LLM Factory - Unified interface for multiple LLM providers.

Inspired by aether-agents LLM factory. Supports Azure OpenAI, OpenAI, Ollama
with consistent API and automatic provider detection.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Literal, Optional, Union

logger = logging.getLogger(__name__)

# Provider type hints
ProviderType = Literal["azure", "openai", "ollama"]


class LLMConfig:
    """Configuration for LLM provider."""
    
    def __init__(
        self,
        provider: ProviderType,
        model: str,
        api_key: Optional[str] = None,
        api_base: Optional[str] = None,
        api_version: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        **extra_params: Any,
    ):
        """Initialize LLM configuration.
        
        Args:
            provider: Provider type (azure/openai/ollama)
            model: Model identifier
            api_key: API key (read from env if not provided)
            api_base: API base URL
            api_version: API version (Azure only)
            temperature: Sampling temperature
            max_tokens: Maximum tokens to generate
            **extra_params: Provider-specific parameters
        """
        self.provider = provider
        self.model = model
        self.api_key = api_key or self._get_default_api_key(provider)
        self.api_base = api_base or self._get_default_api_base(provider)
        self.api_version = api_version
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.extra_params = extra_params
    
    @staticmethod
    def _get_default_api_key(provider: ProviderType) -> Optional[str]:
        """Get default API key from environment."""
        if provider == "azure":
            return os.getenv("AZURE_OPENAI_API_KEY")
        elif provider == "openai":
            return os.getenv("OPENAI_API_KEY")
        elif provider == "ollama":
            return None  # Ollama doesn't need API key
        return None
    
    @staticmethod
    def _get_default_api_base(provider: ProviderType) -> Optional[str]:
        """Get default API base URL from environment."""
        if provider == "azure":
            return os.getenv("AZURE_OPENAI_ENDPOINT")
        elif provider == "openai":
            return None  # Use default OpenAI endpoint
        elif provider == "ollama":
            return os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
        return None
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dict."""
        return {
            "provider": self.provider,
            "model": self.model,
            "api_base": self.api_base,
            "api_version": self.api_version,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            **self.extra_params,
        }


class LLMFactory:
    """Factory for creating LLM clients."""
    
    @staticmethod
    def create_llm(
        provider: ProviderType,
        model: str,
        api_key: Optional[str] = None,
        api_base: Optional[str] = None,
        api_version: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        **extra_params: Any,
    ) -> Any:
        """Create an LLM client.
        
        Args:
            provider: Provider type (azure/openai/ollama)
            model: Model identifier
            api_key: API key
            api_base: API base URL
            api_version: API version (Azure)
            temperature: Sampling temperature
            max_tokens: Max tokens
            **extra_params: Provider-specific params
        
        Returns:
            LLM client instance (provider-specific)
        
        Raises:
            ImportError: If required package not installed
            ValueError: If invalid configuration
        """
        config = LLMConfig(
            provider=provider,
            model=model,
            api_key=api_key,
            api_base=api_base,
            api_version=api_version,
            temperature=temperature,
            max_tokens=max_tokens,
            **extra_params,
        )
        
        if provider == "azure":
            return LLMFactory._create_azure_llm(config)
        elif provider == "openai":
            return LLMFactory._create_openai_llm(config)
        elif provider == "ollama":
            return LLMFactory._create_ollama_llm(config)
        else:
            raise ValueError(f"Unsupported provider: {provider}")
    
    @staticmethod
    def _create_azure_llm(config: LLMConfig) -> Any:
        """Create Azure OpenAI client."""
        try:
            from openai import AzureOpenAI
        except ImportError:
            raise ImportError(
                "openai package required for Azure. Install with: pip install openai"
            )
        
        if not config.api_key:
            raise ValueError("Azure OpenAI requires AZURE_OPENAI_API_KEY environment variable")
        if not config.api_base:
            raise ValueError("Azure OpenAI requires AZURE_OPENAI_ENDPOINT environment variable")
        
        client = AzureOpenAI(
            api_key=config.api_key,
            api_version=config.api_version or "2024-02-01",
            azure_endpoint=config.api_base,
        )
        
        logger.info("Created Azure OpenAI client: %s", config.model)
        return client
    
    @staticmethod
    def _create_openai_llm(config: LLMConfig) -> Any:
        """Create OpenAI client."""
        try:
            from openai import OpenAI
        except ImportError:
            raise ImportError(
                "openai package required. Install with: pip install openai"
            )
        
        if not config.api_key:
            raise ValueError("OpenAI requires OPENAI_API_KEY environment variable")
        
        kwargs = {"api_key": config.api_key}
        if config.api_base:
            kwargs["base_url"] = config.api_base
        
        client = OpenAI(**kwargs)
        
        logger.info("Created OpenAI client: %s", config.model)
        return client
    
    @staticmethod
    def _create_ollama_llm(config: LLMConfig) -> Any:
        """Create Ollama client."""
        try:
            from openai import OpenAI
        except ImportError:
            raise ImportError(
                "openai package required for Ollama client. Install with: pip install openai"
            )
        
        # Ollama exposes OpenAI-compatible API
        client = OpenAI(
            base_url=config.api_base or "http://localhost:11434/v1",
            api_key="ollama",  # Dummy key, not used
        )
        
        logger.info("Created Ollama client: %s", config.model)
        return client
    
    @staticmethod
    def from_config_dict(config: Dict[str, Any]) -> Any:
        """Create LLM from configuration dictionary.
        
        Args:
            config: Configuration dict with provider, model, etc.
        
        Returns:
            LLM client instance
        """
        return LLMFactory.create_llm(**config)
    
    @staticmethod
    def detect_provider(
        model: Optional[str] = None,
        api_base: Optional[str] = None,
    ) -> ProviderType:
        """Auto-detect provider from environment/model name.
        
        Args:
            model: Model name
            api_base: API base URL
        
        Returns:
            Detected provider type
        """
        # Check environment variables
        if os.getenv("AZURE_OPENAI_API_KEY"):
            return "azure"
        
        # Check API base URL
        if api_base:
            if "azure" in api_base.lower():
                return "azure"
            elif "ollama" in api_base.lower() or ":11434" in api_base:
                return "ollama"
        
        # Check model name patterns
        if model:
            if model.startswith("gpt-"):
                return "openai"
            elif ":" in model or model in ["llama3", "mistral", "mixtral"]:
                return "ollama"
        
        # Default to OpenAI
        logger.warning("Could not auto-detect provider, defaulting to openai")
        return "openai"


def create_llm(
    model: str,
    provider: Optional[ProviderType] = None,
    **kwargs: Any,
) -> Any:
    """Convenience function to create LLM client.
    
    Args:
        model: Model identifier
        provider: Provider type (auto-detected if None)
        **kwargs: Additional configuration
    
    Returns:
        LLM client instance
    
    Example:
        >>> # Azure
        >>> llm = create_llm("gpt-4", provider="azure")
        >>> 
        >>> # OpenAI
        >>> llm = create_llm("gpt-4-turbo")
        >>> 
        >>> # Ollama
        >>> llm = create_llm("llama3:8b", provider="ollama")
    """
    if provider is None:
        provider = LLMFactory.detect_provider(
            model=model,
            api_base=kwargs.get("api_base"),
        )
    
    return LLMFactory.create_llm(provider=provider, model=model, **kwargs)


def chat_completion(
    client: Any,
    messages: List[Dict[str, str]],
    model: str,
    temperature: float = 0.7,
    max_tokens: Optional[int] = None,
    **kwargs: Any,
) -> Dict[str, Any]:
    """Universal chat completion call across providers.
    
    Args:
        client: LLM client (Azure/OpenAI/Ollama)
        messages: Conversation messages
        model: Model identifier
        temperature: Sampling temperature
        max_tokens: Max tokens
        **kwargs: Provider-specific params
    
    Returns:
        Completion response dict
    """
    params = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
    }
    
    if max_tokens:
        params["max_tokens"] = max_tokens
    
    params.update(kwargs)
    
    response = client.chat.completions.create(**params)
    
    return {
        "content": response.choices[0].message.content,
        "role": response.choices[0].message.role,
        "finish_reason": response.choices[0].finish_reason,
        "usage": {
            "prompt_tokens": response.usage.prompt_tokens,
            "completion_tokens": response.usage.completion_tokens,
            "total_tokens": response.usage.total_tokens,
        },
    }


# Pre-configured model presets
MODEL_PRESETS = {
    "gpt4-turbo": {
        "provider": "openai",
        "model": "gpt-4-turbo-preview",
        "temperature": 0.7,
        "max_tokens": 4096,
    },
    "gpt4": {
        "provider": "openai",
        "model": "gpt-4",
        "temperature": 0.7,
        "max_tokens": 8192,
    },
    "gpt35-turbo": {
        "provider": "openai",
        "model": "gpt-3.5-turbo",
        "temperature": 0.7,
        "max_tokens": 4096,
    },
    "llama3-8b": {
        "provider": "ollama",
        "model": "llama3:8b",
        "temperature": 0.7,
    },
    "llama3-70b": {
        "provider": "ollama",
        "model": "llama3:70b",
        "temperature": 0.7,
    },
    "mistral": {
        "provider": "ollama",
        "model": "mistral:latest",
        "temperature": 0.7,
    },
}


def create_llm_from_preset(preset_name: str, **overrides: Any) -> Any:
    """Create LLM from preset configuration.
    
    Args:
        preset_name: Preset name (e.g., "gpt4-turbo")
        **overrides: Override preset parameters
    
    Returns:
        LLM client instance
    """
    if preset_name not in MODEL_PRESETS:
        raise ValueError(
            f"Unknown preset: {preset_name}. Available: {list(MODEL_PRESETS.keys())}"
        )
    
    config = {**MODEL_PRESETS[preset_name], **overrides}
    return LLMFactory.from_config_dict(config)
