"""OTel span structural parity comparison — standalone library module.

Compares two sets of OTel spans for structural equivalence. Used by
``CompareOtelSpansStep`` (proprietary graph extension) to assert that spans produced by the
live ``MasOtelPlugin`` and spans produced by replaying ``events.jsonl`` are
structurally identical.

What is compared (structural parity, not identity):
    1. Span-name distribution  — same set of span names with the same counts.
    2. Attribute-key coverage  — every ``mas.*`` attribute key present in the
       reference appears in the candidate for the same span name.
    3. Parent→child name topology  — for each span, the parent span name
       matches (both reference and candidate resolved via parent_id lookup).
    4. Trace depth  — max call-tree depth is identical.

What is NOT compared (expected to differ):
    - Absolute timestamps (live vs replay happen at different wall-clock times)
    - Trace IDs, span IDs (generated fresh on each run / each replay)
    - ``service.name`` resource attribute (may differ between modes)

Public API::

    compare_otel_span_files(ref_path, cand_path, strict=True) -> report dict
"""
from __future__ import annotations

import json
import logging
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Attribute key prefix that identifies MAS-semantic attributes.
_MAS_PREFIX = "mas."
# Attribute keys whose values are expected to differ between modes.
_VOLATILE_ATTRS = frozenset({"mas.status"})


# ---------------------------------------------------------------------------
# Span loading and normalisation helpers
# ---------------------------------------------------------------------------

def load_spans(path: Path) -> List[Dict[str, Any]]:
    """Load all spans from an otel_sdk_spans.jsonl file."""
    spans: List[Dict[str, Any]] = []
    with open(path, encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                spans.append(json.loads(line))
            except json.JSONDecodeError as exc:
                logger.warning("Skipping malformed line %d in %s: %s", lineno, path, exc)
    return spans


def span_id(span: Dict[str, Any]) -> Optional[str]:
    return span.get("context", {}).get("span_id")


def parent_id(span: Dict[str, Any]) -> Optional[str]:
    return span.get("parent_id")


def span_name(span: Dict[str, Any]) -> str:
    return span.get("name", "")


def mas_attr_keys(span: Dict[str, Any]) -> frozenset:
    """Return the frozenset of all ``mas.*`` attribute keys present in a span."""
    return frozenset(
        k for k in span.get("attributes", {})
        if k.startswith(_MAS_PREFIX)
    )


def build_id_to_span(spans: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    return {sid: s for s in spans if (sid := span_id(s))}


def parent_name(span: Dict[str, Any], id_map: Dict[str, Dict[str, Any]]) -> Optional[str]:
    pid = parent_id(span)
    if not pid:
        return None
    p = id_map.get(pid)
    return span_name(p) if p else None


def tree_depth(spans: List[Dict[str, Any]]) -> int:
    """Compute max nesting depth of the span tree."""
    id_map = build_id_to_span(spans)
    depth_cache: Dict[str, int] = {}

    def depth(sid: str) -> int:
        if sid in depth_cache:
            return depth_cache[sid]
        s = id_map.get(sid)
        if s is None:
            return 0
        pid = parent_id(s)
        d = (depth(pid) + 1) if pid else 1
        depth_cache[sid] = d
        return d

    if not id_map:
        return 0
    return max(depth(sid) for sid in id_map)


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------

CheckResult = Dict[str, Any]


def check_span_name_distribution(
    ref: List[Dict], cand: List[Dict],
) -> CheckResult:
    """Check 1 — same span names with same counts."""
    ref_counts = Counter(span_name(s) for s in ref)
    cand_counts = Counter(span_name(s) for s in cand)
    missing = {n: c for n, c in ref_counts.items() if cand_counts.get(n, 0) != c}
    extra = {n: c for n, c in cand_counts.items() if ref_counts.get(n, 0) != c}
    passed = not missing and not extra
    details: Dict[str, Any] = {}
    if missing:
        details["missing_or_wrong_count"] = {
            n: {"reference": ref_counts[n], "candidate": cand_counts.get(n, 0)}
            for n in missing
        }
    if extra:
        details["extra_in_candidate"] = {
            n: {"reference": ref_counts.get(n, 0), "candidate": cand_counts[n]}
            for n in extra
        }
    return {
        "check": "span_name_distribution",
        "passed": passed,
        "details": details,
        "reference_total": len(ref),
        "candidate_total": len(cand),
    }


def check_attribute_key_coverage(
    ref: List[Dict], cand: List[Dict],
) -> CheckResult:
    """Check 2 — every mas.* key in reference appears in candidate (per span name)."""
    ref_keys: Dict[str, set] = defaultdict(set)
    for s in ref:
        ref_keys[span_name(s)].update(mas_attr_keys(s))

    cand_keys: Dict[str, set] = defaultdict(set)
    for s in cand:
        cand_keys[span_name(s)].update(mas_attr_keys(s))

    missing_keys: Dict[str, List[str]] = {}
    for sname, keys in ref_keys.items():
        absent = keys - cand_keys.get(sname, set())
        if absent:
            missing_keys[sname] = sorted(absent)

    return {
        "check": "attribute_key_coverage",
        "passed": not missing_keys,
        "details": {"missing_keys_by_span": missing_keys} if missing_keys else {},
    }


def check_parent_child_topology(
    ref: List[Dict], cand: List[Dict],
) -> CheckResult:
    """Check 3 — same parent→child span-name pairs."""
    def _edge_counts(spans: List[Dict]) -> Counter:
        id_map = build_id_to_span(spans)
        return Counter(
            (pname, span_name(s))
            for s in spans
            if (pname := parent_name(s, id_map)) is not None
        )

    ref_edges = _edge_counts(ref)
    cand_edges = _edge_counts(cand)

    missing = {
        f"{p}→{c}": {"reference": cnt, "candidate": cand_edges.get((p, c), 0)}
        for (p, c), cnt in ref_edges.items()
        if cand_edges.get((p, c), 0) != cnt
    }
    extra = {
        f"{p}→{c}": {"reference": ref_edges.get((p, c), 0), "candidate": cnt}
        for (p, c), cnt in cand_edges.items()
        if ref_edges.get((p, c), 0) != cnt
    }
    passed = not missing and not extra
    details: Dict[str, Any] = {}
    if missing:
        details["missing_or_wrong_edges"] = missing
    if extra:
        details["extra_edges_in_candidate"] = extra
    return {"check": "parent_child_topology", "passed": passed, "details": details}


def check_tree_depth(ref: List[Dict], cand: List[Dict]) -> CheckResult:
    """Check 4 — max nesting depth matches."""
    ref_depth = tree_depth(ref)
    cand_depth = tree_depth(cand)
    passed = ref_depth == cand_depth
    return {
        "check": "tree_depth",
        "passed": passed,
        "reference_depth": ref_depth,
        "candidate_depth": cand_depth,
        "details": {} if passed else {"delta": cand_depth - ref_depth},
    }


# ---------------------------------------------------------------------------
# Aggregated comparison entry point
# ---------------------------------------------------------------------------

def compare_otel_span_files(
    ref_path: Path,
    cand_path: Path,
    strict: bool = True,
) -> Dict[str, Any]:
    """Run all structural parity checks and return a structured report dict.

    Args:
        ref_path:  Path to the reference OTel spans JSONL file.
        cand_path: Path to the candidate OTel spans JSONL file.
        strict:    When True, the report signals failure on any mismatch
                   (callers may raise from the result).

    Returns:
        A dict with keys: ``passed``, ``summary``, ``checks``, ``reference_spans``,
        ``candidate_spans``, ``reference_path``, ``candidate_path``.
    """
    ref_spans = load_spans(ref_path)
    cand_spans = load_spans(cand_path)

    checks: List[CheckResult] = [
        check_span_name_distribution(ref_spans, cand_spans),
        check_attribute_key_coverage(ref_spans, cand_spans),
        check_parent_child_topology(ref_spans, cand_spans),
        check_tree_depth(ref_spans, cand_spans),
    ]

    n_passed = sum(1 for c in checks if c["passed"])
    n_total = len(checks)

    return {
        "passed": n_passed == n_total,
        "summary": {
            "passed": n_passed,
            "failed": n_total - n_passed,
            "total_checks": n_total,
        },
        "reference_spans": len(ref_spans),
        "candidate_spans": len(cand_spans),
        "reference_path": str(ref_path),
        "candidate_path": str(cand_path),
        "checks": checks,
    }
