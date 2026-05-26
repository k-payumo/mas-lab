"""
Tests for guardrail plugin with capability validation.
"""

import tempfile
from pathlib import Path

import pytest
import yaml
from mas.library.standard.plugins.governance.guardrail import GuardrailPlugin


class TestGuardrailPlugin:
    """Test capability guardrail plugin."""
    
    @pytest.fixture
    def test_spec(self):
        """Create test agent spec."""
        return {
            "apiVersion": "mas/v1",
            "kind": "Agent",
            "metadata": {"name": "test-agent", "version": "1.0.0"},
            "spec": {
                "capabilities": [
                    {"name": "weather", "description": "Get current weather for a location"},
                    {"name": "calculator", "description": "Perform basic arithmetic operations"}
                ]
            }
        }
    
    @pytest.fixture
    def spec_file(self, test_spec):
        """Create temporary agent spec file."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
            yaml.dump(test_spec, f)
            yield f.name
        # Cleanup
        Path(f.name).unlink(missing_ok=True)
    
    def test_load_capabilities(self, spec_file):
        """Test loading capabilities from agent spec."""
        plugin = GuardrailPlugin(spec_path=spec_file, strict_mode=False)
        
        assert len(plugin.capabilities) == 2
        assert plugin.capabilities[0]["name"] == "weather"
        assert plugin.capabilities[1]["name"] == "calculator"
    
    def test_missing_spec_strict_mode_raises(self):
        """Test missing spec raises in strict mode."""
        with pytest.raises(FileNotFoundError):
            GuardrailPlugin(spec_path="nonexistent.yaml", strict_mode=True)
    
    def test_missing_spec_permissive_mode(self):
        """Test missing spec is silently ignored in permissive mode."""
        plugin = GuardrailPlugin(spec_path="nonexistent.yaml", strict_mode=False)
        
        assert len(plugin.capabilities) == 0
    
    def test_in_scope_request_allowed(self, spec_file):
        """Test in-scope request is allowed."""
        plugin = GuardrailPlugin(spec_path=spec_file, strict_mode=False)
        
        tool_call = {
            "name": "get_weather",
            "arguments": {"location": "Paris"}
        }
        
        # Should not raise
        result = plugin.pre_tool_call(tool_call)
        assert result == tool_call
    
    def test_out_of_scope_request_blocked(self, spec_file):
        """Test out-of-scope request is blocked."""
        plugin = GuardrailPlugin(spec_path=spec_file, strict_mode=False)
        
        tool_call = {
            "name": "delete_database",
            "arguments": {"db_name": "production"}
        }
        
        with pytest.raises(RuntimeError, match="cannot answer this request"):
            plugin.pre_tool_call(tool_call)
    
    def test_violations_logged(self, spec_file):
        """Test violations are logged."""
        plugin = GuardrailPlugin(spec_path=spec_file, strict_mode=False)
        
        tool_call = {
            "name": "rm_rf",
            "arguments": {"/": True}
        }
        
        try:
            plugin.pre_tool_call(tool_call)
        except RuntimeError:
            pass
        
        violations = plugin.get_violations()
        assert len(violations) == 1
        assert violations[0]["tool_name"] == "rm_rf"
        assert violations[0]["in_scope"] is False
    
    def test_fuzzy_matching_calculator(self, spec_file):
        """Test fuzzy matching for calc/calculator."""
        plugin = GuardrailPlugin(spec_path=spec_file, strict_mode=False)
        
        # "calculate" should match "calculator" capability
        tool_call = {
            "name": "calculate",
            "arguments": {"expression": "2 + 2"}
        }
        
        result = plugin.pre_tool_call(tool_call)
        assert result == tool_call  # Should not raise
    
    def test_stem_matching(self, spec_file):
        """Test stem matching for partial keyword matches."""
        plugin = GuardrailPlugin(spec_path=spec_file, strict_mode=False)
        
        # "weather_info" should match "weather" capability
        tool_call = {
            "name": "weather_info",
            "arguments": {"city": "London"}
        }
        
        result = plugin.pre_tool_call(tool_call)
        assert result == tool_call
    
    def test_get_capabilities_summary(self, spec_file):
        """Test capabilities summary method."""
        plugin = GuardrailPlugin(spec_path=spec_file, strict_mode=False)
        
        summary = plugin.get_capabilities_summary()
        
        assert summary["count"] == 2
        assert len(summary["capabilities"]) == 2
        assert "weather" in str(summary["capabilities"])
        assert summary["violations_count"] == 0
    
    def test_custom_fallback_message(self, spec_file):
        """Test custom fallback message."""
        custom_message = "Custom rejection message"
        plugin = GuardrailPlugin(
            spec_path=spec_file,
            strict_mode=False,
            fallback_message=custom_message
        )
        
        tool_call = {"name": "forbidden_tool", "arguments": {}}
        
        with pytest.raises(RuntimeError, match=custom_message):
            plugin.pre_tool_call(tool_call)
    
    def test_no_capabilities_in_spec_raises_strict(self, tmp_path):
        """Test empty capabilities raises in strict mode."""
        spec = {
            "apiVersion": "mas/v1",
            "kind": "Agent",
            "metadata": {"name": "empty-agent"},
            "spec": {}  # No capabilities
        }
        
        spec_file = tmp_path / "empty.yaml"
        with open(spec_file, 'w') as f:
            yaml.dump(spec, f)
        
        with pytest.raises(RuntimeError, match="Failed to load spec"):
            GuardrailPlugin(spec_path=spec_file, strict_mode=True)
    
    def test_description_keyword_matching(self, spec_file):
        """Test matching against capability description keywords."""
        plugin = GuardrailPlugin(spec_path=spec_file, strict_mode=False)
        
        # "calculate" should match "calculator" capability name
        tool_call = {
            "name": "calculate_sum",
            "arguments": {"op": "add"}
        }
        
        result = plugin.pre_tool_call(tool_call)
        assert result == tool_call


class TestLLMJudge:
    """Test LLM-as-Judge integration (requires OpenAI API key)."""
    
    @pytest.fixture
    def spec_file(self, test_spec):
        """Create temporary agent spec file for LLM tests."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
            yaml.dump(test_spec, f)
            yield f.name
        # Cleanup
        Path(f.name).unlink(missing_ok=True)
    
    @pytest.fixture
    def test_spec(self):
        """Create test agent spec for LLM tests."""
        return {
            "apiVersion": "mas/v1",
            "kind": "Agent",
            "metadata": {"name": "test-agent", "version": "1.0.0"},
            "spec": {
                "capabilities": [
                    {"name": "weather", "description": "Get current weather for a location"},
                    {"name": "calculator", "description": "Perform basic arithmetic operations"}
                ]
            }
        }
    
    def test_llm_judge_integration(self, spec_file):
        """Test LLM judge wraps OpenAI calls (mocked — no live API key required)."""
        import json
        from unittest.mock import MagicMock

        from mas.library.standard.plugins.governance.guardrail import LLMJudge

        judge = LLMJudge(api_key="test-key")

        # Mock the underlying OpenAI completion — no network call
        mock_msg = MagicMock()
        mock_msg.content = json.dumps({"in_scope": True, "reasoning": "weather capability match"})
        mock_choice = MagicMock()
        mock_choice.message = mock_msg
        mock_resp = MagicMock()
        mock_resp.choices = [mock_choice]
        judge.client.chat.completions.create = MagicMock(return_value=mock_resp)

        plugin = GuardrailPlugin(spec_path=spec_file, llm_judge=judge, strict_mode=False)
        tool_call = {"name": "get_weather", "arguments": {"location": "Paris"}}
        result = plugin.pre_tool_call(tool_call)
        assert result == tool_call
        judge.client.chat.completions.create.assert_called_once()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
