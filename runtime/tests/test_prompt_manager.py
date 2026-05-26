"""Tests for PromptManagerPlugin."""

import sys
from pathlib import Path

import pytest

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from mas.runtime.prompt_manager import (
    COMMON_TEMPLATES,
    PromptManager,
    PromptManagerPlugin,
    create_prompt_manager_with_defaults,
)

# Check if Jinja2 is available
try:
    import jinja2
    JINJA2_AVAILABLE = True
except ImportError:
    JINJA2_AVAILABLE = False


@pytest.mark.skipif(not JINJA2_AVAILABLE, reason="Jinja2 not installed")
class TestPromptManager:
    """Test PromptManager class."""
    
    def test_manager_creation_no_dir(self):
        """Test creating manager without template directory."""
        manager = PromptManager()
        assert manager.template_dir is None
        assert len(manager._inline_templates) == 0
    
    def test_register_template(self):
        """Test registering an inline template."""
        manager = PromptManager()
        
        manager.register_template("greeting", "Hello {{ name }}!")
        
        assert "greeting" in manager._inline_templates
    
    def test_render_inline_template(self):
        """Test rendering an inline template."""
        manager = PromptManager()
        manager.register_template("greeting", "Hello {{ name }}!")
        
        result = manager.render("greeting", name="Alice")
        
        assert result == "Hello Alice!"
    
    def test_render_with_logic(self):
        """Test rendering template with Jinja2 logic."""
        manager = PromptManager()
        
        template = """
        {% if excited %}
        Hello {{ name }}!!!
        {% else %}
        Hello {{ name }}.
        {% endif %}
        """
        
        manager.register_template("conditional", template)
        
        result1 = manager.render("conditional", name="Bob", excited=True)
        result2 = manager.render("conditional", name="Bob", excited=False)
        
        assert "!!!" in result1
        assert "!!!" not in result2
    
    def test_render_with_loop(self):
        """Test rendering template with loop."""
        manager = PromptManager()
        
        template = """
        Tools:
        {% for tool in tools %}
        - {{ tool.name }}: {{ tool.description }}
        {% endfor %}
        """
        
        manager.register_template("tools_list", template)
        
        tools = [
            {"name": "search", "description": "Search the web"},
            {"name": "calculate", "description": "Do math"},
        ]
        
        result = manager.render("tools_list", tools=tools)
        
        assert "search: Search the web" in result
        assert "calculate: Do math" in result
    
    def test_render_string(self):
        """Test rendering a template string directly."""
        manager = PromptManager()
        
        result = manager.render_string(
            "Hello {{ name }}!",
            name="Charlie",
        )
        
        assert result == "Hello Charlie!"
    
    def test_list_templates(self):
        """Test listing templates."""
        manager = PromptManager()
        
        manager.register_template("t1", "Template 1")
        manager.register_template("t2", "Template 2")
        
        templates = manager.list_templates()
        
        assert "t1" in templates
        assert "t2" in templates
        assert templates["t1"] == "inline"
        assert templates["t2"] == "inline"
    
    def test_clear_inline_templates(self):
        """Test clearing inline templates."""
        manager = PromptManager()
        
        manager.register_template("t1", "Template 1")
        manager.register_template("t2", "Template 2")
        
        manager.clear_inline_templates()
        
        assert len(manager._inline_templates) == 0
    
    def test_template_not_found(self):
        """Test rendering nonexistent template."""
        manager = PromptManager()
        
        with pytest.raises(Exception):  # TemplateNotFound
            manager.render("nonexistent")
    
    def test_whitespace_control(self):
        """Test that trim_blocks and lstrip_blocks work."""
        manager = PromptManager()
        
        template = """
        {% for i in range(3) %}
        Line {{ i }}
        {% endfor %}
        """
        
        manager.register_template("whitespace", template)
        
        result = manager.render("whitespace")
        
        # Should not have excessive blank lines
        assert "\n\n\n" not in result


@pytest.mark.skipif(not JINJA2_AVAILABLE, reason="Jinja2 not installed")
class TestPromptManagerPlugin:
    """Test PromptManagerPlugin."""
    
    def test_plugin_creation(self):
        """Test creating prompt manager plugin."""
        plugin = PromptManagerPlugin()
        
        assert plugin.manager is not None
    
    def test_register_template(self):
        """Test registering template via plugin."""
        plugin = PromptManagerPlugin()
        
        plugin.register_template("test", "Hello {{ name }}")
        
        result = plugin.render("test", name="Dave")
        assert result == "Hello Dave"
    
    def test_render(self):
        """Test rendering template."""
        plugin = PromptManagerPlugin()
        plugin.register_template("greet", "Hi {{ name }}!")
        
        result = plugin.render("greet", name="Eve")
        
        assert result == "Hi Eve!"
    
    def test_render_string(self):
        """Test rendering string directly."""
        plugin = PromptManagerPlugin()
        
        result = plugin.render_string("{{ x }} + {{ y }}", x=5, y=3)
        
        assert "5 + 3" in result
    
    def test_list_templates(self):
        """Test listing templates."""
        plugin = PromptManagerPlugin()
        plugin.register_template("t1", "Template 1")
        
        templates = plugin.list_templates()
        
        assert "t1" in templates
    
    def test_clear_inline_templates(self):
        """Test clearing templates."""
        plugin = PromptManagerPlugin()
        plugin.register_template("t1", "Template 1")
        
        plugin.clear_inline_templates()
        
        templates = plugin.list_templates()
        assert len(templates) == 0


@pytest.mark.skipif(not JINJA2_AVAILABLE, reason="Jinja2 not installed")
class TestCommonTemplates:
    """Test common built-in templates."""
    
    def test_system_with_tools_template(self):
        """Test system_with_tools common template."""
        manager = PromptManager()
        manager.register_template(
            "system_with_tools",
            COMMON_TEMPLATES["system_with_tools"],
        )
        
        result = manager.render(
            "system_with_tools",
            role="helpful assistant",
            instructions="Be concise and accurate",
            tools=[
                {"name": "search", "description": "Search the web"},
                {"name": "calc", "description": "Do math"},
            ],
        )
        
        assert "helpful assistant" in result
        assert "Be concise and accurate" in result
        assert "search: Search the web" in result
        assert "calc: Do math" in result
    
    def test_cot_reasoning_template(self):
        """Test chain-of-thought reasoning template."""
        manager = PromptManager()
        manager.register_template("cot", COMMON_TEMPLATES["cot_reasoning"])
        
        result = manager.render(
            "cot",
            question="What is 2+2?",
            examples=[
                {"question": "1+1?", "answer": "2"},
            ],
        )
        
        assert "What is 2+2?" in result
        assert "1+1?" in result
    
    def test_react_prompt_template(self):
        """Test ReAct prompt template."""
        manager = PromptManager()
        manager.register_template("react", COMMON_TEMPLATES["react_prompt"])
        
        result = manager.render(
            "react",
            tools=[{"name": "search", "description": "Search"}],
            task="Find information about AI",
        )
        
        assert "Find information about AI" in result
        assert "Thought:" in result
        assert "Action:" in result
        assert "Observation:" in result


@pytest.mark.skipif(not JINJA2_AVAILABLE, reason="Jinja2 not installed")
class TestPromptManagerWithDefaults:
    """Test creating manager with default templates."""
    
    def test_create_with_defaults(self):
        """Test creating prompt manager with defaults."""
        manager = create_prompt_manager_with_defaults()
        
        templates = manager.list_templates()
        
        assert "system_with_tools" in templates
        assert "cot_reasoning" in templates
        assert "react_prompt" in templates
    
    def test_render_default_template(self):
        """Test rendering a default template."""
        manager = create_prompt_manager_with_defaults()
        
        result = manager.render(
            "system_with_tools",
            role="assistant",
            instructions="Help the user",
            tools=[],
        )
        
        assert "assistant" in result


class TestPromptManagerWithoutJinja2:
    """Test plugin behavior when Jinja2 is not available."""

    def test_plugin_creation_without_jinja2(self):
        """PromptManager raises ImportError with a helpful message when Jinja2 is absent."""
        import mas.runtime.prompt_manager as pm_mod

        original = pm_mod.JINJA2_AVAILABLE
        try:
            pm_mod.JINJA2_AVAILABLE = False
            with pytest.raises(ImportError, match="Jinja2 is required"):
                pm_mod.PromptManager()
        finally:
            pm_mod.JINJA2_AVAILABLE = original


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
