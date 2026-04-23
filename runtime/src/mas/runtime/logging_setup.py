"""Logging setup helpers shared across agents."""

from __future__ import annotations

import contextlib
import logging
import os
from typing import Any, Callable, Iterator

from .structured_logging import LoggingFilter


def setup_logging(log_level: str | None = None, verbosity: int = 0) -> None:
    """Configure logging.

    Verbosity levels (used when *log_level* and ``LOG_LEVEL`` env var are absent):

    * ``0`` (default) — quiet: only warnings/errors from mas.runtime.
    * ``1`` (``-v``)  — exchange log: INFO for mas.runtime (LLM/tool round-trips).
    * ``2`` (``-vv``) — + manifest: DEBUG for mas.runtime (adds model/endpoint init).
    * ``3`` (``-vvv``) — full debug: DEBUG for all loggers (httpx, openai, …).

    Args:
        log_level: Explicit level string (``"DEBUG"``, ``"INFO"``, …).  When set,
            overrides *verbosity* and the ``LOG_LEVEL`` env var.
        verbosity: Integer verbosity count (number of ``-v`` flags).
    """
    # Legacy override: explicit arg or env var beat verbosity flags.
    env_level = os.getenv("LOG_LEVEL")
    if log_level or env_level:
        level_str = log_level or env_level
        log_level_attr = getattr(logging, str(level_str).upper(), logging.INFO)
        _apply_root_logging(log_level_attr)
        return

    # Verbosity-based setup ---------------------------------------------------
    log_format = os.getenv("LOG_FORMAT", "simple")
    if log_format == "full":
        format_str = "[%(asctime)s] %(levelname)s [%(name)s:%(lineno)s] fields=%(structured_fields)s msg=%(message)s"
    else:
        format_str = "%(message)s"

    if verbosity >= 3:
        # -vvv: unmute everything including httpx/openai
        root_level = logging.DEBUG
        ar_level = logging.DEBUG
    elif verbosity == 2:
        # -vv: exchange log + manifest/init lines (mas.runtime DEBUG)
        root_level = logging.WARNING
        ar_level = logging.DEBUG
    elif verbosity == 1:
        # -v: exchange log only (mas.runtime INFO)
        root_level = logging.WARNING
        ar_level = logging.INFO
    else:
        # default: silent — only warnings/errors bubble up
        root_level = logging.WARNING
        ar_level = logging.WARNING

    logging.basicConfig(level=root_level, format=format_str, force=True)

    if log_format == "full":
        logging_filter = LoggingFilter()
        for handler in logging.getLogger().handlers:
            handler.addFilter(logging_filter)

    # Set mas.runtime logger independently so it can be more verbose
    # than the root logger (e.g. verbosity=1: root=WARNING, AR=INFO).
    logging.getLogger("mas.runtime").setLevel(ar_level)

    # Always silence noisy third-party loggers unless full debug requested.
    if verbosity < 3:
        logging.getLogger("sqlalchemy").setLevel(logging.ERROR)
        logging.getLogger("httpx").setLevel(logging.ERROR)
        logging.getLogger("slimrpc.server").setLevel(logging.WARNING)
        logging.getLogger("openai").setLevel(logging.WARNING)
        logging.getLogger("httpcore").setLevel(logging.WARNING)


def _apply_root_logging(level: int) -> None:
    """Apply a single level to root + mas.runtime (legacy path)."""
    log_format = os.getenv("LOG_FORMAT", "simple")
    if log_format == "full":
        format_str = "[%(asctime)s] %(levelname)s [%(name)s:%(lineno)s] fields=%(structured_fields)s msg=%(message)s"
    else:
        format_str = "%(message)s"

    logging.basicConfig(level=level, format=format_str, force=True)

    if log_format == "full":
        logging_filter = LoggingFilter()
        for handler in logging.getLogger().handlers:
            handler.addFilter(logging_filter)

    logging.getLogger("sqlalchemy").setLevel(logging.ERROR)
    logging.getLogger("httpx").setLevel(logging.ERROR)
    logging.getLogger("slimrpc.server").setLevel(logging.WARNING)
    logging.getLogger("openai").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def _resolve_exception_message(
    exc: Exception,
    default_message: str,
    exception_messages: dict[type[Exception], str] | None,
) -> str:
    if not exception_messages:
        return default_message
    for exception_type, message in exception_messages.items():
        if isinstance(exc, exception_type):
            return message
    return default_message


def _run_exception_callbacks(
    exc: Exception,
    exception_callbacks: dict[type[Exception], Callable[[Exception], None]] | None,
) -> None:
    if not exception_callbacks:
        return
    for exception_type, callback in exception_callbacks.items():
        if isinstance(exc, exception_type):
            callback(exc)
            break


@contextlib.contextmanager
def log_progress(
    logger: logging.Logger,
    log_message: str,
    should_propagate_exceptions: bool = True,
    should_log_exception_trace: bool = True,
    exception_messages: dict[type[Exception], str] | None = None,
    exception_callbacks: dict[type[Exception], Callable[[Exception], None]] | None = None,
    progress_log_level: int = logging.INFO,
    progress_log_prefix: str = "[progress] ",
    success_log_level: int = logging.INFO,
    success_log_prefix: str = "[success] ",
    error_log_level: int = logging.ERROR,
    error_log_prefix: str = "[error] ",
    **kwargs: Any,
) -> Iterator[None]:
    """Log progress, success, and error messages around an operation."""

    logger.log(
        level=progress_log_level,
        msg=f"{progress_log_prefix}{log_message}",
        **kwargs,
    )

    try:
        yield
    except Exception as exc:
        log_message = _resolve_exception_message(exc, log_message, exception_messages)

        logger.log(
            level=error_log_level,
            msg=f"{error_log_prefix}{log_message}: {exc}",
            exc_info=should_log_exception_trace,
            **kwargs,
        )

        _run_exception_callbacks(exc, exception_callbacks)

        if should_propagate_exceptions:
            raise

        return

    logger.log(
        level=success_log_level,
        msg=f"{success_log_prefix}{log_message}",
        **kwargs,
    )
