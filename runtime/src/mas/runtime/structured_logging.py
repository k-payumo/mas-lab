"""Structured logging helpers."""

from __future__ import annotations

import contextvars
import copy
import logging
from contextlib import AsyncContextDecorator, ContextDecorator
from typing import Any

structured_fields = contextvars.ContextVar[dict[str, Any] | None](
    "structured_fields", default=None
)


class Fields(ContextDecorator):
    """Context manager for binding structured fields to log records."""

    def __init__(self, **kwargs: Any) -> None:
        self.fields: dict[str, Any] = kwargs
        self.token: contextvars.Token[dict[str, Any] | None] | None = None

    def bind(self) -> "Fields":
        if self.token:
            raise RuntimeError("Fields already set")

        existing_fields = structured_fields.get() or {}
        new_fields: dict[str, Any] = copy.deepcopy(existing_fields)
        new_fields.update(self.fields)
        self.token = structured_fields.set(new_fields)
        return self

    def unbind(self) -> bool:
        if self.token is not None:
            structured_fields.reset(self.token)
            self.token = None
        return False

    def __enter__(self) -> "Fields":
        return self.bind()

    def __exit__(self, *exc: Any) -> bool:
        return self.unbind()


class AsyncFields(AsyncContextDecorator, Fields):
    """Async context manager for binding structured fields."""

    async def __aenter__(self) -> "AsyncFields":
        self.bind()
        return self

    async def __aexit__(self, *exc: Any) -> bool:
        return self.unbind()


class LoggingFilter(logging.Filter):
    """Inject structured fields into log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.structured_fields = structured_fields.get()
        return True
