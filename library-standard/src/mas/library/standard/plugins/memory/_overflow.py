"""Overflow detection + compaction retry — orthogonal resilience axis.

Handles the case where an LLM call fails because the context is too large
(context window exceeded / request_too_large). Instead of crashing,
it triggers emergency compaction and retries.

OpenClaw equivalence:
- ``waitForCompactionRetryWithAggregateTimeout()`` in ``attempt.ts``
- Error detection on ``"context window exceeded"`` / ``"request_too_large"``
- Trigger: ``"overflow"`` run marker → emergency compaction
- Snapshot recovery if timeout
- ``SUMMARIZATION_OVERHEAD_TOKENS = 4096``
"""

from __future__ import annotations

import copy
import logging
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

# OpenClaw constants
SUMMARIZATION_OVERHEAD_TOKENS = 4096
DEFAULT_MAX_RETRIES = 2
DEFAULT_AGGREGATE_TIMEOUT_S = 60.0

# Error patterns that indicate context overflow
OVERFLOW_ERROR_PATTERNS = (
    "context window exceeded",
    "context_length_exceeded",
    "request_too_large",
    "maximum context length",
    "token limit exceeded",
    "max_tokens",
    "context_too_long",
)


@dataclass
class OverflowEvent:
    """Record of an overflow event for telemetry."""

    timestamp: float
    error_message: str
    retry_number: int
    budget_before: int
    budget_after: int
    messages_before: int
    messages_after: int
    success: bool


def is_overflow_error(error: BaseException) -> bool:
    """Check if an exception indicates context overflow."""
    msg = str(error).lower()
    return any(pattern in msg for pattern in OVERFLOW_ERROR_PATTERNS)


class CompactionRetryPolicy:
    """Policy for retrying LLM calls after overflow-triggered compaction.

    Mirrors OpenClaw's ``waitForCompactionRetryWithAggregateTimeout``:
    1. Detect overflow error
    2. Take snapshot of messages
    3. Trigger emergency compaction with reduced budget
    4. Retry LLM call
    5. If still failing after max_retries or timeout: restore snapshot

    Parameters
    ----------
    compact_fn:
        Callable ``(messages, budget_tokens) -> List[messages]``.
        The compaction function to call on overflow.
    max_retries:
        Maximum number of compaction+retry attempts.  Default: 2.
    aggregate_timeout_s:
        Maximum total time for all retries.  Default: 60s.
    budget_reduction_factor:
        Multiply budget by this factor on each retry.  Default: 0.7.
    overhead_tokens:
        Tokens reserved for summarization overhead.  Default: 4096.
    """

    def __init__(
        self,
        compact_fn: Optional[Callable[..., List[Dict[str, Any]]]] = None,
        max_retries: int = DEFAULT_MAX_RETRIES,
        aggregate_timeout_s: float = DEFAULT_AGGREGATE_TIMEOUT_S,
        budget_reduction_factor: float = 0.7,
        overhead_tokens: int = SUMMARIZATION_OVERHEAD_TOKENS,
    ) -> None:
        self._compact_fn = compact_fn
        self._max_retries = max_retries
        self._aggregate_timeout_s = aggregate_timeout_s
        self._budget_reduction_factor = budget_reduction_factor
        self._overhead_tokens = overhead_tokens
        self._events: List[OverflowEvent] = []

    @property
    def events(self) -> List[OverflowEvent]:
        """Telemetry: all overflow events from this policy instance."""
        return list(self._events)

    def execute_with_retry(
        self,
        llm_fn: Callable[..., Any],
        messages: List[Dict[str, Any]],
        budget_tokens: int,
        **llm_kwargs: Any,
    ) -> Any:
        """Execute an LLM call with automatic compaction retry on overflow.

        Parameters
        ----------
        llm_fn:
            The LLM call to execute: ``llm_fn(messages=messages, **llm_kwargs)``.
        messages:
            Current conversation messages (will be compacted in-place on retry).
        budget_tokens:
            Token budget for compaction.
        **llm_kwargs:
            Additional kwargs forwarded to ``llm_fn``.

        Returns
        -------
        The result of a successful ``llm_fn`` call.

        Raises
        ------
        The original exception if all retries are exhausted.
        """
        if self._compact_fn is None:
            return llm_fn(messages=messages, **llm_kwargs)

        snapshot = copy.deepcopy(messages)
        start_time = time.time()
        current_budget = budget_tokens
        last_error: Optional[BaseException] = None

        for attempt in range(self._max_retries + 1):
            try:
                return llm_fn(messages=messages, **llm_kwargs)
            except Exception as exc:
                if not is_overflow_error(exc):
                    raise

                last_error = exc
                elapsed = time.time() - start_time
                if elapsed >= self._aggregate_timeout_s:
                    logger.warning(
                        "OverflowRetry: timeout after %.1fs — restoring snapshot",
                        elapsed,
                    )
                    messages[:] = snapshot
                    raise

                if attempt >= self._max_retries:
                    logger.warning(
                        "OverflowRetry: max retries (%d) — restoring snapshot",
                        self._max_retries,
                    )
                    messages[:] = snapshot
                    raise

                # Reduce budget and compact
                current_budget = int(
                    current_budget * self._budget_reduction_factor
                ) - self._overhead_tokens
                current_budget = max(current_budget, self._overhead_tokens)

                msg_before = len(messages)
                budget_before = budget_tokens

                logger.info(
                    "OverflowRetry: attempt %d — compacting with budget %d",
                    attempt + 1,
                    current_budget,
                )

                compacted = self._compact_fn(messages, current_budget)
                messages[:] = compacted

                event = OverflowEvent(
                    timestamp=time.time(),
                    error_message=str(exc)[:200],
                    retry_number=attempt + 1,
                    budget_before=budget_before,
                    budget_after=current_budget,
                    messages_before=msg_before,
                    messages_after=len(messages),
                    success=False,  # updated if next attempt succeeds
                )
                self._events.append(event)

        # Should not reach here, but just in case
        if last_error is not None:
            raise last_error
        return llm_fn(messages=messages, **llm_kwargs)
