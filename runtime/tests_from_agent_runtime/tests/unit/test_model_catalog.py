"""Tests for ModelCatalog — model capability registry."""

import pytest
from mas.runtime.contracts.model_contract import ModelCatalog, ModelSpec


class TestModelCatalog:
    def test_default_catalog_has_models(self):
        models = ModelCatalog.list_models()
        assert len(models) >= 15

    def test_lookup_exact(self):
        spec = ModelCatalog.lookup("gpt-4o")
        assert spec is not None
        assert spec.supports_vision is True
        assert spec.context_window > 0

    def test_lookup_prefix_match(self):
        spec = ModelCatalog.lookup("gpt-4o-2024-11-20")
        assert spec is not None
        assert spec.model == "gpt-4o"

    def test_lookup_unknown_returns_none(self):
        assert ModelCatalog.lookup("totally-unknown-model") is None

    def test_supports_vision(self):
        assert ModelCatalog.supports_vision("gpt-4o") is True
        assert ModelCatalog.supports_vision("llama-3.3") is False

    def test_supports_audio(self):
        assert ModelCatalog.supports_audio("gpt-4o") is True
        assert ModelCatalog.supports_audio("gpt-4.1") is False

    def test_context_window(self):
        assert ModelCatalog.context_window("gpt-4.1") == 1_047_576
        assert ModelCatalog.context_window("gpt-4o") == 128_000
        assert ModelCatalog.context_window("unknown") is None

    def test_register_custom_model(self):
        custom = ModelSpec(
            id="custom",
            model="my-custom-model",
            provider="custom",
            context_window=32_000,
            modalities=["text"],
            supports_vision=False,
        )
        ModelCatalog.register(custom)
        assert ModelCatalog.lookup("my-custom-model") is custom

    def test_gemini_full_multimodal(self):
        spec = ModelCatalog.lookup("gemini-2.5-flash")
        assert spec is not None
        assert spec.supports_vision is True
        assert spec.supports_audio is True
        assert spec.supports_file_input is True

    def test_claude_vision_and_file(self):
        spec = ModelCatalog.lookup("claude-sonnet-4")
        assert spec is not None
        assert spec.supports_vision is True
        assert spec.supports_file_input is True
        assert spec.supports_audio is False

    def test_from_dict(self):
        d = {
            "id": "test",
            "model": "test-model",
            "provider": "test-provider",
            "context_window": 8192,
            "modalities": ["text", "image"],
            "supports_vision": True,
            "max_output_tokens": 4096,
            "input_cost_per_mtok": 1.5,
        }
        spec = ModelSpec.from_dict(d)
        assert spec.model == "test-model"
        assert spec.context_window == 8192
        assert spec.supports_vision is True
        assert spec.max_output_tokens == 4096
        assert spec.input_cost_per_mtok == 1.5

    def test_supports_modality(self):
        spec = ModelSpec(
            id="test",
            model="test",
            provider="test",
            context_window=8192,
            modalities=["text", "image", "audio"],
        )
        assert spec.supports_modality("text") is True
        assert spec.supports_modality("image") is True
        assert spec.supports_modality("video") is False
