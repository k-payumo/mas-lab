"""SpanValidator: validate OTel SDK spans against a ``.spanspec.yaml`` spec.

Analogous to SHACL for RDF graphs — declarative shape constraints evaluated
against a list of OTel spans in SDK JSONL format.

Conformance model
-----------------
A span is *passing* at level L  ↔  all ``required``    attributes present.
A span is *full*    at level L  ↔  all ``required`` + ``recommended`` attrs present.

Levels (ascending strictness):
  L1  genai-semconv  OTel GenAI semantic conventions
  L2  claris         Claris / observe-sdk (required for UI)
  L3  openclaw       OpenClaw MAS observability
  L4  full           All recommended fields present (complete KG)

Diagnostics
-----------
- **error**   — required attribute absent, or unknown attribute on a known span type
               when ``strict=True``
- **warning** — recommended attribute absent, or unknown span type encountered
- **info**    — informational; does not affect conformance
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

try:
    import yaml as _yaml
except ImportError:  # pragma: no cover
    _yaml = None  # type: ignore[assignment]

_BUILTIN_SPEC = Path(__file__).parent / "specs" / "openclaw.spanspec.yaml"

_LEVEL_ORDER = {"L1": 1, "L2": 2, "L3": 3, "L4": 4}


# ── Data types ─────────────────────────────────────────────────────────────────

@dataclass
class Violation:
    level:      str
    severity:   str       # "error" | "warning" | "info"
    rule:       str
    message:    str
    span_name:  str = ""
    trace_id:   str = ""
    span_id:    str = ""
    attribute:  str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v}


@dataclass
class ValidationReport:
    spec_file:          str
    total_spans:        int                  = 0
    known_span_types:   Set[str]             = field(default_factory=set)
    unknown_span_types: Set[str]             = field(default_factory=set)
    _violations:        List[Violation]      = field(default_factory=list, repr=False)

    # ------------------------------------------------------------------
    def add(self, v: Violation) -> None:
        self._violations.append(v)

    @property
    def violations(self) -> List[Violation]:
        return list(self._violations)

    def errors(self, level: Optional[str] = None) -> List[Violation]:
        vs = [v for v in self._violations if v.severity == "error"]
        return [v for v in vs if v.level == level] if level else vs

    def warnings(self, level: Optional[str] = None) -> List[Violation]:
        vs = [v for v in self._violations if v.severity == "warning"]
        return [v for v in vs if v.level == level] if level else vs

    def conformance(self, level: str) -> str:
        """Return ``'failing'``, ``'passing'``, or ``'full'`` for *level*.

        - ``failing`` — at least one **error** at this level
        - ``passing`` — no errors, but at least one **warning** (recommended fields absent)
        - ``full``    — no errors and no warnings
        """
        if self.errors(level):
            return "failing"
        if self.warnings(level):
            return "passing"
        return "full"

    def summary(self) -> Dict[str, Any]:
        levels = ["L1", "L2", "L3", "L4"]
        return {
            "spec_file":         self.spec_file,
            "total_spans":       self.total_spans,
            "known_span_types":  sorted(self.known_span_types),
            "unknown_span_types": sorted(self.unknown_span_types),
            "conformance":       {L: self.conformance(L) for L in levels},
            "counts": {
                "errors":   len(self.errors()),
                "warnings": len(self.warnings()),
            },
            "violations": [v.to_dict() for v in self._violations],
        }


# ── Validator ──────────────────────────────────────────────────────────────────

class SpanValidator:
    """Validate a list of OTel SDK spans against a SpanSpec.

    Parameters
    ----------
    spec_file:
        Path to a ``.spanspec.yaml`` file.  Defaults to the built-in
        ``openclaw.spanspec.yaml`` bundled with this package.

    Examples
    --------
    >>> v = SpanValidator()
    >>> report = v.validate_file("path/to/otel_sdk_spans.jsonl")
    >>> print(report.conformance("L2"))
    'passing'
    """

    def __init__(self, spec_file: Optional[str | Path] = None) -> None:
        if _yaml is None:
            raise RuntimeError(
                "pyyaml is required for SpanValidator: uv add pyyaml"
            )
        path = Path(spec_file) if spec_file else _BUILTIN_SPEC
        if not path.exists():
            raise FileNotFoundError(f"SpanSpec not found: {path}")
        spec = _yaml.safe_load(path.read_text(encoding="utf-8"))
        self._spec_file = str(path)

        # Index shapes by span_name → {level_id → {"required": [...], "recommended": [...], ...}}
        self._shapes: Dict[str, Dict[str, Dict[str, List[str]]]] = {}
        for shape in spec.get("shapes", []):
            name = shape["span_name"]
            self._shapes[name] = {}
            for lspec in shape.get("levels", []):
                self._shapes[name][lspec["level"]] = {
                    "required":    lspec.get("required", []),
                    "recommended": lspec.get("recommended", []),
                    "optional":    lspec.get("optional", []),
                }

        # Suffix shapes: matched by SpanName suffix instead of exact name
        # List of (suffix, {level_id → constraints}) tuples, longest suffix first
        self._suffix_shapes: List[tuple[str, Dict[str, Dict[str, List[str]]]]] = []
        for shape in spec.get("suffix_shapes", []):
            suffix = shape["span_name_suffix"]
            levels_map: Dict[str, Dict[str, List[str]]] = {}
            for lspec in shape.get("levels", []):
                levels_map[lspec["level"]] = {
                    "required":    lspec.get("required", []),
                    "recommended": lspec.get("recommended", []),
                    "optional":    lspec.get("optional", []),
                }
            self._suffix_shapes.append((suffix, levels_map))
        # Sort longest suffix first so more specific patterns win
        self._suffix_shapes.sort(key=lambda t: -len(t[0]))

        # Global attributes: level_id → {"required": [...], "recommended": [...]}
        self._global: Dict[str, Dict[str, List[str]]] = {}
        for g in spec.get("global_attributes", []):
            self._global[g["level"]] = {
                "required":    g.get("required", []),
                "recommended": g.get("recommended", []),
            }

        self._consistency_rules: List[Dict[str, Any]] = spec.get("consistency_rules", [])

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def validate(self, spans: List[Dict[str, Any]]) -> ValidationReport:
        """Validate a list of span dicts (OTel SDK JSONL format)."""
        report = ValidationReport(spec_file=self._spec_file)
        report.total_spans = len(spans)

        for span in spans:
            self._validate_span(span, report)

        self._run_consistency_rules(spans, report)
        return report

    def validate_file(self, path: str | Path) -> ValidationReport:
        """Load an OTel SDK spans JSONL file and validate it."""
        spans: List[Dict[str, Any]] = []
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                spans.append(json.loads(line))
            except json.JSONDecodeError:
                pass
        return self.validate(spans)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _attrs(span: Dict[str, Any]) -> Dict[str, Any]:
        return span.get("attributes") or {}

    @staticmethod
    def _span_id(span: Dict[str, Any]) -> str:
        ctx = span.get("context") or {}
        return ctx.get("span_id", "") or span.get("span_id", "")

    @staticmethod
    def _trace_id(span: Dict[str, Any]) -> str:
        ctx = span.get("context") or {}
        return ctx.get("trace_id", "") or span.get("trace_id", "")

    def _validate_span(self, span: Dict[str, Any], report: ValidationReport) -> None:
        name     = span.get("name", "")
        attrs    = self._attrs(span)
        span_id  = self._span_id(span)
        trace_id = self._trace_id(span)

        # ── Global per-level constraints (every span) ──────────────────
        for level_id, constraints in self._global.items():
            for attr in constraints.get("required", []):
                if not attrs.get(attr):
                    report.add(Violation(
                        level=level_id, severity="error",
                        rule="global_required_attr",
                        span_name=name, trace_id=trace_id, span_id=span_id,
                        attribute=attr,
                        message=f"'{attr}' is required on every span",
                    ))
            for attr in constraints.get("recommended", []):
                if not attrs.get(attr):
                    report.add(Violation(
                        level=level_id, severity="warning",
                        rule="global_recommended_attr",
                        span_name=name, trace_id=trace_id, span_id=span_id,
                        attribute=attr,
                        message=f"'{attr}' is recommended on every span",
                    ))

        # ── Per-span-type shape constraints ────────────────────────────
        shape = self._shapes.get(name)
        if shape is not None:
            report.known_span_types.add(name)
        else:
            # Try suffix matching (ioa_observe convention: %.agent, %.chat, %.tool)
            suffix_shape: Optional[Dict[str, Dict[str, List[str]]]] = None
            for suffix, levels_map in self._suffix_shapes:
                if name.endswith(suffix):
                    suffix_shape = levels_map
                    report.known_span_types.add(name)
                    break

            if suffix_shape is not None:
                shape = suffix_shape
            else:
                if name:
                    report.unknown_span_types.add(name)
                    report.add(Violation(
                        level="L3", severity="warning",
                        rule="unknown_span_type",
                        span_name=name, trace_id=trace_id, span_id=span_id,
                        message=f"Unknown span type '{name}' — not defined in spec",
                    ))
                return

        for level_id, constraints in shape.items():
            for attr in constraints.get("required", []):
                if not attrs.get(attr):
                    report.add(Violation(
                        level=level_id, severity="error",
                        rule="missing_required_attr",
                        span_name=name, trace_id=trace_id, span_id=span_id,
                        attribute=attr,
                        message=f"Required attribute '{attr}' is missing",
                    ))
            for attr in constraints.get("recommended", []):
                if not attrs.get(attr):
                    report.add(Violation(
                        level=level_id, severity="warning",
                        rule="missing_recommended_attr",
                        span_name=name, trace_id=trace_id, span_id=span_id,
                        attribute=attr,
                        message=f"Recommended attribute '{attr}' is absent",
                    ))

    def _run_consistency_rules(
        self, spans: List[Dict[str, Any]], report: ValidationReport
    ) -> None:
        # Build span index for parent-chain traversal
        span_by_id: Dict[str, Dict[str, Any]] = {
            sid: s
            for s in spans
            if (sid := self._span_id(s))
        }

        for rule in self._consistency_rules:
            check    = rule.get("check")
            level    = rule.get("level", "L3")
            severity = rule.get("severity", "warning")

            if check == "group_unique":
                # All spans grouped by `group_by` must share a single `unique_field`.
                group_by     = rule["group_by"]
                unique_field = rule.get("unique_field", "trace_id")
                groups: Dict[str, Set[str]] = {}
                for span in spans:
                    key = self._attrs(span).get(group_by, "")
                    if not key:
                        continue
                    val = span.get(unique_field) or self._trace_id(span)
                    groups.setdefault(key, set()).add(val)
                for key, vals in groups.items():
                    if len(vals) > 1:
                        report.add(Violation(
                            level=level, severity=severity,
                            rule=rule["name"],
                            message=(
                                f"{rule['description']} "
                                f"(group '{key}' has {len(vals)} "
                                f"distinct '{unique_field}' values)"
                            ),
                        ))

            elif check == "has_ancestor_named":
                target_name    = rule.get("target_span_name")
                ancestor_names = set(rule.get("ancestor_names", []))
                for span in spans:
                    if span.get("name") != target_name:
                        continue
                    if not self._has_ancestor(span, ancestor_names, span_by_id):
                        report.add(Violation(
                            level=level, severity=severity,
                            rule=rule["name"],
                            span_name=span.get("name", ""),
                            trace_id=self._trace_id(span),
                            span_id=self._span_id(span),
                            message=rule["description"],
                        ))

    @staticmethod
    def _has_ancestor(
        span: Dict[str, Any],
        names: Set[str],
        span_by_id: Dict[str, Dict[str, Any]],
        depth: int = 0,
    ) -> bool:
        """Return True if *span* has an ancestor whose name is in *names*."""
        if depth > 32:  # guard against cycles
            return False
        parent_id = span.get("parent_id") or ""
        # OTel SDK JSONL uses "0x0000000000000000" for no-parent
        if not parent_id or parent_id in ("None", "0x0000000000000000"):
            return False
        parent = span_by_id.get(parent_id)
        if parent is None:
            return False
        if parent.get("name") in names:
            return True
        return SpanValidator._has_ancestor(parent, names, span_by_id, depth + 1)
