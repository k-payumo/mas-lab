# Dependency Compatibility Matrix

Version constraints and known issues per Python version and key dependencies.

## Python Version Support

| Python | Status | OTel min | Notes |
|--------|--------|----------|-------|
| 3.10   | Supported | >=1.20.0 | Baseline |
| 3.11   | Supported | >=1.20.0 | |
| 3.12   | Supported | >=1.20.0 | |
| 3.13   | Supported | >=1.20.0 | |
| 3.14   | Supported | >=1.42.0 | See OTel note below |

## OpenTelemetry SDK

### Python 3.14 ContextVar issue

**Symptom:** `ValueError: Token was created in a different Context` in
`opentelemetry/context/contextvars_context.py`.

**Root cause:** Python 3.14 enforced stricter `ContextVar.reset()` semantics.
A token created in one asyncio `Context` cannot be reset from another.
OTel's context propagation across async tasks triggered this restriction.

**Fix:** OTel SDK ≥ 1.42.0 (resolved upstream).

**Workaround (if pinned below 1.42.0):** Suppress at the logging level:

```python
logging.getLogger("opentelemetry.context").setLevel(logging.CRITICAL)
```

This hides the traceback but does not affect trace correctness — spans still
complete; the propagation context is simply not passed to child tasks.

### Version history

| OTel SDK | Released | Notable changes |
|----------|----------|-----------------|
| 1.20.0   | 2023-01 | Baseline in this project |
| 1.41.0   | 2025-03 | |
| 1.41.1   | 2025-04 | |
| 1.42.0   | 2025-05 | Python 3.14 ContextVar fix |

## DeepEval

No known Python-version-specific issues. Uses `>=0.20.0`.

## Updating

To upgrade OTel in a specific venv:

```bash
uv pip install "opentelemetry-api>=1.42.0" "opentelemetry-sdk>=1.42.0" "opentelemetry-exporter-otlp>=1.42.0"
```

The runtime `pyproject.toml` declares `>=1.42.0` as the floor; `uv sync`
will select the highest available compatible version by default.
