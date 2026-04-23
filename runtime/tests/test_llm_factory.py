"""Tests for LLM Factory."""

import pytest
import sys
import os
from pathlib import Path
from unittest.mock import Mock, patch, MagicMock

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from mas.runtime.llm_factory import (
    LLMConfig,
    LLMFactory,
    create_llm,
    MODEL_PRESETS,
    create_llm_from_preset,
)

# Check if openai is available for tests that need it
try:
    import openai
    OPENAI_AVAILABLE = True
except ImportError:
    OPENAI_AVAILABLE = False

skip_if_no_openai = pytest.mark.skipif(
    not OPENAI_AVAILABLE, 
    reason="openai package not installed"
)


class TestLLMConfig:
    """Test LLMConfig class."""
    
    def test_config_creation(self):
        """Test creating LLM config."""
        config = LLMConfig(
            provider="openai",
            model="gpt-4",
            api_key="test_key",
            temperature=0.5,
        )
        
        assert config.provider == "openai"
        assert config.model == "gpt-4"
        assert config.api_key == "test_key"
        assert config.temperature == 0.5
    
    def test_config_with_defaults(self):
        """Test config with default parameters."""
        config = LLMConfig(provider="openai", model="gpt-4")
        
        assert config.temperature == 0.7
        assert config.max_tokens is None
    
    def test_config_to_dict(self):
        """Test converting config to dict."""
        config = LLMConfig(
            provider="azure",
            model="gpt-4",
            temperature=0.8,
            max_tokens=1000,
        )
        
        data = config.to_dict()
        
        assert data["provider"] == "azure"
        assert data["model"] == "gpt-4"
        assert data["temperature"] == 0.8
        assert data["max_tokens"] == 1000
    
    @patch.dict(os.environ, {"OPENAI_API_KEY": "env_key"})
    def test_default_api_key_from_env(self):
        """Test reading API key from environment."""
        config = LLMConfig(provider="openai", model="gpt-4")
        
        assert config.api_key == "env_key"
    
    @patch.dict(os.environ, {"AZURE_OPENAI_ENDPOINT": "https://test.azure.com"})
    def test_default_api_base_from_env(self):
        """Test reading API base from environment."""
        config = LLMConfig(provider="azure", model="gpt-4")
        
        assert config.api_base == "https://test.azure.com"
    
    def test_ollama_no_api_key_needed(self):
        """Test that Ollama doesn't need API key."""
        config = LLMConfig(provider="ollama", model="llama3")
        
        assert config.api_key is None


class TestLLMFactory:
    """Test LLMFactory class."""
    
    @skip_if_no_openai
    @patch("openai.OpenAI")
    @patch.dict(os.environ, {"OPENAI_API_KEY": "test_key"})
    def test_create_openai_llm(self, mock_openai_class):
        """Test creating OpenAI LLM."""
        mock_client = Mock()
        mock_openai_class.return_value = mock_client
        
        client = LLMFactory.create_llm(
            provider="openai",
            model="gpt-4",
        )
        
        assert client is mock_client
        mock_openai_class.assert_called_once()
    
    @skip_if_no_openai
    @patch("openai.AzureOpenAI")
    @patch.dict(
        os.environ,
        {
            "AZURE_OPENAI_API_KEY": "azure_key",
            "AZURE_OPENAI_ENDPOINT": "https://test.azure.com",
        },
    )
    def test_create_azure_llm(self, mock_azure_class):
        """Test creating Azure OpenAI LLM."""
        mock_client = Mock()
        mock_azure_class.return_value = mock_client
        
        client = LLMFactory.create_llm(
            provider="azure",
            model="gpt-4",
        )
        
        assert client is mock_client
        mock_azure_class.assert_called_once()
    
    @skip_if_no_openai
    @patch("openai.OpenAI")
    def test_create_ollama_llm(self, mock_openai_class):
        """Test creating Ollama LLM (uses OpenAI-compatible API)."""
        mock_client = Mock()
        mock_openai_class.return_value = mock_client
        
        client = LLMFactory.create_llm(
            provider="ollama",
            model="llama3",
        )
        
        assert client is mock_client
        # Should create OpenAI client with Ollama base_url
        call_kwargs = mock_openai_class.call_args[1]
        assert "localhost:11434" in call_kwargs["base_url"]
    
    def test_invalid_provider(self):
        """Test creating LLM with invalid provider."""
        with pytest.raises(ValueError, match="Unsupported provider"):
            LLMFactory.create_llm(
                provider="invalid",
                model="test",
            )
    
    @skip_if_no_openai
    def test_azure_missing_endpoint(self):
        """Test Azure without endpoint raises error."""
        with patch.dict(os.environ, {"AZURE_OPENAI_API_KEY": "test_key"}, clear=True):
            with pytest.raises(ValueError, match="AZURE_OPENAI_ENDPOINT"):
                LLMFactory.create_llm(
                    provider="azure",
                    model="gpt-4",
                )
    
    @patch("mas.runtime.llm_factory.LLMFactory.create_llm")
    def test_from_config_dict(self, mock_create):
        """Test creating LLM from config dict."""
        config = {
            "provider": "openai",
            "model": "gpt-4",
            "temperature": 0.5,
        }
        
        LLMFactory.from_config_dict(config)
        
        mock_create.assert_called_once_with(**config)
    
    @patch.dict(os.environ, {"AZURE_OPENAI_API_KEY": "key"})
    def test_detect_provider_azure(self):
        """Test auto-detecting Azure provider."""
        provider = LLMFactory.detect_provider()
        
        assert provider == "azure"
    
    def test_detect_provider_from_model(self):
        """Test auto-detecting provider from model name."""
        with patch.dict(os.environ, {}, clear=True):
            # GPT models -> OpenAI
            provider = LLMFactory.detect_provider(model="gpt-4")
            assert provider == "openai"
            
            # Llama models -> Ollama
            provider = LLMFactory.detect_provider(model="llama3:8b")
            assert provider == "ollama"
    
    def test_detect_provider_from_api_base(self):
        """Test auto-detecting provider from API base URL."""
        with patch.dict(os.environ, {}, clear=True):
            provider = LLMFactory.detect_provider(
                api_base="https://test.openai.azure.com"
            )
            assert provider == "azure"
            
            provider = LLMFactory.detect_provider(
                api_base="http://localhost:11434"
            )
            assert provider == "ollama"


class TestCreateLLM:
    """Test create_llm convenience function."""
    
    @patch("mas.runtime.llm_factory.LLMFactory.create_llm")
    def test_create_llm_with_explicit_provider(self, mock_create):
        """Test create_llm with explicit provider."""
        create_llm("gpt-4", provider="openai")
        
        mock_create.assert_called_once_with(
            provider="openai",
            model="gpt-4",
        )
    
    @patch("mas.runtime.llm_factory.LLMFactory.detect_provider")
    @patch("mas.runtime.llm_factory.LLMFactory.create_llm")
    def test_create_llm_auto_detect(self, mock_create, mock_detect):
        """Test create_llm with auto-detection."""
        mock_detect.return_value = "ollama"
        
        create_llm("llama3:8b")
        
        mock_detect.assert_called_once()
        mock_create.assert_called_once_with(
            provider="ollama",
            model="llama3:8b",
        )


class TestModelPresets:
    """Test model presets."""
    
    def test_presets_defined(self):
        """Test that common presets are defined."""
        assert "gpt4-turbo" in MODEL_PRESETS
        assert "gpt4" in MODEL_PRESETS
        assert "gpt35-turbo" in MODEL_PRESETS
        assert "llama3-8b" in MODEL_PRESETS
        assert "llama3-70b" in MODEL_PRESETS
        assert "mistral" in MODEL_PRESETS
    
    def test_preset_structure(self):
        """Test preset structure."""
        preset = MODEL_PRESETS["gpt4-turbo"]
        
        assert "provider" in preset
        assert "model" in preset
        assert "temperature" in preset
    
    @patch("mas.runtime.llm_factory.LLMFactory.from_config_dict")
    def test_create_from_preset(self, mock_from_config):
        """Test creating LLM from preset."""
        create_llm_from_preset("gpt4-turbo")
        
        mock_from_config.assert_called_once()
        config = mock_from_config.call_args[0][0]
        assert config["model"] == "gpt-4-turbo-preview"
    
    @patch("mas.runtime.llm_factory.LLMFactory.from_config_dict")
    def test_create_from_preset_with_overrides(self, mock_from_config):
        """Test creating LLM from preset with overrides."""
        create_llm_from_preset("gpt4-turbo", temperature=0.9, max_tokens=2000)
        
        config = mock_from_config.call_args[0][0]
        assert config["temperature"] == 0.9
        assert config["max_tokens"] == 2000
    
    def test_invalid_preset(self):
        """Test using invalid preset name."""
        with pytest.raises(ValueError, match="Unknown preset"):
            create_llm_from_preset("nonexistent")


class TestChatCompletion:
    """Test chat_completion function."""
    
    def test_chat_completion_mock(self):
        """Test chat completion with mock."""
        mock_client = Mock()
        mock_response = Mock()
        mock_response.choices = [Mock()]
        mock_response.choices[0].message.content = "Hello!"
        mock_response.choices[0].message.role = "assistant"
        mock_response.choices[0].finish_reason = "stop"
        mock_response.usage.prompt_tokens = 10
        mock_response.usage.completion_tokens = 5
        mock_response.usage.total_tokens = 15
        
        mock_client.chat.completions.create.return_value = mock_response
        
        # Import the actual function
        from mas.runtime.llm_factory import chat_completion
        
        result = chat_completion(
            client=mock_client,
            messages=[{"role": "user", "content": "Hi"}],
            model="gpt-4",
        )
        
        assert result["content"] == "Hello!"
        assert result["role"] == "assistant"
        assert result["finish_reason"] == "stop"
        assert result["usage"]["total_tokens"] == 15


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
