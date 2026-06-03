"""
Agent Runtime - Contract-Driven Composition for LLM Agents.

Implements five core contracts (Message, Tool, State, Control, Recorder) for
portable, governable, and observable LLM agents across multiple frameworks.

Plugin implementations live in library packages (mas-library-standard, etc.).
Import them directly:  ``from mas.library.standard.plugins.skills.plugin import SkillPlugin``
"""

from pkgutil import extend_path

__path__ = extend_path(__path__, __name__)

# Version — keep in sync with pyproject.toml
__version__ = "0.2.0"

# ── Core exports (runtime internals only — no library imports) ────────────
from mas.runtime.core import (
    AgentState,
    Input,
    MealyMachine,
    Output,
    PluginEntry,
    PluginRegistry,
    create_standard_agent_machine,
)


# Deferred to break circular import: core_plugins → mas.runtime.contracts →
# mas.runtime.__init__ → prompt_manager → core_plugins.
# Access via mas.runtime.PromptManagerPlugin / mas.runtime.PromptManager.
def __getattr__(name):
    if name in ("PromptManagerPlugin", "PromptManager"):
        from mas.runtime.prompt_manager import PromptManager, PromptManagerPlugin  # noqa: F811
        globals()["PromptManagerPlugin"] = PromptManagerPlugin
        globals()["PromptManager"] = PromptManager
        return globals()[name]
    raise AttributeError(f"module 'mas.runtime' has no attribute {name!r}")

from mas.runtime.contracts.cm_factory import CMFactory

# Factories (canonical location: contracts/)
from mas.runtime.contracts.dp_factory import DPFactory
from mas.runtime.logging_setup import log_progress, setup_logging
from mas.runtime.progress import ProgressEvent
from mas.runtime.run_artifact import RunArtifact, make_events_artifact, make_stats_artifact
from mas.runtime.stats_registry import LLMAccessContract, StatsContract, StatsRegistry
from mas.runtime.structured_logging import AsyncFields, Fields, LoggingFilter

__all__ = [
    "PluginRegistry", "PluginEntry",
    "MealyMachine", "AgentState", "Input", "Output", "create_standard_agent_machine",
    "PromptManagerPlugin", "PromptManager",
    "setup_logging", "log_progress",
    "Fields", "AsyncFields", "LoggingFilter",
    "ProgressEvent",
    "DPFactory", "CMFactory",
    "StatsRegistry", "StatsContract", "LLMAccessContract",
    "RunArtifact", "make_events_artifact", "make_stats_artifact",
]

