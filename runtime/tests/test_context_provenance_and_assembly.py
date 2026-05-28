from mas.library.standard.plugins.context.assembler import ContextAssemblerPlugin
from mas.library.standard.plugins.observability.native.plugin import NativeObservabilityPlugin as ObservabilityPlugin
from mas.runtime.contracts.context_contract import ContextContract, ContextPart, ContextPlacement
from mas.runtime.core.base_agent import BaseAgent
from mas.runtime.core.plugin_registry import PluginRegistry


class _Recorder:
    def __init__(self):
        self.events = []

    def emit(self, event):
        self.events.append(event)


class _Agent(BaseAgent):
    def __init__(self):
        super().__init__(agent_id="ctx-agent")


class _Provider(ContextContract):
    def collect_context(self, request=None):
        return [
            ContextPart(
                content="remember this",
                placement=ContextPlacement.SYSTEM_MEMORY,
                source="memory:episodic",
                role="memory",
                section_id="memory/item-1",
                provenance={
                    "mechanism": "rag",
                    "trigger": "dp_intent",
                    "actor": "dp",
                    "source_type": "memory",
                },
            )
        ]


class _ContextGate:
    def on_pre_context_assembly(self, data, **context):
        parts = list(data["parts"])
        parts.append(
            ContextPart.system(
                content="policy header",
                source="policy",
                placement=ContextPlacement.SYSTEM_HEADER,
                priority=0,
                role="instruction",
                section_id="policy/header",
                provenance={
                    "mechanism": "inject",
                    "trigger": "policy",
                    "actor": "policy",
                    "source_type": "policy",
                },
            )
        )
        data["parts"] = parts
        return data


def test_context_part_serializes_provenance_dimensions():
    # Stochastic path: LLM called memory_search() at runtime → mechanism="tool_call"
    part = ContextPart.memory(
        content="fact",
        section_id="memory/f1",
        provenance={
            "mechanism": "tool_call",
            "trigger": "llm_tool_call",
            "actor": "llm",
        },
    )

    payload = part.to_observability_dict()

    assert payload["role"] == "memory"
    assert payload["provenance"]["mechanism"] == "tool_call"
    assert payload["provenance"]["trigger"] == "llm_tool_call"
    assert payload["provenance"]["actor"] == "llm"
    assert payload["provenance"]["source_id"] == "memory/f1"


def test_context_assembly_is_interceptable_and_emits_provenance():
    agent = _Agent()
    recorder = _Recorder()

    agent.registry.register_plugin(_Provider(), name="provider", priority=10)
    agent.registry.register_plugin(_ContextGate(), name="gate", priority=20)
    agent.registry.register_plugin(ContextAssemblerPlugin(), name="assembler", priority=30)
    agent.registry.register_plugin(ObservabilityPlugin(recorder), name="obs", priority=9000)

    hook_data = {"messages": [{"role": "user", "content": "hello"}], "model": "test-model"}
    hook_data = agent.registry.execute_hooks("pre_llm_call", hook_data)

    context_events = [e for e in recorder.events if e.get("kind") == "context_assembled"]

    assert context_events
    segments = context_events[0]["segments"]
    assert any(s["section_id"] == "policy/header" for s in segments)
    assert any(s["provenance"]["trigger"] == "dp_intent" for s in segments)
    assert hook_data["messages"][0]["role"] == "system"
    assert "policy header" in hook_data["messages"][0]["content"]