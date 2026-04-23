"""Compatibility IoC evaluation runner for OSS mas-lab.

This module provides a lightweight, dependency-free implementation of the
``run_ioc_eval`` API expected by CLI and pipeline steps.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
from typing import Any, Iterable, Optional


_CHALLENGES = ["C1", "C2", "C3", "C4", "C5", "C6", "C7"]


@dataclass
class EvalResult:
    """Result payload returned by ``run_ioc_eval``."""

    overlay: str
    source: str
    metrics: dict[str, Any]
    scores: dict[str, float]
    details: dict[str, Any]


def _detect_source(path: Path, source: str) -> str:
    if source != "auto":
        return source
    if path.suffix == ".jsonl":
        return "jsonl"
    if path.suffix == ".json":
        return "otel"
    return "text"


def _load_events(path: Path, source: str) -> list[dict[str, Any]]:
    if source == "jsonl":
        events: list[dict[str, Any]] = []
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            raw = raw.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    events.append(obj)
            except Exception:
                continue
        return events

    if source == "otel":
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            return []
        if isinstance(data, dict):
            spans = data.get("spans")
            if isinstance(spans, list):
                return [s for s in spans if isinstance(s, dict)]
        if isinstance(data, list):
            return [s for s in data if isinstance(s, dict)]
        return []

    # Legacy text logs: one pseudo-event per non-empty line.
    lines = [ln for ln in path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    return [{"event": "text_line", "line": i + 1} for i, _ in enumerate(lines)]


def _score_events(events: list[dict[str, Any]]) -> tuple[dict[str, float], dict[str, Any]]:
    event_types = {
        str(e.get("event", "")).lower()
        for e in events
        if isinstance(e, dict)
    }

    has_llm = any("llm" in k for k in event_types)
    has_tool = any("tool" in k for k in event_types)
    has_start_end = any("start" in k for k in event_types) and any("end" in k for k in event_types)

    # Lightweight structural proxy scores for OSS mode.
    base = 0.2 if events else 0.0
    scores = {
        "C1": base + (0.2 if has_llm else 0.0),
        "C2": base + (0.2 if has_tool else 0.0),
        "C3": base + (0.2 if has_start_end else 0.0),
        "C4": base + (0.1 if len(event_types) >= 4 else 0.0),
        "C5": base + (0.1 if len(events) >= 5 else 0.0),
        "C6": base + (0.1 if len(events) >= 10 else 0.0),
        "C7": base + (0.1 if len(events) >= 20 else 0.0),
    }
    for key in list(scores):
        scores[key] = float(min(1.0, max(0.0, scores[key])))

    details = {
        "mode": "oss-compat",
        "event_count": len(events),
        "event_types": sorted(event_types),
        "note": "Lightweight structural IoC proxy scoring in OSS mode.",
    }
    return scores, details


def run_ioc_eval(
    log_path: Path | str,
    *,
    source: str = "auto",
    fixture_path: Optional[Path | str] = None,
    plugin_config: Optional[dict[str, Any]] = None,
    overlay: str = "",
    search_from: Optional[Path | str] = None,
) -> EvalResult:
    """Run IoC scoring on a trace/log file using OSS-compatible heuristics."""
    path = Path(log_path)
    if not path.exists():
        raise FileNotFoundError(f"IoC log file not found: {path}")

    src = _detect_source(path, source)
    events = _load_events(path, src)
    scores, details = _score_events(events)

    mean_score = (sum(scores.values()) / len(scores)) if scores else 0.0
    metrics: dict[str, Any] = {
        **{k: {"value": v} for k, v in scores.items()},
        "ioc_mean": {"value": float(mean_score)},
    }

    details["fixture_path"] = str(fixture_path) if fixture_path else ""
    details["search_from"] = str(search_from) if search_from else ""
    details["plugin_config"] = plugin_config or {}

    return EvalResult(
        overlay=overlay or path.stem,
        source=src,
        metrics=metrics,
        scores=scores,
        details=details,
    )


def format_ioc_table(result: EvalResult, verbose: bool = False) -> str:
    """Render a compact text table for one IoC result."""
    lines = [
        f"IoC overlay: {result.overlay}",
        f"source: {result.source}",
        "",
        "Challenge  Score",
        "---------  -----",
    ]
    for key in _CHALLENGES:
        val = result.scores.get(key, 0.0)
        lines.append(f"{key:<9}  {val:>5.2f}")
    mean_val = float(result.metrics.get("ioc_mean", {}).get("value", 0.0))
    lines += ["", f"ioc_mean   {mean_val:>5.2f}"]

    if verbose:
        lines += ["", json.dumps(result.details, indent=2, sort_keys=True)]
    return "\n".join(lines)


def format_ioc_json(result: EvalResult) -> str:
    """Render one IoC result as JSON string."""
    return json.dumps(asdict(result), indent=2, sort_keys=True)


def format_ioc_compare(results: Iterable[EvalResult]) -> str:
    """Render side-by-side table for multiple IoC results."""
    items = list(results)
    if not items:
        return "No IoC results."

    headers = ["overlay"] + _CHALLENGES + ["ioc_mean"]
    rows: list[list[str]] = []
    for r in items:
        mean_val = float(r.metrics.get("ioc_mean", {}).get("value", 0.0))
        rows.append([
            r.overlay,
            *[f"{r.scores.get(k, 0.0):.2f}" for k in _CHALLENGES],
            f"{mean_val:.2f}",
        ])

    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))

    def _fmt(cols: list[str]) -> str:
        return "  ".join(col.ljust(widths[i]) for i, col in enumerate(cols))

    sep = "  ".join("-" * w for w in widths)
    out = [_fmt(headers), sep]
    out.extend(_fmt(r) for r in rows)
    return "\n".join(out)
