from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import List

from mas.lab import paths as _paths

PID_FILE = _paths.lab_output() / "demo_pids.json"


def _run_bg(cmd: List[str], env: dict) -> int:
    process = subprocess.Popen(cmd, env=env)
    return process.pid


def start() -> None:
    env = os.environ.copy()
    env.setdefault("UI_FEED_PATH", str(_paths.lab_output() / "ui_feed.jsonl"))
    env.setdefault("METRICS_ENDPOINT", "http://127.0.0.1:8090")
    env.setdefault("UI_DATASET_PATH", "examples/incident-triage/datasets/benchmark.json")
    env.setdefault("MAS_CONFIG_DIR", "examples/incident-triage/configs")
    env.setdefault("MCP_REGISTRY_PATH", "examples/incident-triage/mcp-registry.json")

    demo_mode = env.get("DEMO_MODE", "docker")
    use_docker = demo_mode != "local"

    if use_docker:
        subprocess.run(
            ["docker", "compose", "-f", "observability/docker-compose.yml", "up", "-d"],
            check=True,
        )

    pids = {
        "ui": _run_bg(["uv", "run", "python", "components/ui/server.py"], env),
        "mcp_mitm": _run_bg(["uv", "run", "python", "components/mitm/mcp_mitm.py"], env),
        "otel_mitm": _run_bg(["uv", "run", "python", "components/mitm/otel_mitm.py"], env),
        "metrics": _run_bg(["uv", "run", "python", "components/metrics/server.py"], env),
        "a2a_mitm": _run_bg(["uv", "run", "python", "components/mitm/a2a_mitm.py"], env),
        "mcp_server": _run_bg(
            [
                "uv",
                "run",
                "python",
                "-m",
                "mas.runtime.mcp_server",
            ],
            env,
        ),
    }

    if not use_docker:
        env.setdefault("OTEL_MITM_UPSTREAM", "http://127.0.0.1:4318")
        pids["otlp_local"] = _run_bg(
            ["uv", "run", "python", "components/observability/otlp_http_local.py"],
            env,
        )

    PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    PID_FILE.write_text(json.dumps(pids), encoding="utf-8")

    scenario = env.get("MAS_SCENARIO", "baseline")
    prompt = env.get("MAS_PROMPT", "triage checkout-service incident")

    subprocess.run(
        [
            "uv",
            "run",
            "python",
            "-m",
            "mas.runtime.app",
            "--config-dir",
            env["MAS_CONFIG_DIR"],
        ],
        check=True,
        env={
            **env,
            "MAS_SCENARIO": scenario,
            "MAS_PROMPT": prompt,
            "OTEL_ENDPOINT": env.get("OTEL_ENDPOINT", "http://127.0.0.1:14318"),
            "MCP_ENDPOINT": env.get("MCP_ENDPOINT", "http://127.0.0.1:19090"),
        },
    )


def stop() -> None:
    if PID_FILE.exists():
        pids = json.loads(PID_FILE.read_text(encoding="utf-8"))
        for pid in pids.values():
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                continue
        PID_FILE.unlink()

    if os.getenv("DEMO_MODE", "docker") != "local":
        subprocess.run(
            ["docker", "compose", "-f", "observability/docker-compose.yml", "down"],
            check=False,
        )


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("Usage: demo_orchestrator.py start|stop")
    if sys.argv[1] == "start":
        start()
    elif sys.argv[1] == "stop":
        stop()
    else:
        raise SystemExit("Usage: demo_orchestrator.py start|stop")


if __name__ == "__main__":
    main()
