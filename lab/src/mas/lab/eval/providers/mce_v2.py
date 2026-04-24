"""MCE v1 evaluation provider (``mce`` meta-package).

Thin wrapper around :class:`mce.client.worker.MCEWorkerService` with a
file-based KG data provider.  The MCE engine handles metric discovery,
dependency ordering, batching, and caching internally.

Input: kg.json path.
Output: metric_id → {value, reasoning, error}.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from mas.lab.eval.evaluator import EvalProvider, MetricScore

logger = logging.getLogger(__name__)


class MCEv1Provider(EvalProvider):
    """Evaluation provider backed by MCE v1 (``mce`` meta-package).

    Delegates to :class:`~mce.engine.engine.MetricEngine` with a
    :class:`KGDataProvider` adapter that reads our ``kg.json`` format.
    """

    name = "mce_v1"

    def __init__(self) -> None:
        from mce import MetricEngine  # noqa: F401 — validate importability

    def compute(
        self,
        kg_path: Path,
        metric_names: List[str],
        *,
        response_agent_id: Optional[str] = None,
    ) -> Dict[str, MetricScore]:
        from mce.engine.engine import MetricEngine
        from mce.core.registry.discovery import discover_all_metrics
        from mas.lab.eval.mce.runner import install_openai_llm_service

        install_openai_llm_service()

        # Build engine with all discovered metrics
        engine = MetricEngine()
        for m in discover_all_metrics():
            engine.register_metric(m)

        # Wire our KG adapter as data provider
        provider = KGDataProvider(kg_path, response_agent_id=response_agent_id)
        engine.set_data_provider(provider)

        session_id = _run_id_from_path(kg_path)

        # Filter to requested metrics
        metric_index = {m.metric_id: m for m in discover_all_metrics()}
        allowed = [metric_index[n] for n in metric_names if n in metric_index]

        # Let the engine handle dependency ordering and batching
        raw = engine.compute([session_id], allowed_metrics=allowed or None)
        results_list = raw.get(session_id, [])

        results: Dict[str, MetricScore] = {}
        seen = set()
        for r in results_list:
            if r.metric_id not in metric_names:
                continue
            seen.add(r.metric_id)
            results[r.metric_id] = {
                "value": float(r.value) if r.value is not None else None,
                "reasoning": str(r.reasoning or ""),
                "error": str(r.error) if r.error else None,
            }
        # Report unknown metrics
        for name in metric_names:
            if name not in seen and name not in results:
                if name not in metric_index:
                    results[name] = {
                        "value": None,
                        "reasoning": "",
                        "error": f"Unknown metric: {name}",
                    }
        return results

    def available_metrics(self) -> List[str]:
        from mce.core.registry.discovery import discover_all_metrics
        return sorted({m.metric_id for m in discover_all_metrics()})


# ---------------------------------------------------------------------------
# KG DataProvider adapter
# ---------------------------------------------------------------------------


class KGDataProvider:
    """MCE ``DataProvider`` that reads our kg.json format.

    Delegates context extraction to :class:`KGContextExtractor` which
    already produces the dict shape that MCE metrics expect (``input_query``,
    ``final_response``, ``conversation_text``, ``tool_spans``, etc.).
    """

    def __init__(
        self,
        kg_path: Path,
        *,
        response_agent_id: Optional[str] = None,
    ) -> None:
        from mas.lab.eval.mce.kg_context_extractor import KGContextExtractor

        self._extractor = KGContextExtractor(response_agent_id=response_agent_id)
        self._kg_path = kg_path

    def fetch(self, resource_id: str, requirements: Any) -> Dict[str, Any]:
        ctx = self._extractor.fetch(str(self._kg_path), requirements)
        ctx["session_id"] = resource_id
        return ctx

    def fetch_batch(
        self, resource_ids: list[str], requirements: Any
    ) -> list[Dict[str, Any]]:
        return [self.fetch(rid, requirements) for rid in resource_ids]


def _run_id_from_path(trace_path: Path) -> str:
    """Derive a run_id from a kg.json or traces path."""
    parts = trace_path.parts
    try:
        idx = list(parts).index("traces")
        relevant = parts[max(0, idx - 3):idx]
        return "__".join(relevant)
    except ValueError:
        pass
    try:
        return f"{parts[-4]}__{parts[-3]}__{parts[-2]}"
    except IndexError:
        return trace_path.stem
