"""
Tests for bundle_loader, FewShotPlugin, and ManifestPromptProvider instructions_ref.
"""

import pytest
import yaml
from pathlib import Path


# ---------------------------------------------------------------------------
# Fixtures — fake PromptBundle files on disk
# ---------------------------------------------------------------------------


@pytest.fixture()
def tmp_bundle_dir(tmp_path: Path) -> Path:
    """Create a minimal PromptBundle YAML in a temp dir."""
    bundle = {
        "apiVersion": "mas/v1",
        "kind": "PromptBundle",
        "metadata": {"name": "sre-prompts"},
        "spec": {
            "entries": {
                "broker-role": {
                    "type": "system",
                    "text": "You are an expert SRE orchestrator.",
                },
                "broker-examples": {
                    "type": "few-shot",
                    "items": [
                        {
                            "prompt": "P95 latency on payment-service spiked to 3.5 s",
                            "response": "Root cause: connection pool exhaustion.",
                            "tags": ["positive", "latency"],
                        },
                        {
                            "prompt": "404 on /checkout for all users",
                            "response": "Root cause: nginx misconfiguration.",
                            "tags": ["positive", "routing"],
                        },
                    ],
                },
                "app-intent": {
                    "type": "intent",
                    "text": "Diagnose production incidents.",
                },
            }
        },
    }
    bundle_file = tmp_path / "sre-prompts.yaml"
    bundle_file.write_text(yaml.dump(bundle), encoding="utf-8")
    return tmp_path


@pytest.fixture()
def tmp_prompts_subdir(tmp_path: Path) -> Path:
    """PromptBundle placed inside a prompts/ subdirectory."""
    bundle = {
        "apiVersion": "mas/v1",
        "kind": "PromptBundle",
        "metadata": {"name": "shared-prompts"},
        "spec": {
            "entries": {
                "qa-role": {
                    "type": "system",
                    "text": "You are a helpful QA assistant.",
                },
                "qa-examples": {
                    "type": "few-shot",
                    "items": [
                        {"prompt": "What is 1 + 1?", "response": "2"},
                    ],
                },
            }
        },
    }
    prompts_dir = tmp_path / "prompts"
    prompts_dir.mkdir()
    (prompts_dir / "shared-prompts.yaml").write_text(yaml.dump(bundle), encoding="utf-8")
    return tmp_path


@pytest.fixture()
def tmp_examples_file(tmp_path: Path) -> Path:
    """A YAML list of {prompt, response} pairs."""
    examples = [
        {"prompt": "What is 2 + 2?", "response": "4"},
        {"prompt": "Translate 'hello' to French.", "response": "Bonjour"},
    ]
    f = tmp_path / "examples.yaml"
    f.write_text(yaml.dump(examples), encoding="utf-8")
    return tmp_path


# ===========================================================================
# Tests: bundle_loader.resolve_instructions_ref
# ===========================================================================


class TestResolveInstructionsRef:
    def test_bundle_system_entry(self, tmp_bundle_dir):
        from mas.runtime.manifest.bundle_loader import resolve_instructions_ref
        text = resolve_instructions_ref(
            "./sre-prompts.yaml#broker-role", tmp_bundle_dir
        )
        assert text == "You are an expert SRE orchestrator."

    def test_bundle_intent_entry_allowed(self, tmp_bundle_dir):
        from mas.runtime.manifest.bundle_loader import resolve_instructions_ref
        # type: intent is also allowed as a system-prompt source
        text = resolve_instructions_ref(
            "./sre-prompts.yaml#app-intent", tmp_bundle_dir
        )
        assert "Diagnose" in text

    def test_bundle_entry_in_prompts_subdir(self, tmp_prompts_subdir):
        from mas.runtime.manifest.bundle_loader import resolve_instructions_ref
        # @lib-name searches prompts/ subdir automatically
        text = resolve_instructions_ref(
            "@shared-prompts#qa-role", tmp_prompts_subdir
        )
        assert "QA" in text

    def test_bundle_few_shot_raises(self, tmp_bundle_dir):
        """few-shot entries must not be used as system prompt."""
        from mas.runtime.manifest.bundle_loader import resolve_instructions_ref
        with pytest.raises(ValueError, match="few-shot"):
            resolve_instructions_ref(
                "./sre-prompts.yaml#broker-examples", tmp_bundle_dir
            )

    def test_bundle_not_found_raises(self, tmp_bundle_dir):
        from mas.runtime.manifest.bundle_loader import resolve_instructions_ref
        with pytest.raises(FileNotFoundError):
            resolve_instructions_ref(
                "./unknown-bundle.yaml#key", tmp_bundle_dir
            )

    def test_bundle_key_not_found_raises(self, tmp_bundle_dir):
        from mas.runtime.manifest.bundle_loader import resolve_instructions_ref
        with pytest.raises(ValueError, match="not found in PromptBundle"):
            resolve_instructions_ref(
                "./sre-prompts.yaml#nonexistent-key", tmp_bundle_dir
            )

    def test_local_file(self, tmp_path):
        from mas.runtime.manifest.bundle_loader import resolve_instructions_ref
        prompt_file = tmp_path / "broker.md"
        prompt_file.write_text("You are a broker.", encoding="utf-8")
        text = resolve_instructions_ref("./broker.md", tmp_path)
        assert text == "You are a broker."

    def test_local_file_not_found(self, tmp_path):
        from mas.runtime.manifest.bundle_loader import resolve_instructions_ref
        with pytest.raises(FileNotFoundError):
            resolve_instructions_ref("./missing.md", tmp_path)


# ===========================================================================
# Tests: bundle_loader.resolve_example_entry
# ===========================================================================


class TestResolveExampleEntry:
    def test_inline_prompt_response(self, tmp_path):
        from mas.runtime.manifest.bundle_loader import resolve_example_entry
        result = resolve_example_entry(
            {"prompt": "What is 1+1?", "response": "2"}, tmp_path
        )
        assert result == [{"prompt": "What is 1+1?", "response": "2"}]

    def test_inline_extra_fields_ignored(self, tmp_path):
        """Extra fields in an inline entry (e.g. old tags) are silently ignored."""
        from mas.runtime.manifest.bundle_loader import resolve_example_entry
        result = resolve_example_entry(
            {"prompt": "Q", "response": "A", "extra": "ignored"}, tmp_path
        )
        assert result == [{"prompt": "Q", "response": "A"}]

    def test_inline_empty_returns_empty(self, tmp_path):
        from mas.runtime.manifest.bundle_loader import resolve_example_entry
        result = resolve_example_entry({}, tmp_path)
        assert result == []

    def test_bundle_few_shot(self, tmp_bundle_dir):
        from mas.runtime.manifest.bundle_loader import resolve_example_entry
        result = resolve_example_entry(
            {"ref": "./sre-prompts.yaml#broker-examples"}, tmp_bundle_dir
        )
        assert len(result) == 2
        assert result[0]["prompt"] == "P95 latency on payment-service spiked to 3.5 s"
        assert result[1]["response"] == "Root cause: nginx misconfiguration."

    def test_bundle_non_few_shot_returns_empty(self, tmp_bundle_dir):
        from mas.runtime.manifest.bundle_loader import resolve_example_entry
        result = resolve_example_entry(
            {"ref": "bundle://sre-prompts/broker-role"}, tmp_bundle_dir
        )
        assert result == []

    def test_bundle_not_found_returns_empty(self, tmp_bundle_dir):
        from mas.runtime.manifest.bundle_loader import resolve_example_entry
        result = resolve_example_entry(
            {"ref": "bundle://unknown-bundle/key"}, tmp_bundle_dir
        )
        assert result == []

    def test_local_file_examples(self, tmp_examples_file):
        from mas.runtime.manifest.bundle_loader import resolve_example_entry
        result = resolve_example_entry(
            {"ref": "./examples.yaml"}, tmp_examples_file
        )
        assert len(result) == 2
        assert result[0]["prompt"] == "What is 2 + 2?"
        assert result[1]["response"] == "Bonjour"

    def test_local_file_missing_returns_empty(self, tmp_path):
        from mas.runtime.manifest.bundle_loader import resolve_example_entry
        result = resolve_example_entry(
            {"ref": "./nonexistent.yaml"}, tmp_path
        )
        assert result == []

    def test_local_file_not_list_returns_empty(self, tmp_path):
        from mas.runtime.manifest.bundle_loader import resolve_example_entry
        bad = tmp_path / "bad.yaml"
        bad.write_text(yaml.dump({"not": "a list"}), encoding="utf-8")
        result = resolve_example_entry({"ref": "./bad.yaml"}, tmp_path)
        assert result == []


# ===========================================================================
# Tests: FewShotPlugin
# ===========================================================================


class TestFewShotPlugin:
    def _make_messages(self):
        return [
            {"role": "system", "content": "You are helpful."},
            {"role": "user", "content": "What is 2 + 2?"},
        ]

    def _make_examples(self):
        return [
            {"prompt": "What is 1 + 1?", "response": "2"},
            {"prompt": "Translate hello to French.", "response": "Bonjour"},
        ]

    def test_injects_before_user_message(self):
        """collect_context returns CONVERSATION_PREPEND; assembler injects before user."""
        from mas.library.standard.plugins.few_shot_plugin import FewShotPlugin
        from mas.runtime.contracts.context_contract import ContextPlacement
        from mas.library.standard.plugins.context.assembler import ContextAssemblerPlugin
        from mas.runtime.core.base_agent import BaseAgent

        class _Agent(BaseAgent):
            def __init__(self): super().__init__(agent_id="test")

        agent = _Agent()
        plugin = FewShotPlugin(self._make_examples())
        asm = ContextAssemblerPlugin()
        agent.registry.register_plugin(plugin, name="few_shot", priority=10)
        agent.registry.register_plugin(asm, name="assembler", priority=30)

        hook_data = {"messages": self._make_messages(), "model": "test"}
        hook_data = agent.registry.execute_hooks("pre_llm_call", hook_data)
        msgs = hook_data["messages"]
        assert msgs[0]["role"] == "system"
        assert msgs[1]["role"] == "user"
        assert msgs[1]["content"] == "What is 1 + 1?"
        assert msgs[2]["role"] == "assistant"
        assert msgs[2]["content"] == "2"
        assert msgs[-1]["content"] == "What is 2 + 2?"

    def test_two_examples_produce_four_messages(self):
        from mas.library.standard.plugins.few_shot_plugin import FewShotPlugin
        from mas.library.standard.plugins.context.assembler import ContextAssemblerPlugin
        from mas.runtime.core.base_agent import BaseAgent

        class _Agent(BaseAgent):
            def __init__(self): super().__init__(agent_id="test")

        agent = _Agent()
        plugin = FewShotPlugin(self._make_examples())
        asm = ContextAssemblerPlugin()
        agent.registry.register_plugin(plugin, name="few_shot", priority=10)
        agent.registry.register_plugin(asm, name="assembler", priority=30)

        hook_data = {"messages": self._make_messages(), "model": "test"}
        hook_data = agent.registry.execute_hooks("pre_llm_call", hook_data)
        # system + 2*(user+assistant) + user = 6
        assert len(hook_data["messages"]) == 6

    def test_no_injection_on_step_gt_0(self):
        """After first assembly, idempotency marker prevents re-injection."""
        from mas.library.standard.plugins.few_shot_plugin import FewShotPlugin
        from mas.library.standard.plugins.context.assembler import ContextAssemblerPlugin
        from mas.runtime.core.base_agent import BaseAgent

        class _Agent(BaseAgent):
            def __init__(self): super().__init__(agent_id="test")

        agent = _Agent()
        plugin = FewShotPlugin(self._make_examples())
        asm = ContextAssemblerPlugin()
        agent.registry.register_plugin(plugin, name="few_shot", priority=10)
        agent.registry.register_plugin(asm, name="assembler", priority=30)

        # First call — injects examples
        hook_data = {"messages": self._make_messages(), "model": "test"}
        hook_data = agent.registry.execute_hooks("pre_llm_call", hook_data)
        count_after_first = len(hook_data["messages"])

        # Second call with same messages — idempotency marker prevents re-injection
        hook_data2 = agent.registry.execute_hooks("pre_llm_call", hook_data)
        assert len(hook_data2["messages"]) == count_after_first

    def test_no_injection_on_step_2(self):
        """Idempotency: assembler marker prevents double injection."""
        from mas.library.standard.plugins.few_shot_plugin import FewShotPlugin
        from mas.library.standard.plugins.context.assembler import ContextAssemblerPlugin
        from mas.runtime.core.base_agent import BaseAgent

        class _Agent(BaseAgent):
            def __init__(self): super().__init__(agent_id="test")

        agent = _Agent()
        plugin = FewShotPlugin(self._make_examples())
        asm = ContextAssemblerPlugin()
        agent.registry.register_plugin(plugin, name="few_shot", priority=10)
        agent.registry.register_plugin(asm, name="assembler", priority=30)

        hook_data = {"messages": self._make_messages(), "model": "test"}
        hook_data = agent.registry.execute_hooks("pre_llm_call", hook_data)
        initial_len = len(hook_data["messages"])
        hook_data = agent.registry.execute_hooks("pre_llm_call", hook_data)
        assert len(hook_data["messages"]) == initial_len

    def test_no_injection_when_examples_empty(self):
        from mas.library.standard.plugins.few_shot_plugin import FewShotPlugin
        from mas.runtime.contracts.context_contract import ContextPlacement
        plugin = FewShotPlugin([])
        parts = plugin.collect_context()
        assert parts == []

    def test_returns_data_unchanged_when_none(self):
        """collect_context with no examples returns empty list."""
        from mas.library.standard.plugins.few_shot_plugin import FewShotPlugin
        plugin = FewShotPlugin(self._make_examples())
        parts = plugin.collect_context(request=None)
        assert len(parts) == 1
        from mas.runtime.contracts.context_contract import ContextPlacement
        assert parts[0].placement == ContextPlacement.CONVERSATION_PREPEND

    def test_example_without_response(self):
        """Only-prompt example produces one user message."""
        from mas.library.standard.plugins.few_shot_plugin import FewShotPlugin
        plugin = FewShotPlugin([{"prompt": "Hello?"}])
        parts = plugin.collect_context()
        assert len(parts) == 1
        examples = parts[0].metadata["examples"]
        assert len(examples) == 1
        assert examples[0] == {"role": "user", "content": "Hello?"}

    def test_example_without_prompt(self):
        """Entry with neither prompt nor response — filtered at construction."""
        from mas.library.standard.plugins.few_shot_plugin import FewShotPlugin
        plugin = FewShotPlugin([{"prompt": "", "response": ""}])
        assert plugin.examples == []

    def test_preserves_system_message_order(self):
        from mas.library.standard.plugins.few_shot_plugin import FewShotPlugin
        from mas.library.standard.plugins.context.assembler import ContextAssemblerPlugin
        from mas.runtime.core.base_agent import BaseAgent

        class _Agent(BaseAgent):
            def __init__(self): super().__init__(agent_id="test")

        agent = _Agent()
        plugin = FewShotPlugin([{"prompt": "Q", "response": "A"}])
        asm = ContextAssemblerPlugin()
        agent.registry.register_plugin(plugin, name="few_shot", priority=10)
        agent.registry.register_plugin(asm, name="assembler", priority=30)

        messages = [
            {"role": "system", "content": "Sys"},
            {"role": "user", "content": "Real question"},
        ]
        hook_data = {"messages": messages, "model": "test"}
        hook_data = agent.registry.execute_hooks("pre_llm_call", hook_data)
        assert hook_data["messages"][0]["role"] == "system"

    def test_no_user_message_appends_at_end(self):
        """When there is no user message, inject at the end."""
        from mas.library.standard.plugins.few_shot_plugin import FewShotPlugin
        from mas.library.standard.plugins.context.assembler import ContextAssemblerPlugin
        from mas.runtime.core.base_agent import BaseAgent

        class _Agent(BaseAgent):
            def __init__(self): super().__init__(agent_id="test")

        agent = _Agent()
        plugin = FewShotPlugin([{"prompt": "Q", "response": "A"}])
        asm = ContextAssemblerPlugin()
        agent.registry.register_plugin(plugin, name="few_shot", priority=10)
        agent.registry.register_plugin(asm, name="assembler", priority=30)

        messages = [{"role": "system", "content": "Sys"}]
        hook_data = {"messages": messages, "model": "test"}
        hook_data = agent.registry.execute_hooks("pre_llm_call", hook_data)
        assert hook_data["messages"][-1]["role"] == "assistant"


# ===========================================================================
# Tests: ManifestPromptProvider — instructions_ref
# ===========================================================================


class TestManifestPromptProviderRef:
    def test_local_file_ref(self, tmp_path):
        from mas.runtime.assembly.builder import ManifestPromptProvider
        prompt_file = tmp_path / "broker.md"
        prompt_file.write_text("You are a broker agent.", encoding="utf-8")
        manifest = {
            "spec": {
                "role": {
                    "instructions_ref": "./broker.md",
                }
            }
        }
        provider = ManifestPromptProvider(manifest, tmp_path)
        text = provider.fetch_prompt({})
        assert text == "You are a broker agent."

    def test_bundle_ref(self, tmp_bundle_dir):
        from mas.runtime.assembly.builder import ManifestPromptProvider
        manifest = {
            "spec": {
                "role": {
                    "instructions_ref": "./sre-prompts.yaml#broker-role",
                }
            }
        }
        provider = ManifestPromptProvider(manifest, tmp_bundle_dir)
        text = provider.fetch_prompt({})
        assert "SRE orchestrator" in text

    def test_inline_instructions_takes_priority(self, tmp_bundle_dir):
        from mas.runtime.assembly.builder import ManifestPromptProvider
        manifest = {
            "spec": {
                "role": {
                    "instructions": "Inline prompt wins.",
                    "instructions_ref": "./sre-prompts.yaml#broker-role",
                }
            }
        }
        provider = ManifestPromptProvider(manifest, tmp_bundle_dir)
        text = provider.fetch_prompt({})
        assert text == "Inline prompt wins."

    def test_legacy_system_prompt(self, tmp_path):
        from mas.runtime.assembly.builder import ManifestPromptProvider
        manifest = {"spec": {"system_prompt": "Legacy prompt."}}
        provider = ManifestPromptProvider(manifest, tmp_path)
        assert provider.fetch_prompt({}) == "Legacy prompt."

    def test_raises_when_no_prompt(self, tmp_path):
        from mas.runtime.assembly.builder import ManifestPromptProvider
        provider = ManifestPromptProvider({"spec": {"role": {}}}, tmp_path)
        with pytest.raises(ValueError, match="No system prompt"):
            provider.fetch_prompt({})
