"""CatalogueRegistry — manages services from the built-in service catalogue.

Each service in the catalogue lives at ``catalogue/{name}/``:
  - ``service.yaml``       — spec (description, env, auth, health_check)
  - ``docker-compose.yml`` — Docker Compose file used to start the container

Env vars are injected into the current *process* environment after start so
that subsequent code (e.g. neo4j driver defaults) picks them up transparently.
They are restored to their previous values after ``stop()``.

Usage::

    from mas.lab.services import CatalogueRegistry

    reg = CatalogueRegistry()
    print(reg.available())          # ['neo4j', 'otel-collector', ...]

    reg.start("neo4j")              # starts container, sets NEO4J_* env vars
    # ... run workload ...
    reg.stop("neo4j")               # stops container, restores env vars

    # Or as context manager:
    with CatalogueRegistry().service("neo4j"):
        ...
"""
from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Optional

import yaml

from mas.lab.services.auth import resolve_auth

logger = logging.getLogger(__name__)

_CATALOGUE_DIR = Path(__file__).parent / "catalogue"
_COMPOSE_PROJECT_PREFIX = "mas-lab-cat"


class CatalogueRegistry:
    """Manages the lifecycle of catalogue services via Docker Compose.

    Args:
        env_file: Path to a ``.env`` file for secret resolution.
                  Auto-discovered from CWD upwards when not provided.
    """

    def __init__(self, env_file: Optional[Path] = None) -> None:
        self._env_file = env_file
        self._started: set[str] = set()
        # Maps service name → {env_var: previous_value_or_None}
        self._prev_env: dict[str, dict[str, Optional[str]]] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def available(self) -> list[str]:
        """Names of all services present in the built-in catalogue."""
        return sorted(
            d.name
            for d in _CATALOGUE_DIR.iterdir()
            if d.is_dir() and (d / "service.yaml").exists()
        )

    def start(self, name: str) -> bool:
        """Start a catalogue service.  Returns True on success or if already running."""
        spec = self._load_spec(name)
        if spec is None:
            return False
        if self._is_running(name):
            logger.info("Service %r already running — applying env vars", name)
            self._apply_env(name, spec)
            self._started.add(name)
            return True
        return self._compose_up(name, spec)

    def stop(self, name: str) -> bool:
        """Stop a catalogue service and restore env vars.  Returns True on success."""
        spec = self._load_spec(name)
        if spec is None:
            return False
        return self._compose_down(name)

    def status(self, name: str) -> dict[str, Any]:
        """Return ``{running, healthy, container}`` for a catalogue service."""
        spec = self._load_spec(name)
        if spec is None:
            return {"running": False, "healthy": None, "error": "not in catalogue"}
        running = self._is_running(name)
        healthy: Optional[bool] = None
        if running:
            hc_url = (spec.get("health_check") or {}).get("url", "")
            hc_timeout = int((spec.get("health_check") or {}).get("timeout", 15))
            if hc_url:
                healthy = self._health_check(hc_url, hc_timeout)
        return {
            "running": running,
            "healthy": healthy,
            "container": f"{_COMPOSE_PROJECT_PREFIX}-{name}",
        }

    @contextmanager
    def service(self, name: str):
        """Context manager: start service on enter, stop on exit."""
        ok = self.start(name)
        if not ok:
            raise RuntimeError(f"Failed to start catalogue service {name!r}")
        try:
            yield self
        finally:
            self.stop(name)

    # ------------------------------------------------------------------
    # Internal: spec loading
    # ------------------------------------------------------------------

    def _load_spec(self, name: str) -> Optional[dict]:
        """Load and return the service.yaml spec for a catalogue entry."""
        spec_file = _CATALOGUE_DIR / name / "service.yaml"
        if not spec_file.exists():
            logger.warning(
                "Service %r not found in catalogue. Available: %s",
                name, self.available(),
            )
            return None
        with open(spec_file, encoding="utf-8") as f:
            return yaml.safe_load(f) or {}

    def _compose_file(self, name: str) -> Path:
        return _CATALOGUE_DIR / name / "docker-compose.yml"

    def _project(self, name: str) -> str:
        return f"{_COMPOSE_PROJECT_PREFIX}-{name}"

    # ------------------------------------------------------------------
    # Internal: env handling
    # ------------------------------------------------------------------

    def _resolve_env(self, name: str, spec: dict) -> dict[str, str]:
        """Merge static env values + resolved auth secrets."""
        env: dict[str, str] = {k: str(v) for k, v in (spec.get("env") or {}).items()}
        auth_spec = spec.get("auth") or {}
        if auth_spec:
            try:
                secrets = resolve_auth(auth_spec, self._env_file)
                env.update(secrets)
            except ValueError as exc:
                logger.warning("Auth resolution for service %r: %s", name, exc)
        return env

    def _apply_env(self, name: str, spec: dict) -> None:
        """Inject resolved env vars into the process; save previous values."""
        resolved = self._resolve_env(name, spec)
        prev: dict[str, Optional[str]] = {}
        for k, v in resolved.items():
            prev[k] = os.environ.get(k)
            os.environ[k] = v
            logger.debug("env set: %s=***" if "PASSWORD" in k or "SECRET" in k else "env set: %s=%s", k, v)
        self._prev_env[name] = prev

    def _restore_env(self, name: str) -> None:
        """Restore env vars to their pre-start state."""
        for k, prev in (self._prev_env.pop(name, None) or {}).items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev

    # ------------------------------------------------------------------
    # Internal: docker compose lifecycle
    # ------------------------------------------------------------------

    def _preflight(self, name: str) -> bool:
        """Check compose file exists and Docker daemon is reachable."""
        cf = self._compose_file(name)
        if not cf.exists():
            logger.warning("No docker-compose.yml for catalogue service %r", name)
            return False
        result = subprocess.run(["docker", "info"], capture_output=True)
        if result.returncode != 0:
            logger.warning("Docker daemon not reachable — cannot start service %r", name)
            return False
        return True

    def _compose_up(self, name: str, spec: dict) -> bool:
        if not self._preflight(name):
            return False
        resolved_env = self._resolve_env(name, spec)
        compose_env = {**os.environ, **resolved_env}
        logger.info("Starting catalogue service %r …", name)
        result = subprocess.run(
            [
                "docker", "compose",
                "-p", self._project(name),
                "-f", str(self._compose_file(name)),
                "up", "-d", "--wait",
            ],
            env=compose_env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            logger.warning(
                "docker compose up for %r failed (exit %d):\n%s",
                name, result.returncode, result.stderr[:600],
            )
            return False
        self._apply_env(name, spec)
        self._started.add(name)
        logger.info("Service %r started", name)
        return True

    def _compose_down(self, name: str) -> bool:
        cf = self._compose_file(name)
        if not cf.exists():
            return True
        logger.info("Stopping catalogue service %r …", name)
        result = subprocess.run(
            [
                "docker", "compose",
                "-p", self._project(name),
                "-f", str(cf),
                "down",
            ],
            capture_output=True,
        )
        self._restore_env(name)
        self._started.discard(name)
        if result.returncode != 0:
            logger.warning("docker compose down for %r failed (exit %d)", name, result.returncode)
            return False
        logger.info("Service %r stopped", name)
        return True

    def _is_running(self, name: str) -> bool:
        """True if the compose stack has at least one running container."""
        cf = self._compose_file(name)
        if not cf.exists():
            return False
        result = subprocess.run(
            [
                "docker", "compose",
                "-p", self._project(name),
                "-f", str(cf),
                "ps", "--services", "--filter", "status=running",
            ],
            capture_output=True,
            text=True,
        )
        return bool(result.stdout.strip())

    def _health_check(self, url: str, timeout: int = 15) -> bool:
        """True if the HTTP health endpoint returns 2xx."""
        from urllib.request import urlopen
        from urllib.error import URLError
        try:
            resp = urlopen(url, timeout=min(timeout, 5))
            return 200 <= resp.status < 300
        except (URLError, OSError):
            return False


# ---------------------------------------------------------------------------
# Workspace service spec helpers — read config/services/<name>.yaml
# ---------------------------------------------------------------------------

_WS_SPEC_FILENAME = "service"


def _find_workspace_root() -> Path:
    """Walk up from CWD until config/services/ is found."""
    for candidate in [Path.cwd(), *Path.cwd().parents]:
        if (candidate / "config" / "services").is_dir():
            return candidate
    return Path.cwd()


def _workspace_services_dir() -> Path:
    return _find_workspace_root() / "config" / "services"


def load_workspace_service_spec(name: str) -> Optional[dict]:
    """Load config/services/<name>.yaml from the workspace root.  None if absent."""
    path = _workspace_services_dir() / f"{name}.yaml"
    if not path.exists():
        return None
    return yaml.safe_load(path.read_text()) or {}


def list_workspace_services() -> list[str]:
    """Names of all declared services in config/services/."""
    d = _workspace_services_dir()
    if not d.exists():
        return []
    return sorted(p.stem for p in d.glob("*.yaml"))


def _workspace_env_key(name: str) -> str:
    return f"workspace:{name}"


def _workspace_env_spec(spec: dict) -> dict[str, Any]:
    return {"env": ((spec.get("spec") or {}).get("env") or {})}


# ---------------------------------------------------------------------------
# CatalogueRegistry.start_with_profile — local profile extension
# ---------------------------------------------------------------------------

# Monkey-patch CatalogueRegistry with a convenience method that reads
# the workspace spec to resolve catalogue name + COMPOSE_PROFILES before
# delegating to the normal start path.

def _catalogue_start_workspace(self: "CatalogueRegistry", name: str) -> bool:
    """Start a service using the workspace spec (config/services/<name>.yaml).

    Resolves catalogue entry name and optional docker-compose profile from
    the 'local' block of the workspace spec, then delegates to the normal
    CatalogueRegistry.start() machinery.
    """
    spec = load_workspace_service_spec(name)
    if spec is None:
        # Fall back to direct catalogue name
        return self.start(name)

    local_cfg = (spec.get("spec") or {}).get("local") or {}
    mode = local_cfg.get("mode", "docker-compose")

    if mode == "manual":
        self._apply_env(_workspace_env_key(name), _workspace_env_spec(spec))
        hc = (spec.get("spec") or {}).get("health_check") or {}
        hc_url = hc.get("url", "")
        hc_timeout = int(hc.get("timeout", 15))
        if hc_url:
            return self._health_check(hc_url, hc_timeout)
        return True

    catalogue_name = local_cfg.get("catalogue", name)
    compose_profile = local_cfg.get("profile")

    if compose_profile:
        prev = os.environ.get("COMPOSE_PROFILES")
        os.environ["COMPOSE_PROFILES"] = compose_profile
        try:
            ok = self.start(catalogue_name)
        finally:
            if prev is None:
                os.environ.pop("COMPOSE_PROFILES", None)
            else:
                os.environ["COMPOSE_PROFILES"] = prev
    else:
        ok = self.start(catalogue_name)

    # Also inject workspace-level env vars (e.g. CLICKHOUSE_HOST)
    if ok:
        self._apply_env(_workspace_env_key(name), _workspace_env_spec(spec))
    return ok


def _catalogue_stop_workspace(self: "CatalogueRegistry", name: str) -> bool:
    """Stop a workspace service using its local profile semantics."""
    spec = load_workspace_service_spec(name)
    if spec is None:
        return self.stop(name)

    local_cfg = (spec.get("spec") or {}).get("local") or {}
    mode = local_cfg.get("mode", "docker-compose")
    if mode == "manual":
        self._restore_env(_workspace_env_key(name))
        return True

    catalogue_name = local_cfg.get("catalogue", name)
    compose_profile = local_cfg.get("profile")

    prev = os.environ.get("COMPOSE_PROFILES")
    if compose_profile:
        os.environ["COMPOSE_PROFILES"] = compose_profile

    try:
        return self.stop(catalogue_name)
    finally:
        self._restore_env(_workspace_env_key(name))
        if compose_profile:
            if prev is None:
                os.environ.pop("COMPOSE_PROFILES", None)
            else:
                os.environ["COMPOSE_PROFILES"] = prev


def _catalogue_status_workspace(self: "CatalogueRegistry", name: str) -> dict[str, Any]:
    """Return local status for a workspace service.

    Resolves the workspace-local catalogue mapping first so services such as
    clickhouse can report status via their backing catalogue entry instead of
    being looked up by workspace name.
    """
    spec = load_workspace_service_spec(name)
    if spec is None:
        return self.status(name)

    local_cfg = (spec.get("spec") or {}).get("local") or {}
    if not local_cfg:
        return {
            "running": False,
            "healthy": None,
            "error": "no local profile configured",
        }

    mode = local_cfg.get("mode", "docker-compose")
    if mode == "manual":
        hc = (spec.get("spec") or {}).get("health_check") or {}
        hc_url = hc.get("url", "")
        hc_timeout = int(hc.get("timeout", 15))
        healthy = self._health_check(hc_url, hc_timeout) if hc_url else None
        info = {
            "running": bool(healthy) if healthy is not None else False,
            "healthy": healthy,
            "mode": "manual",
        }
        for key, raw in (spec.get("spec") or {}).get("env", {}).items():
            val = str(raw)
            if val.startswith("env:"):
                val = os.environ.get(val[4:], "")
            info.setdefault("env", {})[key] = val
        return info

    catalogue_name = local_cfg.get("catalogue", name)
    compose_profile = local_cfg.get("profile")

    prev = os.environ.get("COMPOSE_PROFILES")
    if compose_profile:
        os.environ["COMPOSE_PROFILES"] = compose_profile

    try:
        info = self.status(catalogue_name)
    finally:
        if compose_profile:
            if prev is None:
                os.environ.pop("COMPOSE_PROFILES", None)
            else:
                os.environ["COMPOSE_PROFILES"] = prev

    for key, raw in (spec.get("spec") or {}).get("env", {}).items():
        val = str(raw)
        if val.startswith("env:"):
            val = os.environ.get(val[4:], "")
        info.setdefault("env", {})[key] = val
    return info


CatalogueRegistry.start_workspace = _catalogue_start_workspace  # type: ignore[attr-defined]
CatalogueRegistry.stop_workspace = _catalogue_stop_workspace  # type: ignore[attr-defined]
CatalogueRegistry.status_workspace = _catalogue_status_workspace  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# KubeForwardRegistry — prod profile via kubectl port-forward
# ---------------------------------------------------------------------------

_KUBE_STATE_FILE = ".mas-lab-forwards.json"
_KUBE_LOG_DIR = ".mas-lab-forward-logs"

# Module-level registry of active port-forward processes.
# Required to keep Popen references alive across KubeForwardRegistry instances
# and to let the watchdog thread distinguish intentional stops from crashes.
_ACTIVE_FORWARDS: dict[str, "subprocess.Popen[bytes]"] = {}
_ACTIVE_FORWARDS_LOCK = threading.Lock()
_KUBE_AUTO_RESTART_BACKOFF = 5.0  # seconds between restart attempts


def _kube_log_path(state_path: Path, name: str) -> Path:
    log_dir = state_path.parent / _KUBE_LOG_DIR
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir / f"{name}.log"


def _watch_forward(name: str, proc: "subprocess.Popen[bytes]", state_path: Path, cmd: list) -> None:
    """Daemon thread: restart kubectl port-forward on unexpected exit.

    Exits silently when the process was stopped intentionally (i.e. the entry
    was removed from _ACTIVE_FORWARDS by stop() before the process died).
    """
    while True:
        rc = proc.wait()  # blocks until the process exits

        with _ACTIVE_FORWARDS_LOCK:
            # Intentional stop: stop() removed the entry before killing the PID.
            if _ACTIVE_FORWARDS.get(name) is not proc:
                return

        # Unexpected exit — capture stderr and update state
        stderr_text = ""
        try:
            stderr_text = _kube_log_path(state_path, name).read_text(
                encoding="utf-8", errors="replace"
            ).strip()
        except Exception:
            pass

        logger.warning(
            "kubectl port-forward for %r exited unexpectedly (rc=%d)%s "
            "— restarting in %.0fs",
            name, rc,
            f": {stderr_text[:300]}" if stderr_text else "",
            _KUBE_AUTO_RESTART_BACKOFF,
        )

        # Persist error in state file so the UI can display it
        _kube_state_set_error(state_path, name, stderr_text or f"exited with rc={rc}", rc)

        time.sleep(_KUBE_AUTO_RESTART_BACKOFF)

        # Check again: intentional stop may have arrived during the backoff
        with _ACTIVE_FORWARDS_LOCK:
            if _ACTIVE_FORWARDS.get(name) is not proc:
                return

        # Re-launch
        try:
            with open(_kube_log_path(state_path, name), "ab") as log_handle:
                new_proc: "subprocess.Popen[bytes]" = subprocess.Popen(
                    cmd,
                    stdout=log_handle,
                    stderr=log_handle,
                    start_new_session=True,
                )
        except Exception as exc:
            logger.error("Failed to restart kubectl port-forward for %r: %s", name, exc)
            _kube_state_set_error(state_path, name, f"restart failed: {exc}", None)
            with _ACTIVE_FORWARDS_LOCK:
                _ACTIVE_FORWARDS.pop(name, None)
            return

        # Brief liveness check for immediate failures
        time.sleep(1.5)
        if new_proc.poll() is not None:
            restart_stderr = _kube_log_path(state_path, name).read_text(
                encoding="utf-8", errors="replace"
            ).strip()
            logger.error(
                "kubectl port-forward restart for %r failed immediately: %s",
                name, restart_stderr,
            )
            _kube_state_set_error(state_path, name, restart_stderr or "restart exited immediately", None)
            with _ACTIVE_FORWARDS_LOCK:
                _ACTIVE_FORWARDS.pop(name, None)
            return

        # Restart successful — update PID in state and clear the error
        logger.info("kubectl port-forward for %r restarted (pid=%d)", name, new_proc.pid)
        try:
            if state_path.exists():
                state = json.loads(state_path.read_text())
                if name in state:
                    state[name].update({
                        "pid": new_proc.pid,
                        "last_error": None,
                        "last_exit_code": None,
                        "restarted_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    })
                    state_path.write_text(json.dumps(state, indent=2))
        except Exception:
            pass

        # Hand over watchdog ownership to the new process
        with _ACTIVE_FORWARDS_LOCK:
            if _ACTIVE_FORWARDS.get(name) is not proc:
                # An external stop arrived — terminate the newly-spawned process
                try:
                    new_proc.terminate()
                except Exception:
                    pass
                return
            _ACTIVE_FORWARDS[name] = new_proc

        proc = new_proc  # continue the loop watching the new process


def _kube_state_set_error(
    state_path: Path,
    name: str,
    error: str,
    exit_code: "int | None",
) -> None:
    """Update .mas-lab-forwards.json with error info for *name*."""
    try:
        if not state_path.exists():
            return
        state = json.loads(state_path.read_text())
        if name in state:
            state[name]["last_error"] = error
            state[name]["last_exit_code"] = exit_code
            state_path.write_text(json.dumps(state, indent=2))
    except Exception:
        pass


class KubeForwardRegistry:
    """Manages kubectl port-forward processes for workspace service specs.

    Service specs are read from ``config/services/<name>.yaml``.  Each spec
    must contain a ``spec.prod`` block with ``namespace``, ``service``, and
    ``ports`` fields.

    PIDs are tracked in ``.mas-lab-forwards.json`` at the workspace root so
    that ``stop()`` can terminate them across shell sessions.

    Usage::

        reg = KubeForwardRegistry()
        reg.start("neo4j")     # kubectl port-forward svc/neo4j -n claris 7687:7687
        reg.stop("neo4j")
        info = reg.status("neo4j")   # {running, healthy, pid, ...}
    """

    def __init__(self) -> None:
        self._state_path = _find_workspace_root() / _KUBE_STATE_FILE

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def available(self) -> list[str]:
        """Names of all workspace services that declare a prod block."""
        names = []
        for name in list_workspace_services():
            spec = load_workspace_service_spec(name)
            if spec and (spec.get("spec") or {}).get("prod"):
                names.append(name)
        return names

    def start(self, name: str) -> bool:
        """Launch kubectl port-forward for a workspace service.  Returns True on success.

        Raises:
            RuntimeError: if kubectl exits immediately with an error, or if
                kubectl is not found, or if the spec is missing required fields.
        """
        spec = load_workspace_service_spec(name)
        if spec is None:
            raise RuntimeError(f"No workspace spec for service {name!r}")

        prod_cfg = (spec.get("spec") or {}).get("prod")
        if not prod_cfg:
            raise RuntimeError(f"Service {name!r} has no 'prod' block in workspace spec")

        namespace   = prod_cfg.get("namespace", "default")
        k8s_svc     = prod_cfg.get("service")
        ports       = prod_cfg.get("ports", [])
        kubecontext = prod_cfg.get("kubecontext")  # None = current context

        if not k8s_svc:
            raise RuntimeError(f"Service {name!r} prod spec has no 'service' field")
        if not ports:
            raise RuntimeError(f"Service {name!r} prod spec has no 'ports'")

        port_args = [f"{p['local']}:{p['remote']}" for p in ports]
        cmd = ["kubectl", "port-forward"]
        if kubecontext:
            cmd += ["--context", kubecontext]
        cmd += ["--namespace", namespace, k8s_svc] + port_args

        logger.info("kubectl port-forward: %s", " ".join(cmd))
        log_path = _kube_log_path(self._state_path, name)
        try:
            with open(log_path, "ab") as log_handle:
                proc: "subprocess.Popen[bytes]" = subprocess.Popen(
                    cmd,
                    stdout=log_handle,
                    stderr=log_handle,
                    start_new_session=True,
                )
        except FileNotFoundError:
            raise RuntimeError("kubectl not found — install kubectl and configure kubeconfig") from None

        # Brief wait to catch immediate failures (e.g. service not found, no cluster)
        time.sleep(1.5)
        if proc.poll() is not None:
            stderr = log_path.read_text(encoding="utf-8", errors="replace").strip()
            raise RuntimeError(
                f"kubectl port-forward for {name!r} exited immediately"
                + (f": {stderr}" if stderr else "")
            )

        # Persist PID
        state = self._load_state()
        state[name] = {
            "mode":       "prod",
            "pid":        proc.pid,
            "service":    k8s_svc,
            "namespace":  namespace,
            "ports":      port_args,
            "log_path":   str(log_path),
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "last_error":      None,
            "last_exit_code":  None,
        }
        self._save_state(state)

        # Keep Popen reference alive at module level and launch watchdog
        with _ACTIVE_FORWARDS_LOCK:
            _ACTIVE_FORWARDS[name] = proc
        threading.Thread(
            target=_watch_forward,
            args=(name, proc, self._state_path, cmd),
            daemon=True,
            name=f"kube-fwd-watch:{name}",
        ).start()

        # Inject env vars
        for key, raw in (spec.get("spec") or {}).get("env", {}).items():
            val = str(raw)
            if val.startswith("env:"):
                val = os.environ.get(val[4:], "")
            os.environ[key] = val

        return True

    def stop(self, name: str) -> bool:
        """Kill the tracked kubectl port-forward process.  Returns True if killed."""
        # Remove from active forwards FIRST so the watchdog thread sees an
        # intentional stop and does not restart the process.
        with _ACTIVE_FORWARDS_LOCK:
            _ACTIVE_FORWARDS.pop(name, None)

        state = self._load_state()
        entry = state.get(name)
        if not entry:
            return False
        pid = entry.get("pid")
        killed = False
        if pid:
            try:
                os.killpg(os.getpgid(int(pid)), signal.SIGTERM)
                killed = True
            except ProcessLookupError:
                killed = True  # already gone
            except Exception as exc:
                logger.debug("kill pid %s: %s", pid, exc)
        state.pop(name, None)
        self._save_state(state)
        return killed

    def status(self, name: str) -> dict[str, Any]:
        """Return ``{running, healthy, pid, service, namespace}`` for a service."""
        state   = self._load_state()
        entry   = state.get(name) or {}
        pid     = entry.get("pid")
        running = False
        if pid:
            try:
                os.kill(int(pid), 0)
                running = True
            except ProcessLookupError:
                pass

        healthy: Optional[bool] = None
        if running:
            spec = load_workspace_service_spec(name)
            hc = (spec.get("spec") or {}).get("health_check") or {} if spec else {}
            url = hc.get("url")
            port = hc.get("port")
            if not url and port:
                url = f"http://localhost:{port}/"
            if url:
                from urllib.request import urlopen
                from urllib.error import URLError
                try:
                    with urlopen(url, timeout=2) as r:
                        healthy = r.status < 500
                except (URLError, OSError):
                    healthy = False

        return {
            "running":        running,
            "healthy":        healthy,
            "pid":            pid,
            "service":        entry.get("service"),
            "namespace":      entry.get("namespace"),
            "ports":          entry.get("ports", []),
            "last_error":     entry.get("last_error"),
            "last_exit_code": entry.get("last_exit_code"),
        }

    # ------------------------------------------------------------------
    # State persistence
    # ------------------------------------------------------------------

    def _load_state(self) -> dict:
        if self._state_path.exists():
            try:
                return json.loads(self._state_path.read_text())
            except Exception:
                return {}
        return {}

    def _save_state(self, state: dict) -> None:
        self._state_path.write_text(json.dumps(state, indent=2))
