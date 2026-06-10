"""manifest_to_machines.py — Populate Machines from Manifest/Config

This module converts agent configuration (from YAML manifest, dict, or OASF spec)
into a Dict[str, MealyMachine] ready for product composition.

This is the KEY simplification: manifest → machines → product → done.
No manual subsystem wiring, no hook registration, no initialization spaghetti.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from mas.runtime.core.mealy_machine import MealyMachine

# Import machine factories
from mas.runtime.contracts.observability_machine import create_observability_machine
from mas.runtime.contracts.transformation_machine import create_transformation_machine

logger = logging.getLogger(__name__)


def create_machines_from_config(config: Dict[str, Any]) -> Dict[str, MealyMachine]:
    """Create Mealy machines from configuration dict.
    
    This is the ONLY place where config → runtime mapping happens.
    Each enabled dimension creates exactly one machine (or multiple for
    multi-instance dimensions like governance/observability).
    
    Config Schema:
      {
        "agent_id": "my-agent",
        
        # Infrastructure
        "enable_transport": True,
        "transport_protocol": "http",
        "enable_session": True,
        "session_checkpointing": False,
        "enable_observability": True,  # Always true (mandatory)
        
        # Capability
        "enable_context": True,
        "context_strategy": "rag-first",
        "enable_tool": True,
        "enable_model": True,
        "model_streaming": False,
        "enable_memory": True,
        "memory_backend": "vector",
        
        # Orchestration
        "enable_dp": True,
        "dp_pattern": "ReAct",
        "enable_coordination": False,
        "coordination_topology": "supervised",
        
        # Governance (multi-instance)
        "governance_layers": ["auth", "audit"],  # Creates governance_auth, governance_audit
        
        # Legacy
        "enable_transformation": True,  # To be merged with context
      }
    
    Args:
        config: Configuration dict with enable flags and parameters
    
    Returns:
        Dict mapping machine_id → MealyMachine instance
        
    Example:
        config = {
            "agent_id": "test-agent",
            "enable_context": True,
            "context_strategy": "rag-first",
            "enable_tool": True,
            "enable_model": True,
            "enable_dp": True,
            "dp_pattern": "ReAct",
        }
        
        machines = create_machines_from_config(config)
        # → {
        #     "observability": ObservabilityMachine(),
        #     "context": ContextMachine(strategy="rag-first"),
        #     "tool": ToolMachine(),
        #     "model": ModelMachine(streaming=False),
        #     "dp": DPMachine(pattern="ReAct"),
        #   }
    """
    machines = {}
    
    # === Infrastructure (always present or optional) ===
    
    # Observability: MANDATORY (fail-open contract)
    machines["observability"] = create_observability_machine()
    
    # Transport: optional
    if config.get("enable_transport", False):
        from mas.runtime.contracts.transport_machine import create_transport_machine
        machines["transport"] = create_transport_machine(
            protocol=config.get("transport_protocol", "http")
        )
    
    # Session: optional
    if config.get("enable_session", False):
        from mas.runtime.contracts.session_machine import create_session_machine
        machines["session"] = create_session_machine(
            checkpointing=config.get("session_checkpointing", False)
        )
    
    # === Capability (all optional) ===
    
    # Context: prompt assembly + provenance
    if config.get("enable_context", False):
        from mas.runtime.contracts.context_machine import create_context_machine
        machines["context"] = create_context_machine(
            strategy=config.get("context_strategy", "standard")
        )
    
    # Tool: external function calls
    if config.get("enable_tool", False):
        from mas.runtime.contracts.tool_machine import create_tool_machine
        machines["tool"] = create_tool_machine()
    
    # Model: LLM inference
    if config.get("enable_model", False):
        from mas.runtime.contracts.model_machine import create_model_machine
        machines["model"] = create_model_machine(
            streaming=config.get("model_streaming", False)
        )
    
    # Memory: persistent read/write/query
    if config.get("enable_memory", False):
        from mas.runtime.contracts.memory_machine import create_memory_machine
        machines["memory"] = create_memory_machine(
            backend=config.get("memory_backend", "vector")
        )
    
    # === Orchestration (optional) ===
    
    # DP: intra-agent reasoning (ReAct, CoT, etc.)
    if config.get("enable_dp", False):
        from mas.runtime.contracts.dp_machine import create_dp_machine
        machines["dp"] = create_dp_machine(
            pattern=config.get("dp_pattern", "ReAct")
        )
    
    # Coordination: inter-agent dispatch
    if config.get("enable_coordination", False):
        from mas.runtime.contracts.coordination_machine import create_coordination_machine
        machines["coordination"] = create_coordination_machine(
            topology=config.get("coordination_topology", "supervised")
        )
    
    # === Governance (multi-instance) ===
    
    # Governance layers: auth, audit, compliance, etc.
    # Each layer gets its own machine: governance_auth, governance_audit, etc.
    governance_layers = config.get("governance_layers", [])
    if governance_layers:
        # Note: Governance machine is a proprietary extension, not in this repo
        # When proprietary extensions are available, uncomment:
        # from mas.runtime.contracts.governance_machine import create_governance_machine
        # for layer in governance_layers:
        #     machines[f"governance_{layer}"] = create_governance_machine(layer=layer)
        logger.warning(
            f"Governance layers requested ({governance_layers}) but governance_machine "
            f"is a proprietary extension (not available in this open-source repository)"
        )
    
    # === Legacy (to be deprecated) ===
    
    # Transformation: prompt injection (to be merged with context_machine)
    if config.get("enable_transformation", True):
        machines["transformation"] = create_transformation_machine()
    
    logger.info(
        f"Created {len(machines)} machines from config: {list(machines.keys())}"
    )
    
    return machines


def create_machines_from_manifest(manifest: Any) -> Dict[str, MealyMachine]:
    """Create machines from AgentManifest object.
    
    This converts the manifest structure into the config dict format,
    then delegates to create_machines_from_config().
    
    Args:
        manifest: AgentManifest object (from manifest/agent_manifest.py)
    
    Returns:
        Dict mapping machine_id → MealyMachine instance
    """
    # Extract configuration from manifest
    config = {
        "agent_id": manifest.agent_id,
        
        # Infrastructure
        "enable_observability": True,  # Always enabled
        
        # Capability
        "enable_context": manifest.context_manager_spec is not None,
        "context_strategy": _extract_context_strategy(manifest),
        "enable_tool": bool(manifest.tools_ref or manifest.skills),
        "enable_model": manifest.llm_model is not None,
        "model_streaming": False,  # Default, could be in manifest extension
        
        # Orchestration
        "enable_dp": True,  # Infer from pattern_framework
        "dp_pattern": _map_pattern_framework(manifest.pattern_framework),
        
        # Legacy
        "enable_transformation": True,  # Always enabled for now
    }
    
    return create_machines_from_config(config)


def _extract_context_strategy(manifest: Any) -> str:
    """Extract context strategy from manifest.context_manager_spec."""
    if not manifest.context_manager_spec:
        return "standard"
    
    # Parse context_manager_spec to determine strategy
    # Example: {"type": "rag", ...} → "rag-first"
    cm_type = manifest.context_manager_spec.get("type", "standard")
    if cm_type == "rag":
        return "rag-first"
    return "standard"


def _map_pattern_framework(pattern_framework: str) -> str:
    """Map manifest pattern_framework to DP machine pattern.
    
    Manifest patterns: orchestrator, planner, critic, react, etc.
    DP patterns: ReAct, CoT, Accumulator, PlanExecute
    """
    mapping = {
        "react": "ReAct",
        "planner": "PlanExecute",
        "critic": "CoT",
        "orchestrator": "ReAct",  # Default fallback
    }
    return mapping.get(pattern_framework.lower(), "ReAct")


# Example usage
if __name__ == "__main__":
    # Test config-based creation
    config = {
        "agent_id": "test-agent",
        "enable_context": True,
        "context_strategy": "rag-first",
        "enable_tool": True,
        "enable_model": True,
        "model_streaming": False,
        "enable_dp": True,
        "dp_pattern": "ReAct",
        "governance_layers": ["auth", "audit"],
    }
    
    machines = create_machines_from_config(config)
    print(f"Created {len(machines)} machines: {list(machines.keys())}")
