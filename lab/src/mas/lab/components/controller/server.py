from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
import uuid
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import RLock, Thread
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent
PACKAGE_ROOT = ROOT.parents[1]
REPO_ROOT = next(
    (parent for parent in ROOT.parents if (parent / "mas-workspace.yaml").exists()),
    PACKAGE_ROOT,
)
UI_ROOT = PACKAGE_ROOT / "components" / "ui"

if str(PACKAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_ROOT))

from mas.lab.components.controller.backends import InfraManager, services_for_config
from urllib import request as _urllib_request
from urllib.parse import urlparse as _urlparse, parse_qs as _parse_qs
from mas.runtime.config import load_config_from_dir
from mas.lab.components.common.kg_store import InMemoryKGStore
from mas.lab.paths import lab_output as _lab_output

# Single in-process infra manager (no subprocesses, no PID files)
INFRA: InfraManager = InfraManager()

# Serialize os.environ mutations from concurrent request handlers
_ENV_LOCK = RLock()

# In-memory Knowledge Graph — populated by the KG watcher thread.
# Resets on each new run.  Thread-safe: watcher writes, HTTP handlers read.
_KG_STORE: InMemoryKGStore = InMemoryKGStore()


class _ManifoldObservabilityPipeline:
    """Canonical UI observability pipeline backed by traces/events.jsonl.

    Source of truth:
    1. append-only event JSONL trace
    2. normalized in-memory event list
    3. in-memory KG updated from GraphPatch ops
    """

    def __init__(self, kg_store: InMemoryKGStore) -> None:
        self._kg_store = kg_store
        self._lock = RLock()
        self._run_id: str | None = None
        self._offset: int = 0
        self._events: List[Dict[str, Any]] = []
        try:
            from mas.lab.evaluation.events import JsonlNormalizer
            self._normalizer = JsonlNormalizer()
        except Exception:
            self._normalizer = None

    def reset(self, run_id: str | None = None) -> None:
        with self._lock:
            self._run_id = run_id
            self._offset = 0
            self._events.clear()
            self._kg_store.reset()

    def sync(self, run_id: str, trace_path: Path) -> None:
        if self._normalizer is None:
            return
        with self._lock:
            if run_id != self._run_id:
                self._run_id = run_id
                self._offset = 0
                self._events.clear()
                self._kg_store.reset()
            if not trace_path.exists():
                return
            with trace_path.open("r", encoding="utf-8", errors="replace") as handle:
                handle.seek(self._offset)
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        raw = json.loads(line)
                    except Exception:
                        continue
                    try:
                        normalized = self._normalizer.normalize(raw)
                    except Exception:
                        normalized = None
                    if normalized is not None:
                        normalized.setdefault("_index", len(self._events))
                        self._events.append(normalized)
                    try:
                        patch = self._normalizer.normalize_as_patch(raw)
                    except Exception:
                        patch = None
                    if patch is not None and getattr(patch, "ops", None):
                        self._kg_store.apply_patch(
                            patch,
                            raw.get("timestamp") or (normalized or {}).get("timestamp"),
                        )
                self._offset = handle.tell()

    def events(self, limit: int) -> List[Dict[str, Any]]:
        with self._lock:
            return list(reversed(self._events[-limit:]))

    def snapshot(self) -> Dict[str, Any]:
        return self._kg_store.snapshot()

    def timeline(self) -> Dict[str, Any]:
        return {"events": self._kg_store.event_log()}

    def at_time(self, ts: float) -> Dict[str, Any]:
        return self._kg_store.at_time(ts)

    def project_topology(self, base_topology: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        with self._lock:
            topology = {
                "nodes": [dict(node) for node in (base_topology or {}).get("nodes", [])],
                "edges": [dict(edge) for edge in (base_topology or {}).get("edges", [])],
                "entry_agent": (base_topology or {}).get("entry_agent", ""),
            }
            node_index = {node.get("id"): node for node in topology["nodes"] if node.get("id")}
            edge_index = {
                (edge.get("from"), edge.get("to"), edge.get("type"))
                for edge in topology["edges"]
            }
            observed_agents: List[str] = []

            def ensure_node(node_id: str, node_type: str, label: str | None = None) -> None:
                if not node_id:
                    return
                existing = node_index.get(node_id)
                if existing:
                    existing.setdefault("type", node_type)
                    existing.setdefault("label", label or node_id)
                    return
                node = {"id": node_id, "type": node_type, "label": label or node_id}
                topology["nodes"].append(node)
                node_index[node_id] = node

            def ensure_edge(src: str, dst: str, edge_type: str | None = None) -> None:
                if not src or not dst:
                    return
                key = (src, dst, edge_type)
                if key in edge_index:
                    return
                edge: Dict[str, Any] = {"from": src, "to": dst}
                if edge_type:
                    edge["type"] = edge_type
                topology["edges"].append(edge)
                edge_index.add(key)

            for event in self._events:
                kind = str(event.get("kind") or event.get("type") or "")
                agent_id = str(event.get("agent_id") or "").strip()
                if agent_id:
                    ensure_node(agent_id, "agent", agent_id)
                    if agent_id not in observed_agents:
                        observed_agents.append(agent_id)

                if kind in ("user_input", "human_interaction", "agent_to_user", "user_response"):
                    ensure_node("user", "user", "user")
                    if agent_id:
                        ensure_edge("user", agent_id, "a2a")

                if kind.startswith("llm_call"):
                    model = str(event.get("model") or "").strip()
                    if model:
                        llm_id = "llm:" + re.sub(r"[^a-z0-9]", "_", model.lower())[:24]
                        ensure_node(llm_id, "llm", model)
                        if agent_id:
                            ensure_edge(agent_id, llm_id, "llm")

                if kind.startswith(("tool_call", "memory_call", "memory_store", "memory_retrieve", "rag_query", "processing_call", "skill_execution")):
                    tool_name = str(event.get("tool_name") or (event.get("payload") or {}).get("tool_name") or "").strip()
                    if tool_name:
                        delegate_match = re.match(r"delegate_to_(\w+)", tool_name)
                        if delegate_match:
                            target_agent = delegate_match.group(1)
                            ensure_node(target_agent, "agent", target_agent)
                            if agent_id:
                                ensure_edge(agent_id, target_agent, "a2a")
                        else:
                            tool_type = "memory" if kind.startswith(("memory_", "rag_query")) else "tool"
                            ensure_node(tool_name, tool_type, tool_name)
                            if agent_id:
                                ensure_edge(agent_id, tool_name, tool_type)

                target = str(event.get("target") or (event.get("payload") or {}).get("target") or "").strip()
                if kind.startswith("mas_call") and agent_id and target:
                    ensure_node(target, "agent", target)
                    ensure_edge(agent_id, target, "a2a")

            if not topology.get("entry_agent") and observed_agents:
                topology["entry_agent"] = observed_agents[0]

            return topology


_OBS_PIPELINE = _ManifoldObservabilityPipeline(_KG_STORE)

# LabConfig loaded from lab-config.yaml when MAS_LAB_CONFIG env var is set.
# Provides ordered scenario list, evaluation spec, dataset path, and UI hints.
_LAB_CONFIG: Optional[Any] = None

# Startup progress tracking
STARTUP_STATUS = {
    "phase": "initializing",
    "progress": 0,
    "total_services": 6,
    "started_services": [],
    "message": "Initializing controller...",
}


def _service_status(
    env: Dict[str, str],
    _backend: Any = None,  # kept for call-site compatibility
) -> tuple[str, List[Dict[str, Any]], Dict[str, Any]]:
    # Read-only snapshot of currently running services.
    # Do NOT call INFRA.ensure() here — this endpoint is polled every few
    # seconds by the UI and must never trigger side effects.
    # Re-launching dead services is the responsibility of startup and
    # the explicit POST /api/recover handler.

    def svc_status(name: str, label: str) -> Dict[str, Any]:
        if INFRA.is_service_alive(name):
            return _service_entry(name, label, "ok", "running")
        return _service_entry(name, label, "warn", "not running")

    services: List[Dict[str, Any]] = [
        _service_entry("controller", "controller", "ok", "online"),
    ]
    # mcp_server only shown when config requires it
    try:
        cfg_dir = Path(env.get("MAS_CONFIG_DIR", ""))
        scen = env.get("MAS_SCENARIO", "baseline")
        if cfg_dir.is_dir():
            from mas.lab.lab.config import load_scenario_config
            _cfg, _ = load_scenario_config(cfg_dir, scen)
            if "mcp_server" in services_for_config(_cfg):
                services.append(svc_status("mcp_server", "mcp"))
    except Exception:
        pass

    recovery = {
        "attempted": False,
        "restarted": [],
        "failed": [],
    }

    llm_enabled = env.get("MAS_LLM_ENABLED", "true").strip().lower() != "false"
    llm_mode = env.get("MAS_LLM_MODE", "live").strip().lower()
    api_key = env.get("OPENAI_API_KEY", "").strip()
    if not llm_enabled:
        services.append(_service_entry("llm_provider", "llm_provider", "warn", "disabled"))
    elif llm_mode != "live":
        services.append(_service_entry("llm_provider", "llm_provider", "warn", f"mode={llm_mode}"))
    elif not api_key:
        services.append(_service_entry("llm_provider", "llm_provider", "warn", "OPENAI_API_KEY missing"))
    else:
        services.append(_service_entry("llm_provider", "llm_provider", "ok", "configured"))

    # overall = "error" only if critical services are down, "warn" if optional issues
    critical_down = any(s["status"] == "warn" and s["id"] == "mcp_server" for s in services)
    if critical_down:
        overall = "error"
    elif all(s["status"] == "ok" for s in services):
        overall = "ok"
    else:
        overall = "warn"
    return overall, services, recovery


def _service_entry(service_id: str, label: str, status: str, detail: str = "") -> Dict[str, Any]:
    return {
        "id": service_id,
        "label": label,
        "status": status,
        "detail": detail,
    }


def _load_env_file(path: Path) -> Dict[str, str]:
    if not path.exists() or not path.is_file():
        return {}
    data: Dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("\"").strip("'")
        if key:
            data[key] = value
    return data


def _ensure_run_dirs(run_root: Path) -> None:
    (run_root / "logs").mkdir(parents=True, exist_ok=True)
    (run_root / "traces").mkdir(parents=True, exist_ok=True)
    (run_root / "otel").mkdir(parents=True, exist_ok=True)


def _run_root(repo_root: Path) -> Path:
    root = Path(os.getenv("UI_FEED_PATH", "output")).expanduser()
    if not root.is_absolute():
        root = repo_root / root
    return root


def _current_run_id_path(repo_root: Path) -> Path:
    value = os.getenv("UI_RUN_ID_FILE", "").strip()
    if value:
        path = Path(value).expanduser()
        if not path.is_absolute():
            path = repo_root / path
        return path
    return _run_root(repo_root) / "current_run_id.txt"


def _write_current_run_id(repo_root: Path, run_id: str) -> None:
    path = _current_run_id_path(repo_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(run_id, encoding="utf-8")


def _read_current_run_id(repo_root: Path) -> str | None:
    run_id = os.getenv("UI_RUN_ID")
    if run_id:
        return run_id
    path = _current_run_id_path(repo_root)
    if not path.exists():
        return None
    value = path.read_text(encoding="utf-8").strip()
    return value or None


def _run_output_dir(repo_root: Path, run_id: str) -> Path:
    root = _run_root(repo_root)
    return root / run_id


def _run_feed_path(repo_root: Path, run_id: str) -> Path:
    return _run_output_dir(repo_root, run_id) / "logs" / "ui_feed.jsonl"


def _run_trace_path(repo_root: Path, run_id: str) -> Path:
    return _run_output_dir(repo_root, run_id) / "traces" / "events.jsonl"


def _default_otel_endpoint(env: Dict[str, str]) -> str:
    use_mitm = env.get("OTEL_MITM_ENABLED", "true").strip().lower() != "false"
    return "http://127.0.0.1:14318" if use_mitm else "http://127.0.0.1:4318"


def _write_run_metadata(run_root: Path, scenario: str, prompt: str | None) -> None:
    meta_path = run_root / "meta.json"
    payload: Dict[str, Any] = {
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "scenario": scenario,
    }
    if prompt is not None:
        payload["prompt"] = prompt
    meta_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _read_run_metadata(repo_root: Path, run_id: str) -> Dict[str, Any]:
    run_root = _run_output_dir(repo_root, run_id)
    meta_path = run_root / "meta.json"
    if not meta_path.exists():
        return {}
    try:
        return json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _read_events(feed_path: Path, limit: int) -> List[Dict[str, Any]]:
    events = []
    if feed_path.exists():
        with feed_path.open("r", encoding="utf-8") as handle:
            for index, line in enumerate(handle):
                if line.strip():
                    payload = json.loads(line)
                    payload.setdefault("_index", index)
                    events.append(payload)
    return list(reversed(events[-limit:]))


def _append_ui_event(run_root: Path, event: Dict[str, Any]) -> None:
    feed_path = run_root / "logs" / "ui_feed.jsonl"
    feed_path.parent.mkdir(parents=True, exist_ok=True)
    with feed_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event) + "\n")


def _append_trace_event(run_root: Path, event: Dict[str, Any]) -> None:
    trace_path = run_root / "traces" / "events.jsonl"
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(event)
    if "type" in payload and "kind" not in payload:
        payload["kind"] = payload.pop("type")
    with trace_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload) + "\n")


def _append_observability_event(run_root: Path, event: Dict[str, Any]) -> None:
    _append_ui_event(run_root, event)
    _append_trace_event(run_root, event)


def _sync_observability_pipeline(run_id: str | None = None) -> str | None:
    resolved_run_id = run_id or _read_current_run_id(REPO_ROOT)
    if resolved_run_id:
        _OBS_PIPELINE.sync(resolved_run_id, _run_trace_path(REPO_ROOT, resolved_run_id))
    return resolved_run_id


def _observability_events_payload(run_id: str | None = None, limit: int | None = None) -> List[Dict[str, Any]]:
    _sync_observability_pipeline(run_id)
    return _OBS_PIPELINE.events(limit or int(os.getenv("UI_FEED_LIMIT", "200")))


def _observability_topology_payload(
    base_topology: Optional[Dict[str, Any]] = None,
    run_id: str | None = None,
) -> Dict[str, Any]:
    _sync_observability_pipeline(run_id)
    return _OBS_PIPELINE.project_topology(base_topology)


def _observability_kg_snapshot(run_id: str | None = None) -> Dict[str, Any]:
    _sync_observability_pipeline(run_id)
    return _OBS_PIPELINE.snapshot()


def _observability_kg_timeline(run_id: str | None = None) -> Dict[str, Any]:
    _sync_observability_pipeline(run_id)
    return _OBS_PIPELINE.timeline()


def _observability_kg_at(ts: float, run_id: str | None = None) -> Dict[str, Any]:
    _sync_observability_pipeline(run_id)
    return _OBS_PIPELINE.at_time(ts)


def _observability_metrics_payload(run_id: str | None = None) -> Dict[str, Any]:
    _sync_observability_pipeline(run_id)
    events = list(reversed(_OBS_PIPELINE.events(100000)))
    snapshot = _OBS_PIPELINE.snapshot()
    timestamps = [event.get("timestamp") for event in events if isinstance(event.get("timestamp"), (int, float))]
    duration_s = max(timestamps) - min(timestamps) if len(timestamps) >= 2 else 0.0
    return {
        "event_count": len(events),
        "agent_count": len({event.get("agent_id") for event in events if event.get("agent_id")}),
        "tool_calls": sum(1 for event in events if str(event.get("kind", "")).startswith("tool_call_start")),
        "llm_calls": sum(1 for event in events if str(event.get("kind", "")).startswith("llm_call_start")),
        "errors": sum(1 for event in events if event.get("kind") == "error" or event.get("status") == "error"),
        "kg_nodes": int(snapshot.get("node_count", 0)),
        "kg_edges": int(snapshot.get("edge_count", 0)),
        "duration_s": round(duration_s, 2),
    }


def _write_overlay_sidecar(config: Dict[str, Any], config_dir: Path) -> None:
    """Write overlay ``spec.params`` to ``<use_case>/artifacts/scene.yaml``.

    This sidecar (gitignored) is read by domain-specific tool modules at
    import time so agents receive the correct run-time parameters — for
    example ``incident_fixture`` in the SRE-triage use case.

    The function is a no-op when ``config["params"]`` is absent or when the
    ``artifacts/`` directory does not exist (use cases that don't use it).
    """
    params = config.get("params")
    if not params:
        return
    sidecar_dir = config_dir.parent / "artifacts"
    if not sidecar_dir.exists():
        return
    import yaml as _yaml
    sidecar_path = sidecar_dir / "scene.yaml"
    with open(sidecar_path, "w", encoding="utf-8") as f:
        _yaml.dump(params, f, default_flow_style=False, allow_unicode=True)


def _entry_agent_id(config_dir: Path, scenario: str) -> str | None:
    try:
        from mas.lab.lab.config import load_scenario_config
        config, _ = load_scenario_config(config_dir, scenario)
    except Exception:
        return None
    return config.get("mas", {}).get("entry_agent")


def _list_scenarios(config_dir: Path) -> List[Any]:
    """Return rich scenario objects [{id, description, user_prompt}, ...].

    Falls back to plain string IDs when no LabConfig is available.
    """
    if _LAB_CONFIG is not None:
        rich = []
        for s in (_LAB_CONFIG.scenarios or []):
            entry: Dict[str, Any] = {"id": s.id, "description": s.description}
            if getattr(s, "user_prompt", ""):
                entry["user_prompt"] = s.user_prompt
            rich.append(entry)
        if rich:
            return rich
        # Fallback: LabConfig loaded but scenarios list empty — discover stems
        return [{"id": sid, "description": ""} for sid in _LAB_CONFIG.scenario_ids()]
    from mas.lab.lab.config import discover_scenario_stems
    stems = discover_scenario_stems(config_dir) if config_dir.exists() else []
    return [{"id": sid, "description": ""} for sid in stems]


def _discover_apps(repo_root: Path) -> List[Dict[str, str]]:
    """Scan the workspace for .lab directories and return app descriptors.

    Each entry: {id, name, lab_config}
    Falls back to a single-entry list with the active LabConfig (or project name)
    if no .lab directories are found.
    """
    apps: List[Dict[str, str]] = []
    seen: set[Path] = set()
    for root in sorted(repo_root.iterdir()):
        if not root.is_dir() or root.name.startswith("."):
            continue
        for item in sorted(root.rglob("*.lab")):
            if not item.is_dir():
                continue
            lab_yaml: Optional[Path] = None
            for fname in ("lab-config.yaml", "lab.yaml"):
                candidate = item / fname
                if candidate.exists():
                    lab_yaml = candidate
                    break
            if lab_yaml is None:
                continue
            resolved_lab_yaml = lab_yaml.resolve()
            if resolved_lab_yaml in seen:
                continue
            seen.add(resolved_lab_yaml)

            app_id = item.name[: -len(".lab")] if item.name.endswith(".lab") else item.name
            display_name = app_id
            try:
                from mas.lab.lab.config import LabConfig as _LC
                lc = _LC.from_yaml(lab_yaml)
                display_name = lc.name or app_id
            except Exception:
                pass
            entry = {"id": app_id, "name": display_name, "lab_config": str(lab_yaml)}
            existing_index = next((index for index, app in enumerate(apps) if app["id"] == app_id), None)
            if existing_index is not None:
                existing = apps[existing_index]
                existing_is_example = "/examples/" in existing.get("lab_config", "")
                current_is_example = "/examples/" in entry["lab_config"]
                if existing_is_example and not current_is_example:
                    apps[existing_index] = entry
                continue
            apps.append(entry)
    if not apps:
        # Fallback: surface whatever is currently active
        if _LAB_CONFIG is not None:
            name = _LAB_CONFIG.name
        else:
            config_dir_str = os.getenv("MAS_CONFIG_DIR", "")
            if config_dir_str:
                cfg_path = Path(config_dir_str)
                # configs/ or overlays/ sits inside the use-case folder; use parent name
                name = cfg_path.parent.name if cfg_path.name in ("configs", "overlays") else cfg_path.name
            else:
                name = "default"
        apps.append({"id": name, "name": name, "lab_config": os.getenv("MAS_LAB_CONFIG", "")})
    return apps


def _build_topology_from_config(config: Dict[str, Any]) -> Dict[str, Any]:
    """Derive static MAS topology (nodes + edges) from a config dict.

    Rules:
    - One node per agent + synthetic ``user`` node.
    - One LLM node per unique model; agents connect to their LLM.
    - One tool node per unique tool name (from spec_tools refs); agents
      connect to any tool they declare.
    - A2A edges: user→entry_agent and orchestrator↔specialists.
    """
    mas = config.get("mas", {})
    agents = config.get("agents", [])
    entry_agent = mas.get("entry_agent", "")

    nodes: List[Dict[str, Any]] = [{"id": "user", "type": "user", "label": "User"}]
    edges: List[Dict[str, Any]] = []

    seen_llm: Dict[str, str] = {}   # model_string → llm node id
    seen_tool: set = set()          # tool_id strings already added as nodes

    for agent in agents:
        agent_id = agent["id"]
        nodes.append({
            "id": agent_id,
            "type": "agent",
            "label": agent.get("name", agent_id),
            "pattern": agent.get("pattern_framework", "react"),
            "llm_model": agent.get("llm_model", ""),
        })

        # LLM node: one per unique model, shared across agents
        model = agent.get("llm_model", "")
        if model:
            if model not in seen_llm:
                safe = re.sub(r"[^a-z0-9]", "_", model.lower())[:24]
                llm_id = "llm:" + safe
                short = model.split("/")[-1]  # e.g. "gemini-3-pro-preview"
                nodes.append({"id": llm_id, "type": "llm", "label": short})
                seen_llm[model] = llm_id
            edges.append({"from": agent_id, "to": seen_llm[model], "type": "llm"})

        # Tool nodes: extracted from spec_tools[].ref filename stem
        for tool_spec in agent.get("spec_tools", []):
            ref = tool_spec.get("ref", "")
            if not ref:
                continue
            fname = Path(ref).name
            # "get_metrics.tool.yaml" → "get_metrics"
            tool_id = fname.split(".")[0]
            if tool_id not in seen_tool:
                label = tool_id.replace("_", " ")
                nodes.append({"id": tool_id, "type": "tool", "label": label})
                seen_tool.add(tool_id)
            edges.append({"from": agent_id, "to": tool_id, "type": "tool"})

    # A2A edges
    if entry_agent:
        edges.append({"from": "user", "to": entry_agent, "type": "a2a"})
        for agent in agents:
            other_id = agent["id"]
            if other_id != entry_agent:
                edges.append({"from": entry_agent, "to": other_id, "type": "a2a"})
                edges.append({"from": other_id, "to": entry_agent, "type": "a2a"})

    return {"nodes": nodes, "edges": edges, "entry_agent": entry_agent}


class ControllerHandler(SimpleHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        print(f"[DEBUG] do_GET called with path: {self.path}")
        try:
            backend = INFRA
            print(f"[DEBUG] infra manager initialized")
        except Exception as e:
            print(f"[ERROR] Failed to get backend: {e}")
            self.send_error(500, f"Backend error: {e}")
            return
        if self.path == "/api/health":
            data = json.dumps({"status": "ok"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        if self.path == "/api/topology":
            # Return the static MAS topology derived from the current config.
            # This is called once on UI load to pre-populate the graph.
            config_dir = Path(os.getenv("MAS_CONFIG_DIR", ""))
            scenario = os.getenv("MAS_SCENARIO", "baseline")
            if not config_dir.is_absolute():
                config_dir = REPO_ROOT / config_dir
            try:
                from mas.lab.lab.config import load_scenario_config
                cfg, _ = load_scenario_config(config_dir, scenario)
                topology = _observability_topology_payload(
                    _build_topology_from_config(cfg),
                    _read_current_run_id(REPO_ROOT),
                )
            except Exception:
                topology = _observability_topology_payload({"nodes": [], "edges": [], "entry_agent": ""})
            data = json.dumps(topology).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path.startswith("/api/events"):
            # Per-run event feed: default to current run, or accept ?run_id=...
            _, _, query = self.path.partition("?")
            params = {}
            if query:
                for pair in query.split("&"):
                    key, _, value = pair.partition("=")
                    if key:
                        params[key] = value
            run_id = params.get("run_id") or _read_current_run_id(REPO_ROOT)
            limit = int(os.getenv("UI_FEED_LIMIT", "200"))
            events = _observability_events_payload(run_id, limit)
            data = json.dumps(events).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path == "/api/metrics":
            endpoint = os.getenv("METRICS_ENDPOINT", "").strip()
            if endpoint:
                try:
                    with _urllib_request.urlopen(f"{endpoint.rstrip('/')}/metrics") as resp:
                        data = resp.read()
                except Exception:
                    data = b"{}"
            else:
                run_id = _read_current_run_id(REPO_ROOT)
                data = json.dumps(_observability_metrics_payload(run_id)).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path == "/api/datasets" or self.path.startswith("/api/dataset"):
            _parsed = _urlparse(self.path)
            _params = _parse_qs(_parsed.query)
            dataset_env = os.getenv("UI_DATASET_PATH", "").strip()
            if dataset_env:
                _base = Path(dataset_env).expanduser()
                if not _base.is_absolute():
                    _base = REPO_ROOT / _base
            else:
                _base = REPO_ROOT / "examples/incident-triage/datasets/benchmark.yaml"
            _datasets_dir = _base.parent

            if _parsed.path == "/api/datasets":
                # List all dataset YAML files in the same directory
                import yaml as _ds_yaml_list
                _entries: list = []
                if _datasets_dir.is_dir():
                    for _f in sorted(_datasets_dir.glob("*.yaml")):
                        try:
                            _p = _ds_yaml_list.safe_load(_f.read_text(encoding="utf-8"))
                            if isinstance(_p, dict) and _p.get("kind") == "Dataset":
                                _name = (_p.get("metadata") or {}).get("display_name") or _f.stem
                            else:
                                _name = (_p or {}).get("dataset", _f.stem) if isinstance(_p, dict) else _f.stem
                            _entries.append({"name": _name, "file": _f.name})
                        except Exception:
                            _entries.append({"name": _f.stem, "file": _f.name})
                if not _entries:
                    _entries.append({"name": _base.stem, "file": _base.name})
                data = json.dumps({"datasets": _entries}).encode("utf-8")
            else:
                # Load a specific dataset file (or default)
                _file_name = _params.get("file", [None])[0]
                _dataset_path = (_datasets_dir / _file_name) if _file_name else _base
                # Prevent path traversal: resolve and ensure within datasets dir
                _dataset_path = _dataset_path.resolve()
                if not _dataset_path.is_relative_to(_datasets_dir.resolve()):
                    self.send_error(403, "Forbidden")
                    return
                if not _dataset_path.exists():
                    _dataset_path = _base
                _dataset_name = ""
                if _dataset_path.exists():
                    import yaml as _ds_yaml
                    _payload = _ds_yaml.safe_load(_dataset_path.read_text(encoding="utf-8"))
                    if isinstance(_payload, dict):
                        items = _payload.get("items", [])
                        _dataset_name = _payload.get("dataset", _dataset_path.stem)
                    else:
                        items = _payload or []
                        _dataset_name = _dataset_path.stem
                else:
                    items = []
                data = json.dumps({"items": items, "dataset": _dataset_name}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path == "/api/scenarios":
            config_dir = Path(os.getenv("MAS_CONFIG_DIR", "examples/incident-triage/configs"))
            if not config_dir.is_absolute():
                config_dir = REPO_ROOT / config_dir
            data = json.dumps({"scenarios": _list_scenarios(config_dir)}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path == "/api/apps":
            # Return all discoverable lab configs under cognitive-mas/ so the UI
            # can populate the app selector with real names.
            apps = _discover_apps(REPO_ROOT)
            data = json.dumps({"apps": apps}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path == "/api/capabilities":
            data = json.dumps({"control": True, "backend": "local"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path == "/api/service-status":
            # Summarize controller-managed services for the UI status dropdown.
            overall, services, recovery = _service_status(os.environ.copy())
            data = json.dumps({"overall": overall, "services": services, "recovery": recovery}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path == "/api/startup-status":
            data = json.dumps(STARTUP_STATUS).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        # ----------------------------------------------------------------
        # KG snapshot endpoints (served from the in-memory KGStore)
        # GET /api/kg/snapshot  — current KG state
        # GET /api/kg/timeline  — ordered event log for the scrubber
        # GET /api/kg/at?t=<ts> — KG state at a given wall-clock timestamp
        # ----------------------------------------------------------------
        if self.path == "/api/kg/snapshot":
            data = json.dumps(_observability_kg_snapshot()).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path == "/api/kg/timeline":
            data = json.dumps(_observability_kg_timeline()).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path.startswith("/api/kg/at"):
            _, _, query = self.path.partition("?")
            params: Dict[str, str] = {}
            for pair in query.split("&"):
                k, _, v = pair.partition("=")
                if k:
                    params[k] = v
            try:
                ts_req = float(params.get("t", "0"))
            except ValueError:
                ts_req = 0.0
            data = json.dumps(_observability_kg_at(ts_req)).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        if self.path == "/api/status":
            run_id = _read_current_run_id(REPO_ROOT)
            is_running = INFRA.is_running()
            scenario = None
            if run_id:
                meta = _read_run_metadata(REPO_ROOT, run_id)
                scenario = meta.get("scenario")
            # Prefer LabConfig name (e.g. "sre-triage") over the raw directory
            # stem so the UI shows a clean human-readable app name.
            if _LAB_CONFIG is not None:
                project = _LAB_CONFIG.name
            else:
                config_dir_str = os.getenv("MAS_CONFIG_DIR", "")
                project = ""
                if config_dir_str:
                    cfg_path = Path(config_dir_str)
                    # configs/ or overlays/ sits inside the use-case folder; use parent name
                    project = cfg_path.parent.name if cfg_path.name in ("configs", "overlays") else cfg_path.name

            payload = {
                "running": is_running,
                "run_id": run_id,
                "scenario": scenario,
                "project": project,
            }
            data = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        return super().do_GET()

    def do_POST(self) -> None:  # noqa: N802
        if self.path == "/api/recover":
            env = os.environ.copy()
            try:
                cfg_dir = Path(env.get("MAS_CONFIG_DIR", ""))
                scen = env.get("MAS_SCENARIO", "baseline")
                if cfg_dir.is_dir():
                    from mas.lab.lab.config import load_scenario_config
                    INFRA.ensure(load_scenario_config(cfg_dir, scen)[0])
            except Exception:
                pass
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"status": "ok"}).encode("utf-8"))
            return

        if self.path == "/api/stop":
            INFRA.stop_run()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"status": "stopped"}).encode("utf-8"))
            return

        if self.path == "/api/interrupt":
            run_id = _read_current_run_id(REPO_ROOT)
            if run_id:
                run_root = _run_output_dir(REPO_ROOT, run_id)
                # 1. Clear inbox
                inbox = run_root / "inbox"
                if inbox.exists():
                    for f in inbox.glob("*.json"):
                        try:
                            f.unlink()
                        except Exception:
                            pass
                # 2. Set abort signal
                (run_root / "abort.signal").write_text("", encoding="utf-8")
                
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"status": "interrupted"}).encode("utf-8"))
                return
            self.send_response(404)
            self.end_headers()
            return

        if self.path not in {"/api/run", "/api/scenario"}:
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b"{}"
        payload = json.loads(raw.decode("utf-8"))
        scenario = payload.get("scenario") or os.getenv("MAS_SCENARIO", "baseline")
        user_model = payload.get("user_model", "manual")
        config_dir = Path(os.getenv("MAS_CONFIG_DIR", "examples/incident-triage/configs"))
        if not config_dir.is_absolute():
            config_dir = REPO_ROOT / config_dir

        if self.path == "/api/scenario":
            run_id = str(uuid.uuid4())
            run_root = _run_output_dir(REPO_ROOT, run_id)
            _ensure_run_dirs(run_root)
            _write_current_run_id(REPO_ROOT, run_id)
            _write_run_metadata(run_root, scenario, prompt=None)

            env = os.environ.copy()
            env["MAS_SCENARIO"] = scenario
            env["MAS_USER_MODEL"] = user_model
            env["UI_RUN_ID"] = run_id
            env["UI_RUN_ID_FILE"] = str(_current_run_id_path(REPO_ROOT))
            env["RUN_OUTPUT_DIR"] = str(run_root)
            env["MAS_TELEMETRY_PATH"] = str(run_root / "traces" / "events.jsonl")
            # Use directory-based UI_FEED_PATH so all emitters write under output/<run_id>/logs/ui_feed.jsonl
            env["UI_FEED_PATH"] = str(_run_root(REPO_ROOT))

            INFRA.stop_run()
            _OBS_PIPELINE.reset(run_id)
            feed = env.get("UI_FEED_PATH", "")
            if feed:
                _path = Path(feed).expanduser()
                if _path.suffix == ".jsonl" and _path.exists():
                    _path.write_text("", encoding="utf-8")
            with _ENV_LOCK:
                os.environ.update(env)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"status": "ok", "run_id": run_id}).encode("utf-8"))
            return

        if INFRA.is_running():
            # If session is running and we have a prompt, treat it as a message to the agent
            prompt = payload.get("prompt", "").strip()
            if prompt:
                run_id = _read_current_run_id(REPO_ROOT)
                if run_id:
                    run_root = _run_output_dir(REPO_ROOT, run_id)
                    inbox = run_root / "inbox"
                    inbox.mkdir(exist_ok=True, parents=True)
                    msg_file = inbox / f"msg_{time.time_ns()}.json"
                    msg_file.write_text(json.dumps({"prompt": prompt, "timestamp": time.time()}), encoding="utf-8")
                    
                    # Log event so UI sees the bubbles immediately
                    _append_observability_event(run_root, {
                        "type": "user_input", 
                        "agent_id": "user",
                        "content": prompt,
                        "timestamp": time.time()
                    })
                    
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({
                        "status": "sent", 
                        "detail": "message queued for agent",
                        "run_id": run_id
                    }).encode("utf-8"))
                    return

            self.send_response(409)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"status": "busy", "detail": "session already running"}).encode("utf-8"))
            return

        # Only block if critical error, not on warnings
        overall, _, _ = _service_status(os.environ.copy())
        if overall == "error":
            self.send_response(503)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"status": "unavailable", "detail": "critical services down"}).encode("utf-8"))
            return

        prompt = payload.get("prompt", "").strip()
        
        # We no longer strictly validate prompt for manual mode, as it can start in interactive mode
        # But if the user intended to run a specific prompt and forgot it, the UI should have caught it.
        # Server-side, we allow empty prompt (starts interactive session).
        
        run_id = str(uuid.uuid4())
        run_root = _run_output_dir(REPO_ROOT, run_id)
        _ensure_run_dirs(run_root)
        _write_current_run_id(REPO_ROOT, run_id)
        _write_run_metadata(run_root, scenario, prompt=prompt)

        entry_agent = _entry_agent_id(config_dir, scenario)
        if prompt:
            _append_observability_event(
                run_root,
                {
                    "type": "user_input",
                    "agent_id": entry_agent,
                    "content": prompt,
                    "timestamp": time.time(),
                },
            )

        env = os.environ.copy()
        env["MAS_PROMPT"] = prompt
        env["MAS_SCENARIO"] = scenario
        env["MAS_USER_MODEL"] = user_model
        env.setdefault("MCP_ENDPOINT", "http://127.0.0.1:19090")
        env.setdefault("OTEL_ENDPOINT", _default_otel_endpoint(env))
        env["UI_RUN_ID"] = run_id
        env["UI_RUN_ID_FILE"] = str(_current_run_id_path(REPO_ROOT))
        env["RUN_OUTPUT_DIR"] = str(run_root)
        env["MAS_TELEMETRY_PATH"] = str(run_root / "traces" / "events.jsonl")
        env["UI_FEED_PATH"] = str(_run_root(REPO_ROOT))

        INFRA.stop_run()
        _OBS_PIPELINE.reset(run_id)
        feed2 = env.get("UI_FEED_PATH", "")
        if feed2:
            _p2 = Path(feed2).expanduser()
            if _p2.suffix == ".jsonl" and _p2.exists():
                _p2.write_text("", encoding="utf-8")
        with _ENV_LOCK:
            os.environ.update({
                "UI_RUN_ID": run_id,
                "UI_RUN_ID_FILE": env["UI_RUN_ID_FILE"],
                "UI_FEED_PATH": env["UI_FEED_PATH"],
                "RUN_OUTPUT_DIR": env["RUN_OUTPUT_DIR"],
                "MAS_TELEMETRY_PATH": env["MAS_TELEMETRY_PATH"],
                "MAS_PROMPT": env.get("MAS_PROMPT", ""),
                "MAS_SCENARIO": env.get("MAS_SCENARIO", scenario),
            })
        try:
            from mas.lab.lab.config import load_scenario_config
            mas_cfg, _ = load_scenario_config(config_dir, scenario)
            _write_overlay_sidecar(mas_cfg, config_dir)
            INFRA.run(mas_cfg, config_dir, scenario)
        except RuntimeError as exc:
            self.send_response(501)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"status": "error", "detail": str(exc)}).encode("utf-8"))
            return

        self.send_response(202)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"status": "queued", "run_id": run_id}).encode("utf-8"))


def _kg_watcher_thread() -> None:
    """Background daemon thread: reads traces/events.jsonl into the canonical pipeline.

    Runs every 300 ms. On run change, resets the in-memory normalized event
    list and KG, then resumes from byte 0 of the new trace file.
    """
    while True:
        try:
            run_id = _read_current_run_id(REPO_ROOT)
            if run_id:
                _sync_observability_pipeline(run_id)
        except Exception:
            pass
        import time as _t
        _t.sleep(0.3)


async def ws_events() -> None:
    try:
        import websockets
    except ImportError:
        # websockets not installed — block forever so serve_ui() keeps running
        await asyncio.Future()
        return

    async def handler(websocket):
        last_size = 0
        last_run_id: str | None = None
        while True:
            run_id = _read_current_run_id(REPO_ROOT)
            if run_id != last_run_id:
                last_run_id = run_id
                last_size = 0
            if run_id:
                feed_path = _run_feed_path(REPO_ROOT, run_id)
                if feed_path.exists():
                    with feed_path.open("r", encoding="utf-8") as handle:
                        handle.seek(last_size)
                        for line in handle:
                            if line.strip():
                                await websocket.send(line)
                        last_size = handle.tell()
            await asyncio.sleep(0.5)

    port = int(os.getenv("UI_WS_PORT", "8091"))
    try:
        async with websockets.serve(handler, os.getenv("UI_HOST", "127.0.0.1"), port):
            await asyncio.Future()
    except OSError as exc:
        print(f"[warn] WebSocket server could not bind to port {port}: {exc}")
        print("[warn] Live event feed will be unavailable — UI will still serve.")
        await asyncio.Future()


def start_services(env: Dict[str, str], config: dict | None = None) -> None:
    """Start infra services derived from MAS config and update startup status."""
    global STARTUP_STATUS
    STARTUP_STATUS = {
        "phase": "starting_services",
        "progress": 0,
        "total_services": 0,
        "started_services": [],
        "message": "Starting infrastructure services...",
    }
    os.environ.update(env)
    if config:
        INFRA.start(config)
    names = INFRA.service_names()
    STARTUP_STATUS = {
        "phase": "complete",
        "progress": 100,
        "total_services": len(names),
        "started_services": names,
        "message": "All services started successfully",
    }


def stop_services() -> None:
    """Stop infra services."""
    INFRA.stop()


def serve_ui() -> ThreadingHTTPServer:
    """Start the UI HTTP server and return the server instance."""
    os.chdir(UI_ROOT)
    host = os.getenv("UI_HOST", "127.0.0.1")
    port = int(os.getenv("UI_PORT", "8088"))
    return ThreadingHTTPServer((host, port), ControllerHandler)


def main() -> None:
    """Configure environment defaults, start services, and run the UI server."""
    env = os.environ.copy()
    if not env.get("OPENAI_API_KEY"):
        secrets_path = Path("~/.secrets/litellm").expanduser()
        secrets = _load_env_file(secrets_path)
        api_key = secrets.get("OPENAI_API_KEY") or secrets.get("LITELLM_API_KEY")
        if api_key:
            env["OPENAI_API_KEY"] = api_key
    env.setdefault("UI_FEED_PATH", str(_lab_output()))
    env.setdefault("UI_RUN_ID_FILE", str(_lab_output() / "current_run_id.txt"))
    env.setdefault("UI_DATASET_PATH", "examples/incident-triage/datasets/benchmark.yaml")
    env.setdefault("MAS_CONFIG_DIR", "examples/incident-triage/configs")
    env.setdefault("MAS_SCENARIO", "baseline")
    env.setdefault("MAS_LLM_MODE", "live")
    env.setdefault("MAS_LLM_CACHE_PATH", "artifacts/llm_cache.json")
    env.setdefault("MAS_LLM_SERVER_ENABLED", "false")
    env.setdefault("MOCK_LLM_PORT", "12000")
    env.setdefault("MAS_LLM_ENABLED", "true")
    env.setdefault("MAS_MOCK_MODE", "none")
    env.setdefault("OTEL_MITM_ENABLED", "false")
    env.setdefault("OTEL_MITM_UPSTREAM", "http://127.0.0.1:4318")
    env.setdefault("UI_RUN_ID", str(uuid.uuid4()))
    env.setdefault("CONTROLLER_BACKEND", "local")

    feed_path = Path(env["UI_FEED_PATH"]).expanduser()
    if not feed_path.is_absolute():
        feed_path = REPO_ROOT / feed_path
    env["UI_FEED_PATH"] = str(feed_path)

    run_id_file = Path(env["UI_RUN_ID_FILE"]).expanduser()
    if not run_id_file.is_absolute():
        run_id_file = REPO_ROOT / run_id_file
    env["UI_RUN_ID_FILE"] = str(run_id_file)

    # Persist an initial run id so shared services can tag events.
    _write_current_run_id(REPO_ROOT, env["UI_RUN_ID"])

    env.setdefault("OTEL_ENDPOINT", _default_otel_endpoint(env))
    os.environ.update(env)

    # Load LabConfig if a lab-config.yaml path is provided via MAS_LAB_CONFIG.
    # This populates _LAB_CONFIG so that /api/scenarios returns the declared
    # scenario list instead of a raw filesystem listing.
    global _LAB_CONFIG
    lab_config_path_str = os.environ.get("MAS_LAB_CONFIG", "").strip()
    if lab_config_path_str:
        lab_config_path = Path(lab_config_path_str)
        if lab_config_path.exists():
            try:
                from mas.lab.lab.config import LabConfig
                _LAB_CONFIG = LabConfig.from_yaml(lab_config_path)
                print(f"[lab] Loaded LabConfig '{_LAB_CONFIG.name}' from {lab_config_path}")
                # Let the LabConfig drive the MAS configs dir and default scenario.
                if _LAB_CONFIG.mas:
                    env.setdefault("MAS_CONFIG_DIR", str(_LAB_CONFIG.mas.configs_dir))
                    env.setdefault("MAS_SCENARIO", _LAB_CONFIG.mas.base_scenario)
                if _LAB_CONFIG.dataset:
                    # Override the early default — LabConfig dataset always wins.
                    env["UI_DATASET_PATH"] = str(_LAB_CONFIG.dataset)
                os.environ.update(env)
            except Exception as exc:
                print(f"[lab] Warning: failed to load LabConfig from {lab_config_path}: {exc}")

    config_dir = Path(env["MAS_CONFIG_DIR"])
    if not config_dir.is_absolute():
        config_dir = REPO_ROOT / config_dir
    try:
        from mas.lab.lab.config import load_scenario_config
        mas_config, _ = load_scenario_config(config_dir, env["MAS_SCENARIO"])
    except Exception:
        mas_config = {}
    start_services(env, mas_config)

    server = serve_ui()
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()

    # Start KG watcher daemon thread (normalize JSONL → KGStore patches)
    kg_thread = Thread(target=_kg_watcher_thread, daemon=True, name="kg-watcher")
    kg_thread.start()

    try:
        asyncio.run(ws_events())
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        stop_services()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "stop":
        stop_services()
    else:
        main()
