"""Convert MAS events.jsonl (or OTel SDK spans.jsonl) to OTLP JSON and push.

Supports two input formats — detected automatically:

* **MAS custom events** (``kind``, ``timestamp``, ``run_id`` keys):
  Pairs of start/end events are converted to OTel spans.  Parentage follows
  the execution hierarchy: session → agent execution → llm/tool/delegation.

* **OTel SDK spans** (``context.trace_id``, ``start_time``, ``end_time`` keys):
  Already span-shaped; fields are remapped directly to OTLP JSON.

Push target: any OTLP HTTP/JSON endpoint (e.g. ``http://localhost:4318``).
The collector endpoint must accept POST /v1/traces with Content-Type:
application/json (standard OpenTelemetry Collector HTTP receiver).
"""
from __future__ import annotations

import hashlib
import json
import re
import urllib.request
import urllib.error
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class OtlpSpan:
    """Minimal OTLP span representation (HTTP JSON schema)."""
    trace_id: str        # 32 hex chars
    span_id: str         # 16 hex chars
    name: str
    start_ns: int        # Unix nanoseconds
    end_ns: int          # Unix nanoseconds, >= start_ns
    kind: int = 1        # 0=UNSPECIFIED 1=INTERNAL 2=SERVER 3=CLIENT 4=PRODUCER 5=CONSUMER
    parent_span_id: Optional[str] = None  # 16 hex chars or None
    attributes: Dict[str, Any] = field(default_factory=dict)
    status_code: int = 0  # 0=UNSET 1=OK 2=ERROR

    def to_otlp_dict(self) -> dict:
        span: dict = {
            "traceId": self.trace_id,
            "spanId": self.span_id,
            "name": self.name,
            "kind": self.kind,
            "startTimeUnixNano": str(self.start_ns),
            "endTimeUnixNano": str(self.end_ns),
            "attributes": _attrs_to_otlp(self.attributes),
            "status": {"code": self.status_code},
        }
        if self.parent_span_id:
            span["parentSpanId"] = self.parent_span_id
        return span


# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------

def load_events(path: str | Path) -> list[dict]:
    """Load all non-empty JSON lines from *path*."""
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [json.loads(l) for l in lines if l.strip()]


def push_file(
    path: str | Path,
    endpoint: str,
    service_name: str = "agent-runtime",
    dry_run: bool = False,
    batch_size: int = 200,
) -> dict:
    """Convert *path* and push spans to OTLP HTTP collector at *endpoint*.

    Returns a summary dict::

        {"spans": int, "batches": int, "status": "ok" | "dry-run" | "error", "detail": str}
    """
    events = load_events(path)
    if not events:
        return {"spans": 0, "batches": 0, "status": "ok", "detail": "empty file"}

    # Detect format
    first = events[0]
    if "context" in first and isinstance(first.get("context"), dict) and "trace_id" in first["context"]:
        spans = _sdk_spans_to_otlp(events)
        resource_attrs = _resource_from_sdk(first)
    else:
        spans = _events_to_otlp(events, service_name)
        run_id = first.get("run_id", "unknown")
        resource_attrs = {
            "service.name": service_name,
            "mas.run.id": run_id,
            "mas.source": "mas-lab-push",
        }

    # Populate the ClickHouse custom column: DEFAULT SpanAttributes['application_id']
    app_id = resource_attrs.get("service.name", service_name)
    for s in spans:
        s.attributes.setdefault("application_id", app_id)

    if not spans:
        return {"spans": 0, "batches": 0, "status": "ok", "detail": "no spans generated"}

    # Build OTLP payload in batches
    url = endpoint.rstrip("/") + "/v1/traces"
    total_batches = 0
    errors: list[str] = []

    for i in range(0, len(spans), batch_size):
        chunk = spans[i : i + batch_size]
        payload = _build_otlp_payload(chunk, resource_attrs)
        total_batches += 1
        if not dry_run:
            err = _http_post_json(url, payload)
            if err:
                errors.append(err)

    status = "dry-run" if dry_run else ("error" if errors else "ok")
    detail = "; ".join(errors) if errors else f"{len(spans)} spans → {url}"
    return {"spans": len(spans), "batches": total_batches, "status": status, "detail": detail}


def convert_to_jsonl(
    path: str | Path,
    output: str | Path,
    service_name: str = "agent-runtime",
) -> dict:
    """Convert *path* to OTLP JSON spans and write to *output* (JSONL, no push).

    Each line of *output* is a JSON-serialised OTLP ``ResourceSpans`` object.
    The file is safe to feed to ``push_file`` later or to any OTel-aware tool.

    Returns a summary dict::

        {"spans": int, "status": "ok" | "error", "detail": str}
    """
    events = load_events(path)
    if not events:
        return {"spans": 0, "status": "ok", "detail": "empty file"}

    first = events[0]
    if "context" in first and isinstance(first.get("context"), dict) and "trace_id" in first["context"]:
        spans = _sdk_spans_to_otlp(events)
        resource_attrs = _resource_from_sdk(first)
    else:
        spans = _events_to_otlp(events, service_name)
        run_id = first.get("run_id", "unknown")
        resource_attrs = {
            "service.name": service_name,
            "mas.run.id": run_id,
            "mas.source": "mas-lab-export",
        }

    # Populate the ClickHouse custom column: DEFAULT SpanAttributes['application_id']
    app_id = resource_attrs.get("service.name", service_name)
    for s in spans:
        s.attributes.setdefault("application_id", app_id)

    if not spans:
        return {"spans": 0, "status": "ok", "detail": "no spans generated"}

    out_path = Path(output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = _build_otlp_payload(spans, resource_attrs)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(payload) + "\n")

    return {"spans": len(spans), "status": "ok", "detail": str(out_path)}


# ---------------------------------------------------------------------------
# MAS custom events → OTLP spans
# ---------------------------------------------------------------------------

def _events_to_otlp(events: list[dict], service_name: str) -> list[OtlpSpan]:
    """Convert chronologically ordered MAS hook events to OTel spans."""
    run_id = events[0].get("run_id", "run")

    # Derive a stable 32-hex trace_id from run_id
    trace_id = _stable_id(run_id, length=32)

    # Root session span covering entire trace
    ts_all = [e["timestamp"] for e in events if "timestamp" in e]
    session_start = min(ts_all)
    session_end = max(ts_all)
    session_sid = _stable_id(f"{run_id}:session", length=16)

    spans: list[OtlpSpan] = [
        OtlpSpan(
            trace_id=trace_id,
            span_id=session_sid,
            name="MasSession",
            start_ns=_ts_ns(session_start),
            end_ns=_ts_ns(session_end),
            kind=1,
            attributes={"mas.run.id": run_id, "service.name": service_name},
            status_code=1,
        )
    ]

    # State tracking
    # execution spans: agent_id → OtlpSpan (currently open)
    exec_spans: dict[str, OtlpSpan] = {}
    # routing spans: correlation_id → OtlpSpan (currently open)
    routing_spans: dict[str, OtlpSpan] = {}
    # llm spans: agent_id → OtlpSpan (currently open)
    llm_spans: dict[str, OtlpSpan] = {}
    # tool spans: (agent_id, tool_name) → OtlpSpan (currently open)
    tool_spans: dict[tuple, OtlpSpan] = {}
    # latest correlation_id per target agent (to link execution to routing)
    pending_routing: dict[str, str] = {}  # target_agent_id → correlation_id

    idx = [0]

    def new_sid(label: str) -> str:
        idx[0] += 1
        return _stable_id(f"{run_id}:{idx[0]}:{label}", length=16)

    for ev in events:
        kind = ev.get("kind", "")
        ts = ev.get("timestamp", 0.0)

        if kind == "execution_start":
            agent = ev["agent_id"]
            cid = pending_routing.pop(agent, None)
            parent_sid = routing_spans[cid].span_id if (cid and cid in routing_spans) else session_sid
            sp = OtlpSpan(
                trace_id=trace_id,
                span_id=new_sid(f"exec:{agent}"),
                name="AgentCall",
                start_ns=_ts_ns(ts),
                end_ns=_ts_ns(ts),  # updated on execution_end
                kind=1,
                parent_span_id=parent_sid,
                attributes=_flat_attrs(ev, {"mas.agent.id": agent}),
            )
            exec_spans[agent] = sp

        elif kind == "execution_end":
            agent = ev["agent_id"]
            if agent in exec_spans:
                sp = exec_spans.pop(agent)
                sp.end_ns = _ts_ns(ts)
                sp.status_code = 1 if ev.get("status") == "success" else 2
                if ev.get("output"):
                    sp.attributes["mas.output"] = str(ev["output"])[:2000]
                spans.append(sp)

        elif kind == "llm_call_start":
            agent = ev["agent_id"]
            parent_sid = exec_spans[agent].span_id if agent in exec_spans else session_sid
            sp = OtlpSpan(
                trace_id=trace_id,
                span_id=new_sid(f"llm:{agent}"),
                name="LLMCall",
                start_ns=_ts_ns(ts),
                end_ns=_ts_ns(ts),
                kind=3,  # CLIENT
                parent_span_id=parent_sid,
                attributes=_flat_attrs(ev, {"mas.agent.id": agent}),
            )
            llm_spans[agent] = sp

        elif kind == "llm_call_end":
            agent = ev["agent_id"]
            if agent in llm_spans:
                sp = llm_spans.pop(agent)
                sp.end_ns = _ts_ns(ts)
                sp.status_code = 1
                if ev.get("latency_ms") is not None:
                    sp.attributes["mas.latency_ms"] = ev["latency_ms"]
                resp = ev.get("response", {})
                if isinstance(resp, dict) and resp.get("content"):
                    sp.attributes["mas.response"] = str(resp["content"])[:2000]
                spans.append(sp)

        elif kind == "tool_call_start":
            agent = ev["agent_id"]
            tool = ev.get("tool_name", "unknown")
            parent_sid = exec_spans[agent].span_id if agent in exec_spans else session_sid
            sp = OtlpSpan(
                trace_id=trace_id,
                span_id=new_sid(f"tool:{agent}:{tool}"),
                name=f"ToolCall/{tool}",
                start_ns=_ts_ns(ts),
                end_ns=_ts_ns(ts),
                kind=3,  # CLIENT
                parent_span_id=parent_sid,
                attributes=_flat_attrs(ev, {"mas.agent.id": agent, "mas.tool.name": tool}),
            )
            tool_spans[(agent, tool)] = sp

        elif kind == "tool_call_end":
            agent = ev["agent_id"]
            tool = ev.get("tool_name", "unknown")
            key = (agent, tool)
            if key in tool_spans:
                sp = tool_spans.pop(key)
                sp.end_ns = _ts_ns(ts)
                sp.status_code = 1
                if ev.get("latency_ms") is not None:
                    sp.attributes["mas.latency_ms"] = ev["latency_ms"]
                spans.append(sp)

        elif kind == "routing":
            src = ev.get("source_agent_id", "")
            tgt = ev.get("target_agent_id", "")
            cid = ev.get("correlation_id", new_sid("cid"))
            parent_sid = exec_spans[src].span_id if src in exec_spans else session_sid
            sp = OtlpSpan(
                trace_id=trace_id,
                span_id=new_sid(f"routing:{src}:{tgt}"),
                name=f"Delegation/{src}→{tgt}",
                start_ns=_ts_ns(ts),
                end_ns=_ts_ns(ts),
                kind=3,  # CLIENT
                parent_span_id=parent_sid,
                attributes=_flat_attrs(ev, {
                    "mas.source_agent": src,
                    "mas.target_agent": tgt,
                    "mas.correlation_id": cid,
                }),
            )
            routing_spans[cid] = sp
            pending_routing[tgt] = cid

        elif kind == "routing_result":
            cid = ev.get("correlation_id", "")
            if cid in routing_spans:
                sp = routing_spans.pop(cid)
                sp.end_ns = _ts_ns(ts)
                sp.status_code = 1 if ev.get("status") == "success" else 2
                spans.append(sp)

    # Flush any spans still open (e.g. no execution_end recorded)
    for sp in list(exec_spans.values()) + list(llm_spans.values()) + list(tool_spans.values()) + list(routing_spans.values()):
        if sp.end_ns <= sp.start_ns:
            sp.end_ns = sp.start_ns + 1_000_000  # 1 ms
        spans.append(sp)

    return spans


# ---------------------------------------------------------------------------
# OTel SDK span.to_json() → OTLP spans
# ---------------------------------------------------------------------------

_SDK_KIND_MAP = {
    "SpanKind.INTERNAL": 1,
    "SpanKind.SERVER": 2,
    "SpanKind.CLIENT": 3,
    "SpanKind.PRODUCER": 4,
    "SpanKind.CONSUMER": 5,
}

_SDK_STATUS_MAP = {
    "OK": 1,
    "ERROR": 2,
    "UNSET": 0,
}


def _sdk_spans_to_otlp(sdk_spans: list[dict]) -> list[OtlpSpan]:
    """Convert Python OTel SDK span.to_json() records to OtlpSpan objects."""
    spans = []
    for raw in sdk_spans:
        ctx = raw.get("context", {})
        trace_id = _normalise_hex(ctx.get("trace_id", ""), 32)
        span_id = _normalise_hex(ctx.get("span_id", ""), 16)
        if not trace_id or not span_id:
            continue
        parent_id_raw = raw.get("parent_id")
        parent_span_id = _normalise_hex(parent_id_raw, 16) if parent_id_raw else None

        name = raw.get("name", "span")
        kind = _SDK_KIND_MAP.get(raw.get("kind", ""), 1)
        start_ns = _iso_to_ns(raw.get("start_time", ""))
        end_ns = _iso_to_ns(raw.get("end_time", ""))
        status_code = _SDK_STATUS_MAP.get(
            (raw.get("status") or {}).get("status_code", "UNSET"), 0
        )

        raw_attrs = raw.get("attributes") or {}
        attrs: dict = dict(raw_attrs)

        spans.append(OtlpSpan(
            trace_id=trace_id,
            span_id=span_id,
            name=name,
            start_ns=start_ns,
            end_ns=max(end_ns, start_ns + 1),
            kind=kind,
            parent_span_id=parent_span_id,
            attributes=attrs,
            status_code=status_code,
        ))
    return spans


def _resource_from_sdk(first_span: dict) -> dict:
    """Extract resource attributes from the first SDK span."""
    res = first_span.get("resource") or {}
    raw_attrs = res.get("attributes") or {}
    return dict(raw_attrs)


# ---------------------------------------------------------------------------
# OTLP HTTP push
# ---------------------------------------------------------------------------

def _build_otlp_payload(spans: list[OtlpSpan], resource_attrs: dict) -> dict:
    return {
        "resourceSpans": [{
            "resource": {"attributes": _attrs_to_otlp(resource_attrs)},
            "scopeSpans": [{
                "scope": {"name": "mas-lab-push", "version": "1.0"},
                "spans": [s.to_otlp_dict() for s in spans],
            }],
        }]
    }


def _http_post_json(url: str, payload: dict) -> Optional[str]:
    """POST JSON payload to *url*. Returns None on success, error string on failure."""
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            if resp.status not in (200, 204):
                return f"HTTP {resp.status}"
        return None
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode(errors="replace")[:200]
        return f"HTTP {exc.code}: {body_text}"
    except Exception as exc:
        return str(exc)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _stable_id(key: str, length: int) -> str:
    """Deterministic hex ID of *length* chars derived from *key*."""
    digest = hashlib.md5(key.encode("utf-8")).hexdigest()
    # md5 → 32 hex chars; for length>32 repeat
    return (digest * ((length // 32) + 1))[:length]


def _ts_ns(ts: float) -> int:
    """Unix float seconds → Unix nanoseconds int."""
    return int(ts * 1_000_000_000)


def _iso_to_ns(iso: str) -> int:
    """ISO-8601 string (``2024-01-01T00:00:00.000000Z``) → Unix nanoseconds."""
    iso = iso.rstrip("Z").replace(" ", "T")
    # Remove sub-microsecond precision beyond 6 decimals
    iso = re.sub(r"(\.\d{6})\d+", r"\1", iso)
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return 0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1_000_000_000)


def _normalise_hex(value: str, length: int) -> str:
    """Strip ``0x`` prefix, lowercase, zero-pad to *length* chars."""
    if not value:
        return ""
    h = value.lower().lstrip("0x") if value.startswith("0x") else value.lower()
    return h.zfill(length)[:length]


def _flat_attrs(event: dict, extra: Optional[dict] = None) -> dict:
    """Extract simple scalar fields from *event* as span attributes."""
    skip = {"kind", "type", "payload", "timestamp", "run_id", "messages"}
    attrs: dict = {}
    for k, v in event.items():
        if k in skip:
            continue
        if isinstance(v, (str, int, float, bool)):
            attrs[f"mas.{k}"] = v
    if extra:
        attrs.update(extra)
    return attrs


def _attrs_to_otlp(attrs: dict) -> list[dict]:
    """Convert a plain dict to the OTLP ``[{key, value: {xValue}}]`` format."""
    result = []
    for k, v in attrs.items():
        if isinstance(v, bool):
            val = {"boolValue": v}
        elif isinstance(v, int):
            val = {"intValue": str(v)}    # OTLP JSON uses string for int64
        elif isinstance(v, float):
            val = {"doubleValue": v}
        else:
            val = {"stringValue": str(v)}
        result.append({"key": str(k), "value": val})
    return result
