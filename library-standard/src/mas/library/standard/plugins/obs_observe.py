from __future__ import annotations

import os

try:
    from ioa_observe.sdk import Observe
    from ioa_observe.sdk.tracing import session_start
    from opentelemetry.context import get_value
except ImportError:  # observe SDK is optional
    Observe = None
    session_start = None
    get_value = None


OTEL_ENDPOINT_ENV_VARIABLE_NAME = "OTEL_ENDPOINT"


def start_or_continue_session() -> None:
    if not session_start or not get_value:
        return
    session_id = get_value("session.id")
    current_traceparent = get_value("current_traceparent")
    if not session_id and not current_traceparent:
        session_start()


def init_observe(service_name: str) -> None:
    if not Observe or not session_start or not get_value:
        return
    endpoint = os.getenv(OTEL_ENDPOINT_ENV_VARIABLE_NAME, "")
    Observe.init(service_name, enabled=bool(endpoint), api_endpoint=endpoint)
    start_or_continue_session()


def observe_enabled() -> bool:
    return Observe is not None and session_start is not None and get_value is not None
