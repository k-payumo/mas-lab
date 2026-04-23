
import pytest
import os
import shutil
import json
from dataclasses import dataclass
from unittest.mock import MagicMock
from mas.runtime.plugins.checkpoint import CheckpointPlugin
from mas.runtime.core.plugin_registry import PluginRegistry

@dataclass
class MockState:
    run_id: str
    step_index: int
    history: list = None
    variables: dict = None

class MockRuntime:
    def __init__(self, plugins=None, temp_dir="checkpoints"):
        self.registry = PluginRegistry(self)
        if plugins:
            for p in plugins:
                self.registry.register_plugin(p)
        self.plugin = plugins[0] if plugins else None
        self.temp_dir = temp_dir

    def run_step(self, step):
        state = MockState(run_id="test_run", step_index=step, history=[], variables={})
        context = {"state": state, "step": step, "agent_id": "test_agent"}
        
        # Simulate LLM call
        data = {"content": "Response content"}
        
        # Post-hook should trigger save
        self.registry.execute_hooks("post_llm_call", data, **context)

def test_checkpoint_save_and_load():
    temp_dir = "test_checkpoints"
    if os.path.exists(temp_dir):
        shutil.rmtree(temp_dir)
        
    plugin = CheckpointPlugin(checkpoint_dir=temp_dir, interval_steps=1)
    runtime = MockRuntime([plugin], temp_dir=temp_dir)
    
    # Run step 0
    runtime.run_step(0)
    
    # Verify file exists
    assert os.path.exists(f"{temp_dir}/test_run_step_0.json")
    
    # Run step 1
    runtime.run_step(1)
    
    # Verify file exists
    assert os.path.exists(f"{temp_dir}/test_run_step_1.json")
    
    # Load back
    loaded = plugin.load_latest_checkpoint("test_run")
    assert loaded is not None
    # New format: state is nested under "agent_state"
    agent_state = loaded.get("agent_state", loaded)
    assert agent_state["step_index"] == 1
    assert agent_state["run_id"] == "test_run"
    
    # Cleanup
    shutil.rmtree(temp_dir)

def test_checkpoint_interval():
    temp_dir = "test_checkpoints_intervals"
    if os.path.exists(temp_dir):
        shutil.rmtree(temp_dir)
        
    # Save every 2 steps
    plugin = CheckpointPlugin(checkpoint_dir=temp_dir, interval_steps=2)
    runtime = MockRuntime([plugin], temp_dir=temp_dir)
    
    # Step 0 (0 % 2 == 0) -> Save
    runtime.run_step(0)
    assert os.path.exists(f"{temp_dir}/test_run_step_0.json")
    
    # Step 1 (1 % 2 != 0) -> Skip
    runtime.run_step(1)
    assert not os.path.exists(f"{temp_dir}/test_run_step_1.json")
    
    # Step 2 -> Save
    runtime.run_step(2)
    assert os.path.exists(f"{temp_dir}/test_run_step_2.json")
    
    # Cleanup
    shutil.rmtree(temp_dir)
