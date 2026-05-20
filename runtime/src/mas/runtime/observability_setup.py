"""Observability plugin registration — extracted from runtime.py.

Registers observability plugins declared in the flavour's
``observability.plugins`` list.  Each entry is a canonical plugin name:

    observability:
      - native        → NativeObservabilityPlugin (events.jsonl only)
      - streaming     → StreamingObservabilityPlugin (events.jsonl + UI feed)
      - otel          → MasOtelPlugin (pure OTel spans)
      - observe-sdk   → ObserveSDKPlugin (ioa_observe conventions, OTel SDK only)

When ``native`` is declared and ``MAS_LOG_FEED`` is set in the environment
(i.e. running inside the demo orchestrator), it is automatically upgraded to
``streaming`` for backward compatibility.

Design:
  - Plugins implement the ObservabilityPluginBase *contract* — all contract
    methods are enforced at class-definition time via __init_subclass__.
  - The runtime hook bus dispatches to all registered plugins by priority.
  - Each OTel plugin writes to its own output file for independent
    normalization in the post-run pipeline.
  - No optional fallbacks: if a dependency is missing, the plugin fails
    at registration time rather than silently degrading.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Optional, List

logger = logging.getLogger(__name__)

# Plugin name → (registry URN, priority)
# Higher priority = fires later.  Native at 9000 = always last (logs final payload).
# Use "streaming" instead of "native" in demo/UI mode — it adds real-time UI feed
# emission on top of the standard JSONL trace without touching the recorder.
_PLUGIN_DISPATCH = {
    "native":      ("mas.plugin.observability.native", 9000),
    "streaming":   ("mas.plugin.observability.streaming", 9000),
    "otel":        ("mas.plugin.observability.otel", 3),
    "observe-sdk": ("mas.plugin.observability.observe_sdk", 2),
}

# Output filenames per plugin (relative to run_output_dir/traces/)
_OUTPUT_FILENAMES = {
    "otel":        "otel_sdk_spans.jsonl",
    "observe-sdk": "observe_sdk_spans.jsonl",
}


def register_observability_plugins(
    agent: Any,
    agent_id: str,
    entry_agent_id: str,
    recorder: Any,
    flavour: Any,
    run_output_dir: Optional[str],
    plugin_factory: Any,
) -> None:
    """Register all observability plugins declared in the flavour.

    Args:
        agent: The agent instance to register plugins on.
        agent_id: This agent's identifier.
        entry_agent_id: The MAS entry-point agent ID.
        recorder: The shared EventRecorder for native plugin.
        flavour: Loaded FlavourManifest (may be None).
        run_output_dir: Run-level output directory for trace files.
        plugin_factory: PluginFactory with .create() method.
    """
    obs_spec = getattr(flavour, "observability", None) if flavour else None
    plugins: List[str] = getattr(obs_spec, "plugins", ["native"]) if obs_spec else ["native"]

    service_name = getattr(obs_spec, "service_name", None) or agent_id
    otlp_endpoint = _resolve_endpoint(obs_spec)

    for plugin_name in plugins:
        # Support variant syntax: "observe-sdk:ioa" → plugin_name="observe-sdk", variant="ioa"
        variant = ""
        if ":" in plugin_name:
            plugin_name, variant = plugin_name.split(":", 1)

        if plugin_name == "native":
            # Auto-upgrade to streaming when MAS_LOG_FEED is set (demo mode).
            if os.getenv("MAS_LOG_FEED") or os.getenv("UI_FEED_PATH"):
                _register_streaming(agent, recorder, plugin_factory)
            else:
                _register_native(agent, recorder, plugin_factory)
        elif plugin_name == "streaming":
            _register_streaming(agent, recorder, plugin_factory)
        elif plugin_name == "otel":
            output_path = _output_path(run_output_dir, plugin_name)
            _register_otel(agent, agent_id, service_name, output_path, otlp_endpoint, plugin_factory)
        elif plugin_name == "observe-sdk":
            output_path = _output_path(run_output_dir, plugin_name)
            trace_content = getattr(obs_spec, "trace_content", True)
            _register_observe_sdk(
                agent, agent_id, entry_agent_id, service_name,
                output_path, otlp_endpoint, trace_content, plugin_factory,
                variant=variant,
            )
        else:
            logger.warning("[%s] Unknown observability plugin: %r", agent_id, plugin_name)


# ─────────────────────────────────────────────────────────────────────────────
# Internal helpers
# ─────────────────────────────────────────────────────────────────────────────


def _resolve_endpoint(obs_spec: Any) -> Optional[str]:
    """Resolve OTLP endpoint from env var name in flavour."""
    if obs_spec is None:
        return None
    env_name = getattr(obs_spec, "otlp_endpoint_env", None)
    if env_name:
        return os.environ.get(env_name)
    return None


def _output_path(run_output_dir: Optional[str], plugin_name: str) -> Optional[str]:
    """Resolve file output path for a plugin."""
    if not run_output_dir:
        return None
    filename = _OUTPUT_FILENAMES.get(plugin_name)
    if not filename:
        return None
    return str(Path(run_output_dir) / "traces" / filename)


def _register_native(agent: Any, recorder: Any, plugin_factory: Any) -> None:
    """Register NativeObservabilityPlugin (events.jsonl only)."""
    native = plugin_factory.create("mas.plugin.observability.native", recorder=recorder)
    agent.register_plugin(native, name="observability", priority=9000)


def _register_streaming(agent: Any, recorder: Any, plugin_factory: Any) -> None:
    """Register StreamingObservabilityPlugin (events.jsonl + real-time UI feed)."""
    plugin = plugin_factory.create("mas.plugin.observability.streaming", recorder=recorder)
    agent.register_plugin(plugin, name="observability", priority=9000)


def _register_otel(
    agent: Any,
    agent_id: str,
    service_name: str,
    output_path: Optional[str],
    otlp_endpoint: Optional[str],
    plugin_factory: Any,
) -> None:
    """Register MasOtelPlugin (pure OpenTelemetry)."""
    try:
        otel_plugin = plugin_factory.create(
            "mas.plugin.observability.otel",
            service_name=service_name,
            file_export_path=output_path,
            otlp_endpoint=otlp_endpoint,
        )
        otel_plugin.init()
        agent.register_plugin(otel_plugin, name="otel_sdk", priority=3)
        logger.debug("[%s] otel registered (service=%s)", agent_id, service_name)
    except Exception as exc:
        logger.warning("[%s] failed to load otel plugin: %s", agent_id, exc)


def _register_observe_sdk(
    agent: Any,
    agent_id: str,
    entry_agent_id: str,
    service_name: str,
    output_path: Optional[str],
    otlp_endpoint: Optional[str],
    trace_content: bool,
    plugin_factory: Any,
    variant: str = "",
) -> None:
    """Register ObserveSDKPlugin (OTel SDK with ioa_observe conventions).

    Requires opentelemetry-sdk (mandatory).
    Variant 'ioa' uses the cisco-eti library-ioa implementation with full
    ioa_observe SDK metrics, structured logging, and agent-to-agent linking.
    """
    sdk_plugin = plugin_factory.create(
        "mas.plugin.observability.observe_sdk",
        variant=variant,
        app_name=service_name,
        is_entry_agent=(agent_id == entry_agent_id),
        endpoint=otlp_endpoint,
        file_export_path=output_path,
        trace_content=trace_content,
    )
    agent.register_plugin(sdk_plugin, name="observe_sdk", priority=2)
    logger.debug("[%s] observe-sdk registered (service=%s, variant=%s)", agent_id, service_name, variant or "builtin")
