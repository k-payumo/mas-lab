"""Infra manager for the MAS demo controller — local flavour.

All communication between mas-lab and mas-controller is via direct library
calls (no HTTP). Daemon threads are started only for external protocol needs.

Local flavour service policy
----------------------------
Started as daemon threads only when required:

- mcp_server  : when an agent tools_ref contains mcp:// endpoints
- llm_mock    : opt-in via MAS_LLM_SERVER_ENABLED=true

NOT started (handled in-process):
- metrics     : computed directly from the JSONL feed via compute_metrics()
- otlp_local  : agents emit telemetry via in-process callbacks
- *_mitm      : agent-runtime handles LLM calls, A2A transport and OTel natively

Infrastructure backends (process/docker/k8s) are provided by
``mas.runtime.plugins.infra_backend_plugin``.  This module uses
``ProcessBackend`` for the demo controller's local services and keeps a
thin ``InfraManager`` facade that ``server.py`` depends on.
"""

from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
from threading import Lock, Thread
from typing import Any, Callable, Dict, List, Optional

from mas.library.standard.plugins.infra_backend_plugin import (
    ProcessBackend,
    ServiceSpec,
    create_backend,
)

# Re-export for external consumers (flavour selection, etc.)
from mas.library.standard.plugins.infra_backend_plugin import (  # noqa: F401
    DockerBackend,
    K8sBackend,
    InfraBackendPlugin,
    register_backend,
)


# ---------------------------------------------------------------------------
# Service registry — maps service name → Python entry point
# ---------------------------------------------------------------------------

_SERVICE: Dict[str, str] = {
    "metrics":    "mas.lab.components.metrics.server:main",
    "mcp_server": "mas.runtime.mcp_server:main",
    "llm_mock":   "mas.lab.components.llm.mock_server:main",
}

_SERVICE_PORT: Dict[str, int] = {
    "metrics":    8090,
    "mcp_server": 9090,
    "llm_mock":   12000,
}


def _import_fn(dotted: str) -> Optional[Callable[[], None]]:
    """Import ``module:fn`` notation and return the callable, or None."""
    module_path, fn_name = dotted.rsplit(":", 1)
    try:
        mod = importlib.import_module(module_path)
        return getattr(mod, fn_name)
    except (ImportError, AttributeError):
        return None


def _clear_ui_feed(feed_path_str: str) -> None:
    path = Path(feed_path_str).expanduser()
    if path.suffix == ".jsonl" and path.exists():
        path.write_text("", encoding="utf-8")


def _needs_local_mcp(config: Dict[str, Any], config_dir: Optional[Path]) -> bool:
    """Return True if any agent tool uses a local mcp:// endpoint.

    Tools with an http(s):// URL use an external MCP server — no local server needed.
    Tools loaded from Python modules or OpenAPI specs also don't need it.
    Only mcp:// scheme (or empty endpoint on a named MCP server) requires the
    local mcp_server to be started.
    """
    # Explicit external endpoint in config overrides everything
    explicit = config.get("mcp", {}).get("endpoint", "").strip()
    if explicit:
        return False

    if config_dir is None:
        # No path to resolve tools_ref — fall back to capability flag
        caps = config.get("capabilities", {})
        return bool(caps.get("mcp_tools"))

    for agent in config.get("agents", []):
        tools_ref = agent.get("tools_ref", "")
        if not tools_ref:
            continue
        tools_path = (config_dir / tools_ref).resolve()
        if not tools_path.exists():
            continue
        try:
            tools_data = json.loads(tools_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        for mcp_srv in tools_data.get("mcp_servers", []):
            url = mcp_srv.get("url", "")
            # mcp:// scheme = local registry; missing or empty = also local
            if not url or url.startswith("mcp://"):
                return True
            # http(s) = external server, doesn't need local mcp_server
    return False


def services_for_config(
    config: Dict[str, Any],
    config_dir: Optional[Path] = None,
) -> list[str]:
    """Return the list of service names required by a MAS config dict.

    Local flavour rules
    -------------------
    - metrics     : always — serves the UI metrics panel
    - mcp_server  : only when an agent's tools_ref contains mcp:// endpoints
                    (local registry); external http MCP servers are used directly
    - llm_mock    : opt-in via MAS_LLM_SERVER_ENABLED=true

    NOT started in local flavour:
    - metrics     : computed in-process from the JSONL feed, no HTTP server needed
    - otlp_local / *_mitm : agent-runtime uses in-process callbacks and
                            handles LLM/A2A/OTel natively — no proxies needed.
    """
    required: list[str] = []

    if _needs_local_mcp(config, config_dir):
        required.append("mcp_server")

    if os.getenv("MAS_LLM_SERVER_ENABLED", "false").lower() in ("true", "1", "yes"):
        required.append("llm_mock")

    return required


# ---------------------------------------------------------------------------
# InfraManager — thin facade over ProcessBackend for the demo controller
# ---------------------------------------------------------------------------

class InfraManager:
    """Start and manage infra services via ProcessBackend.

    Usage::

        mgr = InfraManager()
        mgr.start(config)         # start services derived from MAS config
        mgr.run(config, config_dir, scenario)  # start MAS runtime in a thread
        ...
        mgr.stop()                # called on Ctrl-C

    Services are started as OS subprocesses via ProcessBackend. They are
    torn down when stop() is called or when the main process exits.
    """

    def __init__(self, backend: Optional[InfraBackendPlugin] = None) -> None:
        self._backend: InfraBackendPlugin = backend or ProcessBackend()
        self._run_lock = Lock()
        self._run_thread: Optional[Thread] = None
        self._service_names: List[str] = []

    # -- service lifecycle --------------------------------------------------

    def _launch(self, name: str) -> bool:
        dotted = _SERVICE.get(name)
        if not dotted:
            return False
        fn = _import_fn(dotted)
        if fn is None:
            print(f"[infra] warning: service '{name}' module not importable — skipped")
            return False

        # Build a ServiceSpec from the registry entry.  For thread-based
        # services we wrap the entry point in a "python -c" command so
        # ProcessBackend can manage it as a subprocess.
        module_path, fn_name = dotted.rsplit(":", 1)
        spec = ServiceSpec(
            name=name,
            command=["python", "-c", f"import {module_path}; {module_path}.{fn_name}()"],
            port=_SERVICE_PORT.get(name, 0),
            health_endpoint=f"/healthz" if _SERVICE_PORT.get(name) else "",
        )
        try:
            self._backend.start(spec)
            if name not in self._service_names:
                self._service_names.append(name)
            return True
        except Exception as exc:
            print(f"[infra] {name}: failed to start: {exc}")
            return False

    def start(self, config: Dict[str, Any]) -> None:
        """Start services required by *config*."""
        for name in services_for_config(config):
            if not self._backend.health(name):
                self._launch(name)

    def ensure(self, config: Dict[str, Any]) -> None:
        """Re-start any services that have died."""
        for name in list(self._service_names):
            if not self._backend.health(name):
                self._launch(name)

    def stop(self) -> None:
        """Stop all managed services."""
        self._backend.stop_all()
        self._service_names.clear()

    def service_names(self) -> list[str]:
        return list(self._service_names)

    def is_service_alive(self, name: str) -> bool:
        return self._backend.health(name)

    # -- MAS run lifecycle --------------------------------------------------

    def run(self, config: Dict[str, Any], config_dir: Path, scenario: str) -> None:
        """Run the MAS in autonomous mode inside a daemon thread."""
        from mas.ctl._runner import load_flavour_manifest
        from mas.runtime.runtime import MasRuntime
        from mas.lab.lab.config import load_scenario_config

        try:
            _, base_path = load_scenario_config(config_dir, scenario)
        except Exception:
            base_path = config_dir / f"{scenario}.json"

        config_path = str(base_path)
        run_output_dir = os.getenv("RUN_OUTPUT_DIR", "").strip() or None
        initial_prompt = os.getenv("MAS_PROMPT", "").strip() or None
        flavour_name = os.getenv("MAS_DEMO_FLAVOUR", "").strip() or None

        flavour = None
        if flavour_name:
            try:
                flavour = load_flavour_manifest(flavour_name, Path(config_path))
            except Exception as exc:
                print(f"[infra] failed to load demo flavour '{flavour_name}': {exc}")

        def _target() -> None:
            try:
                runtime = MasRuntime(
                    config,
                    config_path,
                    flavour=flavour,
                    run_output_dir=run_output_dir,
                )
                runtime.run_autonomous(initial_prompt)
            except Exception as exc:
                print(f"[MAS run error — {scenario}] {exc}")

        self.stop_run()
        thread = Thread(target=_target, name=f"mas-run-{scenario}", daemon=True)
        thread.start()
        with self._run_lock:
            self._run_thread = thread

    def stop_run(self) -> None:
        with self._run_lock:
            self._run_thread = None

    def is_running(self) -> bool:
        with self._run_lock:
            return self._run_thread is not None and self._run_thread.is_alive()


def get_backend(name: str, **kwargs: Any) -> InfraBackendPlugin:
    """Create an infrastructure backend by name.

    This is a convenience alias for ``create_backend()`` from
    ``mas.runtime.plugins.infra_backend_plugin``.
    """
    return create_backend(name, **kwargs)

