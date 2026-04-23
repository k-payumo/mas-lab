"""Public MCE v1 provider plugin entry point."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional


class MCEv1Provider:
    """Thin adapter that delegates to the legacy provider in mas-lab."""

    name = "mcev1"

    def __init__(self) -> None:
        from mas.lab.eval.providers.mce_v1 import MCEv1Provider as _LegacyProvider

        self._delegate = _LegacyProvider()

    def compute(
        self,
        kg_path: Path,
        metric_names: List[str],
        *,
        response_agent_id: Optional[str] = None,
    ) -> Dict[str, dict]:
        return self._delegate.compute(
            kg_path=kg_path,
            metric_names=metric_names,
            response_agent_id=response_agent_id,
        )

    def available_metrics(self) -> List[str]:
        return self._delegate.available_metrics()
