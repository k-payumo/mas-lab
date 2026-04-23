"""
Plugin-Aware Logger - Captures full runtime traces to local storage.

Designed for 'mas-lab' benchmarks and evals.
Captures:
- Prompts & Completion
- Tool Calls & Results
- Skill Usage (Procedural Memory Hits)
- State Transitions
- Agent Metadata
"""

import json
import time
from pathlib import Path
from typing import Any, Dict

from .core_plugins import BasePlugin

def _log_event(run_id: str, output_dir: Path, agent_id: str, event_type: str, payload: Dict[str, Any]):
    """Helper to write log line."""
    log_file = output_dir / f"run_{run_id}.jsonl"
    event = {
        "timestamp": time.time(),
        "run_id": run_id,
        "agent_id": agent_id,
        "event_type": event_type,
        "payload": payload,
    }
    with open(log_file, "a", encoding="utf-8") as f:
        f.write(json.dumps(event) + "\n")

class BenchmarkLoggerPlugin(BasePlugin):
    """
    Logs comprehensive agent execution data for benchmarking.
    
    Format: JSONL
    Schema: Claris-compatible event structure (Action/Observation/Thought).
    """

    def __init__(self, run_id: str, output_dir: str = "logs/benchmark"):
        self.run_id = run_id
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        # Initialize file
        log_file = self.output_dir / f"run_{self.run_id}.jsonl"
        with open(log_file, "a", encoding="utf-8") as f:
            pass # Create empty if not exists

    def on_llm_start(self, agent: Any, prompt: str, **kwargs):
        agent_id = getattr(agent, "agent_id", "unknown")
        _log_event(self.run_id, self.output_dir, agent_id, "llm_start", {"prompt": prompt, "config": kwargs})

    def on_llm_end(self, agent: Any, response: str, **kwargs):
        agent_id = getattr(agent, "agent_id", "unknown")
        _log_event(self.run_id, self.output_dir, agent_id, "llm_end", {"response": response, "usage": kwargs.get("usage")})

    def on_tool_start(self, agent: Any, tool_name: str, args: Dict[str, Any], **kwargs):
        agent_id = getattr(agent, "agent_id", "unknown")
        _log_event(self.run_id, self.output_dir, agent_id, "tool_start", {"tool": tool_name, "args": args})

    def on_tool_end(self, agent: Any, tool_name: str, result: str | Dict, **kwargs):
        agent_id = getattr(agent, "agent_id", "unknown")
        _log_event(self.run_id, self.output_dir, agent_id, "tool_end", {"tool": tool_name, "result": result})

    def attach_agent(self, agent: Any):
        super().attach_agent(agent)
        # Log metadata immediately on attach
        try:
            meta = {
                "agent_card": getattr(agent, "agent_card", None),
                "oasf_spec": getattr(agent, "oasf_spec", None),
            }
            if hasattr(agent, "plugins") and hasattr(agent.plugins, "plugins"):
                meta["plugins"]= [p.__class__.__name__ for p in agent.plugins.plugins]
                
            agent_id = getattr(agent, "agent_id", "unknown")
            _log_event(self.run_id, self.output_dir, agent_id, "attach", {"meta": meta})
        except Exception:
            pass # Be resilient to missing attributes during attach

