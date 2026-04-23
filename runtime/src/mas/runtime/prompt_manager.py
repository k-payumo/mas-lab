"""Prompt Manager - Template management and rendering.

Inspired by aether-agents prompt system. Uses Jinja2 for flexible,
maintainable prompt templates with variable substitution and logic.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, Optional

try:
    from jinja2 import (
        Environment,
        FileSystemLoader,
        Template,
        TemplateNotFound,
        select_autoescape,
    )
    JINJA2_AVAILABLE = True
except ImportError:
    JINJA2_AVAILABLE = False

from mas.library.standard.plugins.core_plugins import BasePlugin

logger = logging.getLogger(__name__)


# Lightweight built-in templates kept for library compatibility.
# Runtime manifests and prompt bundles remain the preferred production path,
# but these defaults provide a stable API for examples, tests, and small tools.
COMMON_TEMPLATES: Dict[str, str] = {
    "system_with_tools": """
You are a {{ role }}.

Instructions:
{{ instructions }}

Available tools:
{% for tool in tools %}
- {{ tool.name }}: {{ tool.description }}
{% endfor %}
""".strip(),
    "cot_reasoning": """
Question: {{ question }}

Examples:
{% for example in examples %}
- Q: {{ example.question }}
  A: {{ example.answer }}
{% endfor %}

Reason step by step before answering.
""".strip(),
    "react_prompt": """
Task: {{ task }}

Tools:
{% for tool in tools %}
- {{ tool.name }}: {{ tool.description }}
{% endfor %}

Use the format:
Thought: describe your reasoning
Action: choose a tool or final answer
Observation: record the result of the action
""".strip(),
}


class PromptManager:
    """Manages prompt templates with Jinja2 rendering."""
    
    def __init__(
        self,
        template_dir: Optional[Path] = None,
        auto_reload: bool = True,
    ):
        """Initialize prompt manager.
        
        Args:
            template_dir: Directory containing .j2 template files
            auto_reload: Whether to reload templates on file changes
        """
        if not JINJA2_AVAILABLE:
            raise ImportError(
                "Jinja2 is required for PromptManager. Install with: pip install jinja2"
            )
        
        self.template_dir = Path(template_dir) if template_dir else None
        self._inline_templates: Dict[str, Template] = {}
        
        # Initialize Jinja2 environment
        if self.template_dir:
            self.env = Environment(
                loader=FileSystemLoader(str(self.template_dir)),
                autoescape=select_autoescape(),
                auto_reload=auto_reload,
                trim_blocks=True,
                lstrip_blocks=True,
            )
            logger.debug("Initialized prompt manager with template dir: %s", self.template_dir)
        else:
            self.env = Environment(
                autoescape=select_autoescape(),
                trim_blocks=True,
                lstrip_blocks=True,
            )
            logger.debug("Initialized prompt manager (inline templates only)")
    
    def register_template(self, name: str, template_str: str) -> None:
        """Register an inline template.
        
        Args:
            name: Template identifier
            template_str: Jinja2 template string
        """
        self._inline_templates[name] = self.env.from_string(template_str)
        logger.debug("Registered inline template: %s", name)
    
    def render(self, template_name: str, **context: Any) -> str:
        """Render a template with given context.
        
        Args:
            template_name: Name of template (file or inline)
            **context: Template variables
        
        Returns:
            Rendered prompt string
        
        Raises:
            TemplateNotFound: If template doesn't exist
        """
        # Try inline templates first
        if template_name in self._inline_templates:
            template = self._inline_templates[template_name]
            result = template.render(**context)
            logger.debug("Rendered inline template: %s (%s chars)", template_name, len(result))
            return result
        
        # Try file-based templates
        if self.template_dir:
            try:
                template = self.env.get_template(template_name)
                result = template.render(**context)
                logger.debug(
                    "Rendered file template: %s (%s chars)", template_name, len(result)
                )
                return result
            except TemplateNotFound:
                pass
        
        raise TemplateNotFound(
            f"Template '{template_name}' not found. "
            f"Available inline: {list(self._inline_templates.keys())}"
        )
    
    def render_string(self, template_str: str, **context: Any) -> str:
        """Render a template string directly (no registration).
        
        Args:
            template_str: Jinja2 template string
            **context: Template variables
        
        Returns:
            Rendered prompt string
        """
        template = self.env.from_string(template_str)
        return template.render(**context)
    
    def list_templates(self) -> Dict[str, str]:
        """List all available templates.
        
        Returns:
            Dict mapping template names to their source (file/inline)
        """
        templates = {name: "inline" for name in self._inline_templates}
        
        if self.template_dir:
            try:
                for name in self.env.list_templates():
                    templates[name] = "file"
            except Exception as e:
                logger.warning("Failed to list file templates: %s", e)
        
        return templates
    
    def clear_inline_templates(self) -> None:
        """Clear all registered inline templates."""
        self._inline_templates.clear()
        logger.debug("Cleared all inline templates")


class PromptManagerPlugin(BasePlugin):
    """Plugin that adds prompt template management to an agent.
    
    Features:
    - Jinja2 template rendering
    - File-based and inline templates
    - Auto-reload on file changes
    - Template discovery and listing
    
    Example:
        >>> plugin = PromptManagerPlugin(template_dir="prompts/")
        >>> plugin.register_template(
        ...     "greeting",
        ...     "Hello {{ name }}! You are a {{ role }}."
        ... )
        >>> prompt = plugin.render("greeting", name="Alice", role="researcher")
        >>> # Or from file: plugin.render("system_prompt.j2", domain="medicine")
    """
    
    def __init__(
        self,
        template_dir: Optional[Path] = None,
        auto_reload: bool = True,
    ):
        """Initialize prompt manager plugin.
        
        Args:
            template_dir: Directory with .j2 template files
            auto_reload: Whether to reload templates on file changes
        """
        if not JINJA2_AVAILABLE:
            logger.warning(
                "Jinja2 not available. Install with: pip install jinja2"
            )
            self.manager = None
        else:
            self.manager = PromptManager(
                template_dir=template_dir,
                auto_reload=auto_reload,
            )
    
    def register_template(self, name: str, template_str: str) -> None:
        """Register an inline template."""
        if not self.manager:
            raise RuntimeError("Jinja2 not available")
        self.manager.register_template(name, template_str)
    
    def render(self, template_name: str, **context: Any) -> str:
        """Render a template with context variables."""
        if not self.manager:
            raise RuntimeError("Jinja2 not available")
        return self.manager.render(template_name, **context)
    
    def render_string(self, template_str: str, **context: Any) -> str:
        """Render a template string directly."""
        if not self.manager:
            raise RuntimeError("Jinja2 not available")
        return self.manager.render_string(template_str, **context)
    
    def list_templates(self) -> Dict[str, str]:
        """List all available templates."""
        if not self.manager:
            return {}
        return self.manager.list_templates()
    
    def clear_inline_templates(self) -> None:
        """Clear all inline templates."""
        if self.manager:
            self.manager.clear_inline_templates()


def create_prompt_manager_with_defaults(
    template_dir: Optional[Path] = None,
    auto_reload: bool = True,
) -> PromptManager:
    """Create a PromptManager preloaded with the built-in compatibility templates."""
    manager = PromptManager(template_dir=template_dir, auto_reload=auto_reload)
    for name, template in COMMON_TEMPLATES.items():
        manager.register_template(name, template)
    return manager


# Note: production agents should prefer manifest-driven instructions and prompt
# bundles. The compatibility templates above exist to preserve a stable library
# surface for examples, tests, and lightweight Jinja2-based integrations.
