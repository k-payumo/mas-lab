"""Shared MCE metric computation logic.

Used by both ``mas-lab eval-output`` (CLI) and ``EvalMceBatchStep`` (pipeline).

Session-level MCE metrics available
-------------------------------------
All four metrics are LLM-as-judge; they require a working LLM service.
Call :func:`install_openai_llm_service` once per process before computing.

- ``goal_success_rate``       — Did the agent accomplish the user's goal?
- ``groundedness``            — Is the response grounded in the retrieved context?
- ``response_completeness``   — Does the response address all aspects of the query?
- ``task_delegation``         — Were sub-tasks correctly delegated to specialists?
"""
from __future__ import annotations

import importlib
import json
import logging
import os
import random
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Metric registry
# ---------------------------------------------------------------------------

METRIC_MAP: Dict[str, str] = {
    "goal_success_rate":          "mce.providers.native.metrics.quality.goal_success_rate:GoalSuccessRate",
    "groundedness":               "mce.providers.native.metrics.quality.groundedness:Groundedness",
    "response_completeness":      "mce.providers.native.metrics.quality.response_completeness_v2:ResponseCompletenessV2",
    "task_delegation":            "mce.providers.native.metrics.quality.task_delegation_accuracy:TaskDelegationAccuracy",
    "tool_utilization_accuracy":  "mce.providers.native.metrics.quality.tool_utilization_accuracy:ToolUtilizationAccuracy",
    "answer_relevancy":           "mce.providers.native.metrics.quality.answer_relevancy:AnswerRelevancy",
    "duration":                   "mce.providers.native.metrics.session_metrics:Duration",
}

ALL_SESSION_METRICS: List[str] = list(METRIC_MAP.keys())

# ---------------------------------------------------------------------------
# LLM service patching (openai SDK, no litellm)
# ---------------------------------------------------------------------------

_llm_service_patched = False


def install_openai_llm_service(
    model_override: Optional[str] = None,
    *,
    api_key_env: Optional[str] = None,
) -> None:
    """Patch MCE ``LLMService.get_completion`` to use the openai SDK directly.

    The patch is applied at class level (idempotent: repeated calls are no-ops).
    Configuration resolution order:
      1. *model_override* argument
      2. ``mas-workspace.yaml`` → InfraManifest
      3. Hard-coded fallback: ``vertex_ai/gemini-3-pro-preview``

    Args:
        model_override: Override model name.
        api_key_env: Name of the env var holding the API key.
            When given, it takes precedence over the infra manifest default.
    """
    global _llm_service_patched
    if _llm_service_patched and model_override is None and api_key_env is None:
        return

    infra_api_base, infra_api_key_env, infra_model = _resolve_infra()

    effective_model    = model_override or infra_model
    effective_api_base = infra_api_base or None
    effective_api_key  = (
        os.environ.get(api_key_env or infra_api_key_env)
        or os.environ.get("OPENAI_API_KEY")
        or "none"
    )

    from openai import OpenAI
    _client = OpenAI(api_key=effective_api_key, base_url=effective_api_base)

    from mce.engine.llm import LLMService

    def _get_completion(
        self,
        prompt: str,
        model: Optional[str] = None,
        system_prompt: Optional[str] = None,
        **kwargs: Any,
    ) -> str:
        chosen_model = model or effective_model
        messages: list = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        return _llm_call_with_retry(_client, chosen_model, messages)

    LLMService.get_completion = _get_completion  # type: ignore[method-assign]

    if LLMService._instance is None:
        LLMService._instance = LLMService.__new__(LLMService)
        LLMService._instance.mode = "live"
        LLMService._instance.cache = {}

    _llm_service_patched = True
    logger.debug("MCE LLMService patched (model=%s, base_url=%s)", effective_model, effective_api_base)


def _resolve_infra() -> tuple[str, str, str]:
    """Resolve LLM proxy config from ``mas-workspace.yaml`` InfraManifest."""
    _FALLBACK = ("", "OPENAI_API_KEY", "vertex_ai/gemini-3-pro-preview")
    try:
        from mas.runtime.workspace_config import WorkspaceConfig
        from mas.runtime.manifest.infra_manifest import InfraManifest
        from mas.runtime.manifest.flavour_manifest import _resolve_infra_ref
    except ImportError:
        return _FALLBACK

    ws = WorkspaceConfig.load()
    if not ws.found:
        return _FALLBACK

    infra_ref = ws.get("mas_lab", "infra") or ws.get("mas_controller", "infra")
    if not infra_ref:
        return _FALLBACK

    try:
        fake_flavour = ws._path / "_eval.yaml"
        infra_path   = _resolve_infra_ref(infra_ref, fake_flavour)
        infra         = InfraManifest.load(infra_path)
    except Exception as exc:
        logger.warning("Could not resolve infra manifest (%s): %s", infra_ref, exc)
        return _FALLBACK

    return (
        infra.proxy.api_base,
        infra.proxy.api_key_env or "OPENAI_API_KEY",
        infra.models.defaults.llm or _FALLBACK[2],
    )


# ---------------------------------------------------------------------------
# Rate-limit-aware LLM call helper
# ---------------------------------------------------------------------------

_MCE_MAX_RETRIES = 4
_MCE_BASE_DELAY  = 5.0   # seconds — doubles each retry, capped at 120 s


def _is_ratelimit_error(exc: Exception) -> bool:
    """Return True if *exc* looks like a transient rate-limit / quota error.

    Checks for HTTP 429 or rate-limiting language in the error message.  HTTP
    401 alone is *not* treated as a rate-limit error — a plain auth failure
    (wrong API key) should fail immediately, not waste 4 retries.  The
    Outshift proxy signals budget exhaustion via a 401 whose message body
    contains "budget" or "quota", so those keywords still trigger a retry.
    """
    s = str(exc).lower()
    return any(tok in s for tok in ("429", "rate", "quota", "too many", "budget"))


def _llm_call_with_retry(client: Any, model: str, messages: list) -> str:
    """Call the OpenAI-compatible chat endpoint with exponential-backoff retry.

    Retries on rate-limit errors (HTTP 401 / 429 / quota messages) up to
    ``_MCE_MAX_RETRIES`` times.  Non-rate-limit errors are re-raised immediately.
    """
    delay = _MCE_BASE_DELAY
    last_exc: Optional[Exception] = None
    for attempt in range(_MCE_MAX_RETRIES + 1):
        try:
            resp = client.chat.completions.create(model=model, messages=messages)
            return resp.choices[0].message.content or ""
        except Exception as exc:
            if not _is_ratelimit_error(exc) or attempt == _MCE_MAX_RETRIES:
                raise RuntimeError(
                    f"MCE LLM call failed (model={model!r}): {exc}"
                ) from exc
            jitter = random.uniform(0.0, delay * 0.25)
            wait = delay + jitter
            logger.warning(
                "MCE rate-limit on attempt %d/%d — retrying in %.1fs (%s)",
                attempt + 1, _MCE_MAX_RETRIES, wait, exc,
            )
            time.sleep(wait)
            delay = min(delay * 2.0, 120.0)
            last_exc = exc
    # Should never reach here
    raise RuntimeError(
        f"MCE LLM call failed after {_MCE_MAX_RETRIES} retries (model={model!r}): {last_exc}"
    )


# ---------------------------------------------------------------------------
# Metric computation
# ---------------------------------------------------------------------------

def compute_session_metrics(
    trace_path: Path,
    metric_names: List[str],
    response_agent_id: Optional[str] = None,
    *,
    from_kg: bool = False,
) -> Dict[str, Dict[str, Any]]:
    """Compute MCE metrics for one trace file.

    Returns a dict mapping metric_id → ``{"value": float|None, "reasoning": str, "error": str|None}``.

    *response_agent_id* is forwarded to the context extractor.  When
    ``None`` (default), the root agent is auto-detected from the trace.

    When *from_kg* is ``True``, *trace_path* is expected to be a ``kg.json``
    knowledge graph and context is extracted via :class:`KGContextExtractor`
    (ontology-validated, no heuristic pairing).
    """
    if from_kg:
        from mas.lab.eval.mce.kg_context_extractor import KGContextExtractor
        provider = KGContextExtractor(response_agent_id=response_agent_id)
    else:
        from mas.lab.eval.mce.trace_provider import MASTraceProvider
        provider = MASTraceProvider(response_agent_id=response_agent_id)
    context  = provider.fetch(str(trace_path), requirements=None)
    resource_id = _run_id_from_path(trace_path)
    # Inject session_id so MCE polymorphic metrics (Duration, Cost…) can
    # detect the resource type via _detect_resource_type().
    context["session_id"] = resource_id

    if not context.get("input_query"):
        logger.warning("%s — input_query empty", trace_path)
    if not context.get("final_response"):
        logger.warning("%s — final_response empty (response_agent=%r)",
                       trace_path, response_agent_id or "<auto>")

    results: Dict[str, Dict[str, Any]] = {}

    for name in metric_names:
        metric_cls = _import_metric(name)
        if metric_cls is None:
            results[name] = {"value": None, "reasoning": "", "error": f"import failed: {name}"}
            continue
        try:
            metric  = metric_cls()
            outcome = metric.compute(resource_id, context)
            results[name] = {
                "value":     float(outcome.value) if outcome.value is not None else None,
                "reasoning": str(outcome.reasoning or ""),
                "error":     str(outcome.error) if outcome.error else None,
            }
        except Exception as exc:
            logger.error("MCE metric %r failed on %s: %s", name, trace_path, exc)
            results[name] = {"value": None, "reasoning": "", "error": str(exc)}

    return results


# ---------------------------------------------------------------------------
# Output format
# ---------------------------------------------------------------------------

METRICS_SCHEMA_VERSION = "1"


def build_metrics_document(
    item_id: str,
    scenario: str,
    session_scores: Dict[str, Dict[str, Any]],
    agents_scores: Optional[Dict[str, Dict[str, Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """Build the canonical ``metrics.json`` document.

    Format is extensible: ``agents`` is empty now and reserved for future
    per-agent metrics.
    """
    return {
        "schema_version": METRICS_SCHEMA_VERSION,
        "item_id":        item_id,
        "scenario":       scenario,
        "session":        session_scores,
        "agents":         agents_scores or {},
        "computed_at":    datetime.now(timezone.utc).isoformat(),
    }


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------

def _import_metric(name: str):
    """Import and return the MCE metric class for *name*, or ``None`` on failure."""
    spec = METRIC_MAP.get(name)
    if not spec:
        logger.warning("Unknown MCE metric: %r.  Known: %s", name, list(METRIC_MAP))
        return None
    module_path, cls_name = spec.rsplit(":", 1)
    try:
        mod = importlib.import_module(module_path)
        return getattr(mod, cls_name)
    except Exception as exc:
        logger.error("Import error for MCE metric %r (%s): %s", name, spec, exc)
        return None


def _run_id_from_path(trace_path: Path) -> str:
    """Derive a human-readable run_id from the traces/events.jsonl path.

    E.g. ``baseline/item1/r1/traces/events.jsonl`` → ``baseline__item1__r1``.
    """
    parts = trace_path.parts
    # Find traces/ directory in path components
    try:
        idx = list(parts).index("traces")
        relevant = parts[max(0, idx - 3) : idx]
        return "__".join(relevant)
    except ValueError:
        return trace_path.parent.parent.name
