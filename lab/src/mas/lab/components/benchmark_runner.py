from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

DATASET_PATH = Path("examples/incident-triage/datasets/benchmark.json")
RESULTS_PATH = Path("logs/benchmark_results.json")


def main() -> None:
    payload = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    results = []
    for item in payload.get("items", []):
        scenario = item.get("scenario", "baseline")
        prompt = item.get("prompt", "triage checkout-service incident")
        env = os.environ.copy()
        env["MAS_SCENARIO"] = scenario
        env["MAS_PROMPT"] = prompt
        env.setdefault("MCP_ENDPOINT", "http://127.0.0.1:19090")
        env.setdefault("OTEL_ENDPOINT", "http://127.0.0.1:14318")
        # Execute one run per dataset item for deterministic replay.
        subprocess.run(
            [
                "uv",
                "run",
                "python",
                "-m",
                "mas.runtime.app",
                "--config-dir",
                "examples/incident-triage/configs",
            ],
            check=True,
            env=env,
        )
        results.append({"id": item.get("id"), "scenario": scenario, "prompt": prompt})

    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps({"results": results}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
