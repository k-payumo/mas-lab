from mas.runtime.core.base_agent import BaseAgent
from mas.runtime.core.hooks import STANDARD_HOOKS


def test_base_agent_exposes_canonical_runtime_operations():
    expected = {
        "llm_call",
        "tool_call",
        "memory_read",
        "memory_write",
        "send_message",
    }

    assert expected.issubset(set(dir(BaseAgent)))


def test_standard_hooks_cover_the_five_chokepoint_families():
    expected = {
        "pre_execution",
        "post_execution",
        "pre_context_assembly",
        "post_context_assembly",
        "pre_llm_call",
        "post_llm_call",
        "pre_tool_call",
        "post_tool_call",
        "pre_agent_communication",
        "post_agent_communication",
        "pre_memory_read",
        "post_memory_read",
        "pre_agent_state_update",
        "post_agent_state_update",
    }

    assert expected.issubset(set(STANDARD_HOOKS))


def test_chokepoint_hooks_remain_blocking_where_closure_requires_it():
    assert STANDARD_HOOKS["pre_execution"].is_blocking is True
    assert STANDARD_HOOKS["pre_context_assembly"].is_blocking is True
    assert STANDARD_HOOKS["pre_llm_call"].is_blocking is True
    assert STANDARD_HOOKS["pre_tool_call"].is_blocking is True
    assert STANDARD_HOOKS["pre_memory_read"].is_blocking is True
    assert STANDARD_HOOKS["pre_agent_communication"].is_blocking is True
    assert STANDARD_HOOKS["pre_agent_state_update"].is_blocking is True


def test_chokepoint_hooks_allow_modification_only_on_transform_surfaces():
    assert STANDARD_HOOKS["pre_context_assembly"].allows_modification is True
    assert STANDARD_HOOKS["pre_llm_call"].allows_modification is True
    assert STANDARD_HOOKS["post_llm_call"].allows_modification is True
    assert STANDARD_HOOKS["post_tool_call"].allows_modification is True
    assert STANDARD_HOOKS["pre_memory_read"].allows_modification is True
    assert STANDARD_HOOKS["post_memory_read"].allows_modification is True
