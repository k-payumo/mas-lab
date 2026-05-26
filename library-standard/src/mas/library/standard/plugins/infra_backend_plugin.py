"""Infrastructure Backend Plugin — TypeA plugin for deployment backends.

Abstracts the infrastructure lifecycle (start/stop/health) so that the lab
can target different deployment backends without changing agent code:

    process    — local OS processes (default, no containers)
    docker     — Docker containers via the Docker API
    k8s        — Kubernetes pods via kubectl/client-python

Each backend implements the same ``InfraBackendContract`` interface:
    - ``start(service_spec)``  — provision the service
    - ``stop(service_id)``     — tear down the service
    - ``health(service_id)``   — check liveness
    - ``logs(service_id)``     — tail logs

The benchmark runner selects the backend from the flavour or experiment
configuration::

    flavour:
      infra:
        backend: docker        # or "process" (default) or "k8s"
        registry: ghcr.io/…    # container registry for docker/k8s

Usage::

    from .infra_backend_plugin import (
        ProcessBackend, DockerBackend, K8sBackend, create_backend,
    )

    backend = create_backend("docker", registry="ghcr.io/myorg")
    backend.start(ServiceSpec(name="mcp_server", image="mcp:latest", port=9090))
    backend.health("mcp_server")
    backend.stop("mcp_server")
"""
from __future__ import annotations

import logging
import os
import signal
import subprocess
import time
from abc import abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .core_plugins import TypeAPlugin

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Service specification
# ---------------------------------------------------------------------------

@dataclass
class ServiceSpec:
    """Declarative specification of an infrastructure service.

    Used by all backends to provision services in a backend-agnostic way.
    """

    name: str
    """Unique service identifier (e.g. ``mcp_server``, ``llm_mock``)."""

    command: Optional[List[str]] = None
    """Command to run for process backends (e.g. ``["python", "-m", "mcp"]``)."""

    image: Optional[str] = None
    """Container image for docker/k8s backends (e.g. ``ghcr.io/…/mcp:latest``)."""

    port: int = 0
    """Service port."""

    env: Dict[str, str] = field(default_factory=dict)
    """Environment variables for the service."""

    health_endpoint: str = ""
    """HTTP health check endpoint (e.g. ``/healthz``)."""

    readiness_timeout: float = 30.0
    """Maximum seconds to wait for the service to become ready."""

    resources: Optional[Dict[str, Any]] = None
    """Resource constraints (cpu, memory) for k8s backends."""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ServiceSpec":
        return cls(
            name=data["name"],
            command=data.get("command"),
            image=data.get("image"),
            port=int(data.get("port", 0)),
            env=data.get("env", {}),
            health_endpoint=data.get("health_endpoint", ""),
            readiness_timeout=float(data.get("readiness_timeout", 30.0)),
            resources=data.get("resources"),
        )


# ---------------------------------------------------------------------------
# Abstract backend contract
# ---------------------------------------------------------------------------

class InfraBackendPlugin(TypeAPlugin):
    """Abstract TypeA plugin for infrastructure lifecycle management.

    All backends subclass this and implement the four core operations.
    The plugin auto-registers in ``PluginRegistry`` via the TypeA MRO.
    """

    plugin_id = "_infra_backend_base"  # abstract — overridden by subclasses
    implements = ["infrastructure"]

    def __init__(self) -> None:
        super().__init__()
        self._services: Dict[str, Any] = {}  # name → backend-specific handle

    @abstractmethod
    def start(self, spec: ServiceSpec) -> None:
        """Provision and start a service."""

    @abstractmethod
    def stop(self, service_name: str) -> None:
        """Tear down a running service."""

    @abstractmethod
    def health(self, service_name: str) -> bool:
        """Check if a service is alive and responsive."""

    @abstractmethod
    def logs(self, service_name: str, lines: int = 50) -> str:
        """Return recent log output from the service."""

    def stop_all(self) -> None:
        """Gracefully stop all managed services."""
        for name in list(self._services.keys()):
            try:
                self.stop(name)
            except Exception as exc:
                logger.warning("[infra] Failed to stop %s: %s", name, exc)


# ---------------------------------------------------------------------------
# Process backend  (default — local OS processes)
# ---------------------------------------------------------------------------

class ProcessBackend(InfraBackendPlugin):
    """Run services as local OS processes.

    This is the default backend for development and CI. Services are started
    as subprocesses with stdout/stderr captured for log retrieval.
    """

    plugin_id = "infra_backend_process@v1"

    def start(self, spec: ServiceSpec) -> None:
        if spec.name in self._services:
            logger.warning("[infra:process] Service %s already running", spec.name)
            return
        if not spec.command:
            raise ValueError(f"ProcessBackend requires 'command' in ServiceSpec for {spec.name}")

        env = {**os.environ, **spec.env}
        proc = subprocess.Popen(
            spec.command,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        self._services[spec.name] = {"process": proc, "spec": spec}
        logger.info("[infra:process] Started %s (pid=%d)", spec.name, proc.pid)

        if spec.health_endpoint:
            self._wait_ready(spec)

    def stop(self, service_name: str) -> None:
        entry = self._services.pop(service_name, None)
        if entry is None:
            return
        proc = entry["process"]
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        logger.info("[infra:process] Stopped %s", service_name)

    def health(self, service_name: str) -> bool:
        entry = self._services.get(service_name)
        if entry is None:
            return False
        proc = entry["process"]
        return proc.poll() is None

    def logs(self, service_name: str, lines: int = 50) -> str:
        entry = self._services.get(service_name)
        if entry is None:
            return ""
        proc = entry["process"]
        if proc.stdout:
            # Read available output (non-blocking approach)
            try:
                output = proc.stdout.read1(65536)  # type: ignore[attr-defined]
                return output.decode("utf-8", errors="replace")[-lines * 200:]
            except Exception:
                return ""
        return ""

    def _wait_ready(self, spec: ServiceSpec) -> None:
        """Poll health endpoint until ready or timeout."""
        import urllib.error
        import urllib.request

        url = f"http://localhost:{spec.port}{spec.health_endpoint}"
        deadline = time.monotonic() + spec.readiness_timeout
        while time.monotonic() < deadline:
            try:
                urllib.request.urlopen(url, timeout=2)
                logger.info("[infra:process] %s ready at %s", spec.name, url)
                return
            except (urllib.error.URLError, OSError):
                time.sleep(0.5)
        logger.warning("[infra:process] %s not ready after %.0fs", spec.name, spec.readiness_timeout)


# ---------------------------------------------------------------------------
# Docker backend
# ---------------------------------------------------------------------------

class DockerBackend(InfraBackendPlugin):
    """Run services as Docker containers.

    Requires ``docker`` CLI on PATH. Uses ``docker run`` / ``docker stop``
    for simplicity (no Docker SDK dependency).
    """

    plugin_id = "infra_backend_docker@v1"

    def __init__(self, registry: str = "") -> None:
        super().__init__()
        self._registry = registry

    def start(self, spec: ServiceSpec) -> None:
        if spec.name in self._services:
            logger.warning("[infra:docker] Container %s already running", spec.name)
            return
        image = spec.image
        if not image:
            raise ValueError(f"DockerBackend requires 'image' in ServiceSpec for {spec.name}")
        if self._registry and "/" not in image:
            image = f"{self._registry}/{image}"

        cmd = [
            "docker", "run", "-d",
            "--name", spec.name,
            "--rm",
        ]
        if spec.port:
            cmd.extend(["-p", f"{spec.port}:{spec.port}"])
        for k, v in spec.env.items():
            cmd.extend(["-e", f"{k}={v}"])
        cmd.append(image)
        if spec.command:
            cmd.extend(spec.command)

        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if result.returncode != 0:
            raise RuntimeError(f"docker run failed for {spec.name}: {result.stderr}")
        container_id = result.stdout.strip()[:12]
        self._services[spec.name] = {"container_id": container_id, "spec": spec}
        logger.info("[infra:docker] Started %s (container=%s)", spec.name, container_id)

    def stop(self, service_name: str) -> None:
        entry = self._services.pop(service_name, None)
        if entry is None:
            return
        cid = entry["container_id"]
        subprocess.run(["docker", "stop", cid], capture_output=True, timeout=30)
        logger.info("[infra:docker] Stopped %s", service_name)

    def health(self, service_name: str) -> bool:
        entry = self._services.get(service_name)
        if entry is None:
            return False
        cid = entry["container_id"]
        result = subprocess.run(
            ["docker", "inspect", "--format", "{{.State.Running}}", cid],
            capture_output=True, text=True, timeout=10,
        )
        return result.stdout.strip() == "true"

    def logs(self, service_name: str, lines: int = 50) -> str:
        entry = self._services.get(service_name)
        if entry is None:
            return ""
        cid = entry["container_id"]
        result = subprocess.run(
            ["docker", "logs", "--tail", str(lines), cid],
            capture_output=True, text=True, timeout=10,
        )
        return result.stdout + result.stderr


# ---------------------------------------------------------------------------
# Kubernetes backend
# ---------------------------------------------------------------------------

class K8sBackend(InfraBackendPlugin):
    """Run services as Kubernetes pods.

    Requires ``kubectl`` on PATH and a valid kubeconfig. Creates ephemeral
    pods in the configured namespace (default: ``mas-lab``).
    """

    plugin_id = "infra_backend_k8s@v1"

    def __init__(self, namespace: str = "mas-lab", registry: str = "") -> None:
        super().__init__()
        self._namespace = namespace
        self._registry = registry

    def start(self, spec: ServiceSpec) -> None:
        if spec.name in self._services:
            logger.warning("[infra:k8s] Pod %s already exists", spec.name)
            return
        image = spec.image
        if not image:
            raise ValueError(f"K8sBackend requires 'image' in ServiceSpec for {spec.name}")
        if self._registry and "/" not in image:
            image = f"{self._registry}/{image}"

        # Build a minimal pod spec. In production this would use the
        # kubernetes client-python, but kubectl is more portable.
        env_args = []
        for k, v in spec.env.items():
            env_args.extend(["--env", f"{k}={v}"])

        cmd = [
            "kubectl", "run", spec.name,
            f"--namespace={self._namespace}",
            f"--image={image}",
            "--restart=Never",
            *env_args,
        ]
        if spec.port:
            cmd.append(f"--port={spec.port}")

        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if result.returncode != 0:
            raise RuntimeError(f"kubectl run failed for {spec.name}: {result.stderr}")
        self._services[spec.name] = {"spec": spec}
        logger.info("[infra:k8s] Created pod %s in %s", spec.name, self._namespace)

        if spec.readiness_timeout > 0:
            self._wait_ready(spec)

    def stop(self, service_name: str) -> None:
        entry = self._services.pop(service_name, None)
        if entry is None:
            return
        subprocess.run(
            ["kubectl", "delete", "pod", service_name,
             f"--namespace={self._namespace}", "--grace-period=10"],
            capture_output=True, timeout=30,
        )
        logger.info("[infra:k8s] Deleted pod %s", service_name)

    def health(self, service_name: str) -> bool:
        result = subprocess.run(
            ["kubectl", "get", "pod", service_name,
             f"--namespace={self._namespace}",
             "-o", "jsonpath={.status.phase}"],
            capture_output=True, text=True, timeout=10,
        )
        return result.stdout.strip() == "Running"

    def logs(self, service_name: str, lines: int = 50) -> str:
        result = subprocess.run(
            ["kubectl", "logs", service_name,
             f"--namespace={self._namespace}",
             f"--tail={lines}"],
            capture_output=True, text=True, timeout=10,
        )
        return result.stdout

    def _wait_ready(self, spec: ServiceSpec) -> None:
        """Wait for the pod to reach Running phase."""
        deadline = time.monotonic() + spec.readiness_timeout
        while time.monotonic() < deadline:
            if self.health(spec.name):
                logger.info("[infra:k8s] Pod %s is Running", spec.name)
                return
            time.sleep(1.0)
        logger.warning("[infra:k8s] Pod %s not ready after %.0fs", spec.name, spec.readiness_timeout)


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

_BACKEND_REGISTRY: Dict[str, type] = {
    "process": ProcessBackend,
    "docker": DockerBackend,
    "k8s": K8sBackend,
}


def create_backend(name: str, **kwargs: Any) -> InfraBackendPlugin:
    """Create an infrastructure backend by name.

    Args:
        name: Backend type — ``process``, ``docker``, or ``k8s``.
        **kwargs: Passed to the backend constructor (e.g. ``registry``, ``namespace``).

    Returns:
        An ``InfraBackendPlugin`` instance ready to manage services.
    """
    cls = _BACKEND_REGISTRY.get(name)
    if cls is None:
        raise ValueError(
            f"Unknown infra backend: {name!r}. "
            f"Available: {', '.join(_BACKEND_REGISTRY)}"
        )
    return cls(**kwargs)


def register_backend(name: str, cls: type) -> None:
    """Register a custom infrastructure backend."""
    _BACKEND_REGISTRY[name] = cls
