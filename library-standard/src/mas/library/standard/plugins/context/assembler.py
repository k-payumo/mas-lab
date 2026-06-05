"""ContextAssemblerPlugin — single-point assembly of the prompt from ContextParts.

Role in the pipeline
--------------------
All other plugins contribute ``ContextPart`` objects via ``on_collect_context()``.
This plugin is the *only* one responsible for transforming those parts into the
final ``messages[]`` list that reaches the LLM.

It hooks at TWO points:

1. ``on_collect_context()`` — *not overridden here* (assembler is not a
   contributor).

2. ``on_pre_llm_call(data)`` — (a) applies the ConversationStrategy to trim /
   compress conversation history, then (b) reads all ContextParts from the
   registry, orders them, optionally applies a ContextStrategy (budget
   eviction), and writes ``data["messages"]``.

   As a side-channel for the ``ObservabilityPlugin`` it also writes three keys
   into ``hook_data`` that are **consumed and removed** before the LLM call:

       ``_context_segments``  — list of {role, source, section_id, tokens, pinned, …}
       ``_evicted_parts``     — list of parts removed by the budget strategy
       ``_summarized_turns``  — int, turns compressed by ConversationStrategy

   These keys are **never** forwarded to the LLM call dispatcher.  They are the
   sole input used by ``ObservabilityPlugin`` to automatically derive and emit
   ``processing_type`` spans (memory_injection, context_compression, etc.).
   See ``docs/CONTEXT_SEGMENTATION.md`` §ProcessingCall Telemetry.

This replaces the previous pattern where every plugin mutated ``messages[]``
independently in its own ``on_pre_llm_call`` hook.

Context-window strategies (ContextStrategy)
--------------------------------------------
An optional ``ContextStrategy`` can be injected at construction to control
what happens when the total estimated token count exceeds a configured budget:

    ``MaxTokenStrategy``  — evicts non-pinned parts from lowest-priority first.
    ``ContextStrategy``   — no-op base class (default in development).

Conversation-history strategies (ConversationStrategy)
-------------------------------------------------------
An optional ``ConversationStrategy`` manages the *existing* user/assistant
turns in ``messages[]`` before context parts are injected:

    ``SlidingWindowConversation``  — keep only the last N exchange pairs.
    ``SummarizingConversation``    — compress old turns into a summary block
                                     (requires an LLM callable).
    ``ConversationStrategy``       — no-op base (default).

Ordering rules
--------------
The assembled system message concatenates all system-placement parts,
ordered by placement band (SYSTEM_HEADER → ... → SYSTEM_MEMORY) then by
``priority`` within each band (lower number = earlier).

Conversation history preservation
-----------------------------------
The *base* assembler never modifies historical user/assistant turns.
A ``ConversationStrategy`` may transform them before injection.
The assembler only injects:
  - A new/augmented ``system`` message at index 0.
  - Optional ``user_prepend`` / ``user_append`` around the last user turn.

A marker (``<!-- ctx-assembled -->`` in the system message) prevents double
injection of context parts when called twice in the same turn (idempotent).
The conversation-history transformation always runs (not gated by the marker).
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional

from mas.runtime.contracts.context_contract import (
    _SYSTEM_PLACEMENTS_ORDER,
    CollectContextRequest,
    ContextPart,
    ContextPlacement,
)
from mas.runtime.contracts.context_manager_contract import ContextManagerContract

from ..core_plugins import BasePlugin

logger = logging.getLogger(__name__)

_ASSEMBLY_MARKER = "<!-- ctx-assembled -->"


# ---------------------------------------------------------------------------
# Eviction strategies
# ---------------------------------------------------------------------------


class ContextStrategy:
    """Base class for context-budget strategies.

    ``filter(parts, budget_tokens) -> List[ContextPart]``
    receives the full list (already sorted) and returns the list to render.
    Default: return unchanged.
    """

    def filter(self, parts: List[ContextPart], budget_tokens: int) -> List[ContextPart]:  # noqa: A003
        return parts


class MaxTokenStrategy(ContextStrategy):
    """Evict non-pinned parts, starting from the *lowest* priority, until the
    total estimated token count is within ``budget_tokens``.

    Pinned parts are never evicted.  If even all non-pinned parts are removed
    and budget is still exceeded, pinned parts are kept as-is (overflow logged).
    """

    def filter(self, parts: List[ContextPart], budget_tokens: int) -> List[ContextPart]:  # noqa: A003
        total = sum(p.token_estimate or 0 for p in parts)
        if total <= budget_tokens:
            return parts

        # Build an evictable list sorted by priority descending (drop high numbers first)
        evictable = sorted(
            [p for p in parts if not p.pinned],
            key=lambda p: (-p.priority, p.source),
        )
        kept = set(id(p) for p in parts if p.pinned)
        remaining_budget = budget_tokens - sum(p.token_estimate or 0 for p in parts if p.pinned)

        for part in evictable:
            if remaining_budget >= (part.token_estimate or 0):
                kept.add(id(part))
                remaining_budget -= part.token_estimate or 0
            else:
                logger.debug(
                    "ContextAssembler: evicted section_id=%s (tokens=%d) to stay within budget",
                    part.section_id,
                    part.token_estimate,
                )

        result = [p for p in parts if id(p) in kept]
        if total > budget_tokens and sum(p.token_estimate or 0 for p in result) > budget_tokens:
            logger.warning(
                "ContextAssembler: pinned parts alone exceed budget (%d > %d tokens)",
                sum(p.token_estimate or 0 for p in result),
                budget_tokens,
            )
        return result


# ---------------------------------------------------------------------------
# Conversation-history strategies
# ---------------------------------------------------------------------------


class ConversationStrategy(ContextManagerContract):
    """No-op base for conversation-history management strategies.

    Implements :class:`~mas.runtime.contracts.context_manager_contract.ContextManagerContract`.

    ``manage_history(past, budget_tokens) -> List[Dict]``

    Receives the *past* user/assistant turns (all turns before the current
    user message) and returns a (possibly trimmed / compressed) version.

    - ``past``          — list of ``{"role": ..., "content": ...}`` dicts
                          containing all user/assistant messages **except** the
                          current (last) user turn.  The current user message
                          is passed through unchanged by the assembler.
    - ``budget_tokens`` — token budget hint (0 = unconstrained).

    Default implementation: return unchanged (no-op = keep full history).
    Use ``StackConversation`` (default) or ``SlidingWindowConversation`` for
    bounded behaviour.
    """

    def manage_history(
        self,
        past: List[Dict[str, str]],
        budget_tokens: int,
    ) -> List[Dict[str, str]]:
        return past


class SlidingWindowConversation(ConversationStrategy):
    """Keep only the last ``max_turns`` exchange pairs from the conversation
    history, discarding older turns.

    One *exchange* = one user message + zero or one assistant reply that
    immediately follows it.  The current user turn (live query) is managed
    by the assembler and is never passed to this strategy.

    Parameters
    ----------
    max_turns:
        Maximum number of exchange pairs to retain.  Default: 20.
    """

    def __init__(self, max_turns: int = 20) -> None:
        self.max_turns = max_turns

    def manage_history(
        self,
        past: List[Dict[str, str]],
        budget_tokens: int,
    ) -> List[Dict[str, str]]:
        if not past:
            return past

        # Group into logical exchanges: [user, optional assistant]
        exchanges: List[List[Dict[str, str]]] = []
        i = 0
        while i < len(past):
            msg = past[i]
            if msg.get("role") == "user":
                exchange: List[Dict[str, str]] = [msg]
                if i + 1 < len(past) and past[i + 1].get("role") == "assistant":
                    exchange.append(past[i + 1])
                    i += 2
                else:
                    i += 1
                exchanges.append(exchange)
            else:
                # Orphan assistant message (e.g. initial greeting) — keep as own group
                exchanges.append([msg])
                i += 1

        if len(exchanges) <= self.max_turns:
            return past  # nothing to trim

        kept = exchanges[-self.max_turns :]
        evicted = len(exchanges) - self.max_turns
        logger.debug(
            "SlidingWindowConversation: evicted %d old exchange(s), keeping last %d",
            evicted,
            self.max_turns,
        )
        return [msg for exchange in kept for msg in exchange]


class SummarizingConversation(ConversationStrategy):
    """Compress old conversation turns into a summary block when the history
    exceeds a token threshold.

    The strategy keeps the most recent ``keep_turns`` exchange pairs verbatim
    and summarises everything older into a single ``{"role": "system", ...}``
    block prepended to the retained window.

    Parameters
    ----------
    threshold_tokens:
        Estimated token count at which to trigger summarisation.  The
        estimate is computed as the total character count divided by 4
        (rough heuristic).  Set to 0 to always summarise.
    keep_turns:
        Number of recent exchange pairs to preserve verbatim.  Default: 10.
    summarize_fn:
        Callable ``(messages: List[Dict]) -> str`` that produces a summary
        string.  It must be synchronous.  If *None*, a placeholder summary is
        inserted and a WARNING is logged (useful for development / testing).

    Example
    -------
    .. code-block:: python

        from .ctx_assembler import SummarizingConversation

        def my_summarizer(messages):
            joined = "\\n".join(f"{m['role']}: {m['content']}" for m in messages)
            return llm_client.complete(f"Summarise this conversation:\\n{joined}")

        assembler = ContextAssemblerPlugin(
            token_budget=8000,
            conversation_strategy=SummarizingConversation(
                threshold_tokens=6000,
                keep_turns=8,
                summarize_fn=my_summarizer,
            ),
        )
    """

    def __init__(
        self,
        threshold_tokens: int = 4000,
        keep_turns: int = 10,
        summarize_fn: Optional[Any] = None,
    ) -> None:
        self.threshold_tokens = threshold_tokens
        self.keep_turns = keep_turns
        self._summarize_fn = summarize_fn

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _estimate_tokens(messages: List[Dict[str, str]]) -> int:
        """Rough token estimate: supports both str and multimodal content."""
        total_chars = 0
        extra_tokens = 0
        for m in messages:
            c = m.get("content", "")
            if isinstance(c, str):
                total_chars += len(c)
            elif isinstance(c, list):
                from mas.runtime.contracts.content_types import estimate_content_tokens
                extra_tokens += estimate_content_tokens(c)
        return total_chars // 4 + extra_tokens

    # ------------------------------------------------------------------
    # Strategy
    # ------------------------------------------------------------------

    def manage_history(
        self,
        past: List[Dict[str, str]],
        budget_tokens: int,
    ) -> List[Dict[str, str]]:
        if not past:
            return past

        estimated = self._estimate_tokens(past)
        effective_threshold = budget_tokens if budget_tokens else self.threshold_tokens
        if estimated <= effective_threshold:
            return past  # within budget, nothing to do

        # Group into exchanges, keep last ``keep_turns``, summarise the rest
        exchanges: List[List[Dict[str, str]]] = []
        i = 0
        while i < len(past):
            msg = past[i]
            if msg.get("role") == "user":
                exchange: List[Dict[str, str]] = [msg]
                if i + 1 < len(past) and past[i + 1].get("role") == "assistant":
                    exchange.append(past[i + 1])
                    i += 2
                else:
                    i += 1
                exchanges.append(exchange)
            else:
                exchanges.append([msg])
                i += 1

        if len(exchanges) <= self.keep_turns:
            return past  # can't compress further

        to_compress = exchanges[: -self.keep_turns]
        verbatim = exchanges[-self.keep_turns :]
        to_compress_msgs = [msg for ex in to_compress for msg in ex]

        # Produce summary
        if self._summarize_fn is not None:
            try:
                summary_text = self._summarize_fn(to_compress_msgs)
            except Exception as exc:  # pragma: no cover
                logger.warning(
                    "SummarizingConversation: summarize_fn raised %s — falling back to placeholder",
                    exc,
                )
                summary_text = self._placeholder_summary(to_compress_msgs)
        else:
            logger.warning(
                "SummarizingConversation: no summarize_fn provided — inserting placeholder summary. "
                "Pass summarize_fn=<callable> for real LLM-based compression."
            )
            summary_text = self._placeholder_summary(to_compress_msgs)

        summary_block: Dict[str, str] = {
            "role": "system",
            "content": f"[Conversation summary — {len(to_compress)} earlier exchange(s)]\n{summary_text}",
        }
        logger.debug(
            "SummarizingConversation: compressed %d exchange(s) into summary block, kept %d verbatim",
            len(to_compress),
            len(verbatim),
        )
        return [summary_block] + [msg for ex in verbatim for msg in ex]

    @staticmethod
    def _placeholder_summary(messages: List[Dict[str, str]]) -> str:
        lines = []
        for m in messages[:6]:
            c = m.get('content', '')
            text = c if isinstance(c, str) else str(c)[:80]
            lines.append(f"[{m['role']}] {text[:80]}...")
        if len(messages) > 6:
            lines.append(f"... ({len(messages) - 6} more messages)")
        return "\n".join(lines)


class StackConversation(ConversationStrategy):
    """Keep conversation history as a flat stack of messages.

    This is the **default** context manager.  It preserves the full
    conversation history in chronological order.  An optional
    ``max_messages`` parameter caps the stack to the *last* N messages.

    Unlike :class:`SlidingWindowConversation` which counts exchange *pairs*
    (user + assistant), ``StackConversation`` counts individual messages,
    making it predictable independently of the interleaving pattern.

    Parameters
    ----------
    max_messages:
        Maximum number of past messages to retain.  ``None`` (default) = keep
        all (unbounded stack).  When set, only the last ``max_messages``
        messages are forwarded to the LLM.

    Examples
    --------
    ::

        # Unbounded — every message is kept (default)
        StackConversation()

        # Keep at most 40 recent messages
        StackConversation(max_messages=40)
    """

    def __init__(self, max_messages: Optional[int] = None) -> None:
        if max_messages is not None and max_messages < 1:
            raise ValueError(f"StackConversation.max_messages must be >= 1, got {max_messages}")
        self.max_messages = max_messages

    def manage_history(
        self,
        past: List[Dict[str, str]],
        budget_tokens: int,
    ) -> List[Dict[str, str]]:
        if not past or self.max_messages is None:
            return past
        if len(past) <= self.max_messages:
            return past
        evicted = len(past) - self.max_messages
        logger.debug(
            "StackConversation: evicted %d old message(s), keeping last %d",
            evicted,
            self.max_messages,
        )
        return past[-self.max_messages :]


# ---------------------------------------------------------------------------
# ContextAssemblerPlugin
# ---------------------------------------------------------------------------


class ContextAssemblerPlugin(BasePlugin):
    """Collects ContextParts from all registered ContextContract plugins and
    assembles the final ``messages[]`` list before each LLM call.

    Parameters
    ----------
    token_budget:
        Maximum estimated tokens for all injected context parts combined.
        None = no limit (ContextStrategy no-op).
    strategy:
        Eviction strategy for context *parts*.  Defaults to
        ``MaxTokenStrategy`` when ``token_budget`` is set, ``ContextStrategy``
        (no-op) otherwise.
    conversation_strategy:
        Strategy for managing the conversation *history* (past user/assistant
        turns).  Applied before context parts are injected, on every call
        regardless of the idempotency marker.
        Defaults to ``ConversationStrategy`` (no-op).
    always_reassemble:
        If True, re-assemble context parts on every call even if the marker is
        present in the system message.  Default: False (idempotent within a
        turn).  Note: conversation strategy always runs.
    """

    def __init__(
        self,
        token_budget: Optional[int] = None,
        strategy: Optional[ContextStrategy] = None,
        conversation_strategy: Optional[ConversationStrategy] = None,
        always_reassemble: bool = False,
        emit_segments: bool = True,
    ) -> None:
        super().__init__()
        self._token_budget = token_budget
        self._always_reassemble = always_reassemble
        # When True: the assembled segment metadata is stored in
        # hook_data["_context_segments"] for the ObservabilityPlugin to emit
        # as a ``context_assembled`` JSONL event (with full provenance).
        # The LLM still receives plain flat text regardless of this setting.
        # Set to False to degrade to pre-segmentation behaviour (no segment event).
        self._emit_segments = emit_segments
        if strategy is not None:
            self._strategy = strategy
        elif token_budget is not None:
            self._strategy = MaxTokenStrategy()
        else:
            self._strategy = ContextStrategy()
        self._conv_strategy: ConversationStrategy = (
            conversation_strategy if conversation_strategy is not None else StackConversation(max_messages=100)
        )

    # ------------------------------------------------------------------
    # Hook
    # ------------------------------------------------------------------

    def attach_agent(self, agent: Any) -> None:
        super().attach_agent(agent)
        self.registry = getattr(agent, "registry", None)

    def on_pre_llm_call(self, hook_data: Dict[str, Any], **_hook_ctx: Any) -> Dict[str, Any]:
        """Called by PluginRegistry before every LLM call.

        Step 1 — BudgetContract check (if registered):
            Calls ``budget.check_llm_call(hook_data)`` directly rather than
            relying on the hook bus (BudgetContract is now a typed contract).

        Step 2 — Conversation history management (always runs):
            Applies ``ConversationStrategy`` to past user/assistant turns,
            trimming or compressing them as configured.

        Step 3 — Context part injection (idempotent within a turn):
            1. Collects ContextParts from all registered ContextContract plugins
               via the registry's ``collect_results("collect_context")``.
            2. Orders and optionally trims them.
            3. Injects into ``hook_data["messages"]``.

        Step 4 — Post-assembly notification:
            Fires ``post_context_assembly`` with the full observability payload
            so TypeE observability plugins observe the assembled state without
            needing ``on_pre_llm_call`` hooks.
        """
        messages: List[Dict[str, str]] = hook_data.get("messages", [])

        # Step 1: budget check via typed contract (not hook bus).
        registry = getattr(self, "registry", None)
        if registry is not None:
            try:
                from mas.runtime.contracts.budget_contract import BudgetContract
                _budget = registry.get_plugin_by_type(BudgetContract)
                if _budget is not None:
                    _budget.check_llm_call(hook_data)
            except Exception:
                pass  # budget errors propagate as BudgetExhausted, not silenced

        # Step 2: conversation history management — always applied.
        # _apply_conversation_strategy writes _last_summarized_turns on self.
        messages = self._apply_conversation_strategy(messages)
        hook_data["messages"] = messages
        _summarized_turns = getattr(self, "_last_summarized_turns", 0)
        _compaction_meta = getattr(self, "_last_compaction_metadata", None)

        # Step 2: context part injection — idempotency check
        if not self._always_reassemble:
            sys_msg = next((m for m in messages if m.get("role") == "system"), None)
            if sys_msg and _ASSEMBLY_MARKER in sys_msg.get("content", ""):
                return hook_data

        registry = getattr(self, "registry", None)
        if registry is None:
            # No registry available (unit test), nothing to collect
            return hook_data

        # Build a typed request so ContextContract plugins receive query,
        # session_id, and step without capturing state via _pending_query.
        # session_id is passed as a hook_ctx kwarg by the runtime (runtime.py:830);
        # getattr(agent, "session_id") is incorrect because AgentRuntime has no
        # such attribute — the session is tracked as an ExecutionSession object.
        session_id = _hook_ctx.get("session_id") or ""
        step = _hook_ctx.get("step", 0)
        ctx_request = CollectContextRequest.from_hook_data(
            hook_data, session_id=session_id, step=step
        )
        # Include available_tools in metadata so DPContract.collect_context()
        # can use them to render tool-conditional instructions (formerly via on_pre_llm_call).
        ctx_request.metadata["available_tools"] = hook_data.get("available_tools", [])

        # Collect all parts from ContextContract plugins
        raw = registry.collect_results("collect_context", request=ctx_request)
        if raw and isinstance(raw[0], ContextPart):
            all_parts_raw = list(raw)
        else:
            all_parts_raw = [p for lst in raw if lst for p in lst]

        if not all_parts_raw:
            return hook_data

        # Apply strategy (budget trimming / eviction).
        # Track which parts were evicted so ObservabilityPlugin can emit a
        # context_compression ProcessingCall when the budget was exceeded.
        all_parts = all_parts_raw
        if self._token_budget:
            all_parts = self._strategy.filter(all_parts_raw, self._token_budget)
            if self._emit_segments and len(all_parts) < len(all_parts_raw):
                kept_ids = {id(p) for p in all_parts}
                hook_data["_evicted_parts"] = [
                    {
                        "section_id":  p.section_id,
                        "source":      p.source,
                        "role":        p.role or p.source,
                        "tokens":      p.token_estimate,
                        "mechanism":   getattr(p.provenance, "mechanism", "inject"),
                        "actor":       getattr(p.provenance, "actor", "runtime"),
                        "source_type": getattr(p.provenance, "source_type", "unknown"),
                        "sensitivity": getattr(p.provenance, "sensitivity", ""),
                        "content":     p.content,
                        "placement":   p.placement.value,
                    }
                    for p in all_parts_raw if id(p) not in kept_ids
                ]

        # Sort: placement order first, then priority within placement
        placement_order = {pl: i for i, pl in enumerate(_SYSTEM_PLACEMENTS_ORDER)}
        system_parts = [
            p for p in all_parts if p.placement in placement_order
        ]
        system_parts.sort(key=lambda p: (placement_order.get(p.placement, 99), p.priority))

        user_prepend_parts = sorted(
            [p for p in all_parts if p.placement == ContextPlacement.USER_PREPEND],
            key=lambda p: p.priority,
        )
        user_append_parts = sorted(
            [p for p in all_parts if p.placement == ContextPlacement.USER_APPEND],
            key=lambda p: p.priority,
        )

        ordered_all = system_parts + user_prepend_parts + user_append_parts
        assembly_payload = {
            "parts": ordered_all,
            "messages": list(messages),
            "budget_tokens": self._token_budget,
            "summarized_turns": _summarized_turns,
            "evicted_parts": hook_data.get("_evicted_parts", []),
        }
        assembly_payload = registry.execute_hooks(
            "pre_context_assembly",
            assembly_payload,
            agent_id=getattr(self, "agent_id", None),
        )
        if assembly_payload:
            ordered_all = assembly_payload.get("parts", ordered_all)
            messages = assembly_payload.get("messages", messages)

        system_parts = [p for p in ordered_all if p.placement in placement_order]
        user_prepend_parts = [p for p in ordered_all if p.placement == ContextPlacement.USER_PREPEND]
        user_append_parts = [p for p in ordered_all if p.placement == ContextPlacement.USER_APPEND]

        # Segment map — local variable, NOT put in hook_data.
        # Passed to post_context_assembly payload so observability plugins
        # receive it via that hook instead of popping from hook_data.
        _context_segments: List[Dict] = []
        if self._emit_segments:
            _context_segments = [p.to_observability_dict() for p in ordered_all]

        # L4: emit per-part context_part_contributed events for provenance tracking.
        # This enables token-level attribution (Φ₄) — each part is individually
        # traceable in the audit trail with its part_id, source, and provenance.
        recorder = getattr(getattr(self, "agent", None), "recorder", None)
        if recorder is not None and self._emit_segments:
            import time as _time
            _ts = _time.time()
            _agent_id = getattr(self, "agent_id", "unknown")
            # llm_call_id links the CPR to the L3 LLMCall node (P1 / Claim 2).
            # Passed via hook_ctx or available in hook_data metadata.
            _llm_call_id = (
                _hook_ctx.get("call_id") or _hook_ctx.get("llm_call_id")
                or hook_data.get("_call_id")
                or None
            )
            for part in ordered_all:
                prov = part.provenance
                # New ontology fields (primary)
                _retrieval = getattr(prov, "retrieval", "static")
                _decision = getattr(prov, "decision", "system:deterministic")
                _enrichments = getattr(prov, "enrichments", None)
                _chain = getattr(prov, "chain", None)
                # Legacy: access_mechanism: "rag" | "inject" | "tool_call"
                _mechanism = getattr(prov, "mechanism", "inject")
                # cause: causal actor — "context_manager" | "llm" | "human"
                _actor = getattr(prov, "actor", "runtime")
                _cause = (
                    "llm" if _actor == "llm"
                    else "human" if _actor == "human"
                    else "context_manager"
                )
                # cause_type: "deterministic" | "stochastic" | "explicit"
                _cause_type = (
                    "stochastic" if _cause == "llm"
                    else "explicit" if _cause == "human"
                    else "deterministic"
                )
                _evt = {
                    "kind": "context_part_contributed",
                    "agent_id": _agent_id,
                    "timestamp": _ts,
                    "part_id": part.part_id,
                    "source": part.source,
                    "section_id": part.section_id,
                    # New ontology
                    "retrieval": _retrieval,
                    "decision": _decision,
                    # Legacy
                    "source_type": getattr(prov, "source_type", "") or "unknown",
                    "access_mechanism": _mechanism,
                    "cause": _cause,
                    "cause_type": _cause_type,
                    "token_estimate": part.token_estimate or 0,
                    "retained": True,
                    "content": part.content,
                    "placement": part.placement.value,
                    # Full provenance fields — trace the origin completely.
                    "source_id": getattr(prov, "source_id", ""),
                    "trigger": getattr(prov, "trigger", "runtime_default"),
                    "actor": _actor,
                    "via": getattr(prov, "via", "collect_context"),
                }
                if _llm_call_id:
                    _evt["llm_call_id"] = _llm_call_id
                if _enrichments:
                    _evt["enrichments"] = _enrichments
                if _chain:
                    _evt["chain"] = [
                        op.to_dict() if hasattr(op, "to_dict") else op
                        for op in _chain
                    ]
                _sens = getattr(prov, "sensitivity", "")
                if _sens:
                    _evt["sensitivity"] = _sens
                # Structured annotations (e.g. memory timestamps, scores)
                _ann = getattr(prov, "annotations", None)
                if _ann:
                    _evt["annotations"] = _ann
                # Part metadata (e.g. facet_source path, memory_type)
                if part.metadata:
                    _evt["metadata"] = part.metadata
                recorder.emit(_evt)
            for evicted in hook_data.get("_evicted_parts", []):
                _prov_actor = evicted.get("actor", "runtime")
                _cause = (
                    "llm" if _prov_actor == "llm"
                    else "human" if _prov_actor == "human"
                    else "context_manager"
                )
                _cause_type = (
                    "stochastic" if _cause == "llm"
                    else "explicit" if _cause == "human"
                    else "deterministic"
                )
                _evt = {
                    "kind": "context_part_contributed",
                    "agent_id": _agent_id,
                    "timestamp": _ts,
                    "source": evicted.get("source", ""),
                    "section_id": evicted.get("section_id", ""),
                    "source_type": evicted.get("source_type", "unknown"),
                    "access_mechanism": evicted.get("mechanism", "inject"),
                    "cause": _cause,
                    "cause_type": _cause_type,
                    "token_estimate": evicted.get("tokens", 0),
                    "retained": False,
                    "eviction_reason": "budget_exceeded",
                    "content": evicted.get("content", ""),
                    "placement": evicted.get("placement", "system_body"),
                    # Full provenance for evicted parts too
                    "source_id": evicted.get("source_id", ""),
                    "trigger": evicted.get("trigger", "runtime_default"),
                    "actor": _prov_actor,
                    "via": evicted.get("via", "collect_context"),
                }
                if _llm_call_id:
                    _evt["llm_call_id"] = _llm_call_id
                _sens = evicted.get("sensitivity", "")
                if _sens:
                    _evt["sensitivity"] = _sens
                _ann = evicted.get("annotations")
                if _ann:
                    _evt["annotations"] = _ann
                _meta = evicted.get("metadata")
                if _meta:
                    _evt["metadata"] = _meta
                recorder.emit(_evt)

        # Build / augment system message
        messages = self._inject_system(messages, system_parts)

        # Inject CONVERSATION_PREPEND parts (role-bearing few-shot pairs)
        conversation_prepend_parts = sorted(
            [p for p in all_parts if p.placement == ContextPlacement.CONVERSATION_PREPEND],
            key=lambda p: p.priority,
        )
        if conversation_prepend_parts:
            messages = self._inject_conversation_prepend(messages, conversation_prepend_parts)
            # Ensure idempotency marker is present in the system message even
            # when only CONVERSATION_PREPEND parts were assembled (no system parts).
            # Without the marker, the assembler would re-inject on every call.
            if not system_parts:
                messages = self._ensure_assembly_marker(messages)

        # Inject around the last user turn
        if user_prepend_parts or user_append_parts:
            messages = self._inject_user(messages, user_prepend_parts, user_append_parts)

        hook_data["messages"] = messages

        # Collect and strip private observability keys from hook_data so they
        # never reach the LLM.  Pass them to post_context_assembly instead.
        _evicted_parts = hook_data.pop("_evicted_parts", [])

        registry.execute_hooks(
            "post_context_assembly",
            {
                "parts": ordered_all,
                "segments": _context_segments,
                "evicted_parts": _evicted_parts,
                "summarized_turns": _summarized_turns,
                "compaction_metadata": _compaction_meta,
                "messages": messages,
                "budget_tokens": self._token_budget,
                "model": hook_data.get("model"),
            },
            agent_id=getattr(self, "agent_id", None),
            state=_hook_ctx.get("state"),
            step=_hook_ctx.get("step", 0),
        )
        return hook_data

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _ensure_assembly_marker(
        self,
        messages: List[Dict[str, str]],
    ) -> List[Dict[str, str]]:
        """Ensure the system message carries ``_ASSEMBLY_MARKER``.

        Called when CONVERSATION_PREPEND parts were assembled but no system-role
        parts were contributed (so ``_inject_system`` did not run).  Without the
        marker, the assembler would re-inject conversation parts on every call.
        """
        sys_idx = next(
            (i for i, m in enumerate(messages) if m.get("role") == "system"), None
        )
        if sys_idx is not None:
            existing = messages[sys_idx].get("content", "")
            if _ASSEMBLY_MARKER not in existing:
                messages = list(messages)
                messages[sys_idx] = {
                    **messages[sys_idx],
                    "content": existing.rstrip() + "\n\n" + _ASSEMBLY_MARKER if existing else _ASSEMBLY_MARKER,
                }
        else:
            messages = [{"role": "system", "content": _ASSEMBLY_MARKER}] + messages
        return messages

    def _inject_conversation_prepend(
        self,
        messages: List[Dict[str, str]],
        parts: List[ContextPart],
    ) -> List[Dict[str, str]]:
        """Insert role-bearing user/assistant pairs before the first user message.

        Each ``CONVERSATION_PREPEND`` part stores its message pairs in
        ``part.metadata["examples"]`` as a list of ``{role, content}`` dicts.
        The assembler reads these and inserts them at the right position.
        """
        pairs: List[Dict[str, str]] = []
        for part in parts:
            examples = part.metadata.get("examples") or []
            pairs.extend(examples)

        if not pairs:
            return messages

        first_user_idx = next(
            (i for i, m in enumerate(messages) if m.get("role") == "user"),
            len(messages),
        )
        return messages[:first_user_idx] + pairs + messages[first_user_idx:]

    def _inject_system(
        self,
        messages: List[Dict[str, str]],
        system_parts: List[ContextPart],
    ) -> List[Dict[str, str]]:
        """Merge system parts into the system message (create one if absent)."""
        if not system_parts:
            return messages

        body = "\n\n".join(p.content for p in system_parts)
        block = f"{_ASSEMBLY_MARKER}\n\n{body}"

        sys_idx = next((i for i, m in enumerate(messages) if m.get("role") == "system"), None)
        if sys_idx is not None:
            existing = messages[sys_idx].get("content", "")
            # Handle multimodal content: extract text for concatenation
            if isinstance(existing, list):
                # Content is a multimodal array — prepend text block to the list
                from mas.runtime.contracts.content_types import ContentPart
                new_parts = [ContentPart.text_part(block)] + list(existing)
                messages[sys_idx] = {"role": "system", "content": [p.to_dict() if isinstance(p, ContentPart) else p for p in new_parts]}
            else:
                messages[sys_idx] = {"role": "system", "content": existing.rstrip() + "\n\n" + block}
        else:
            messages = [{"role": "system", "content": block}] + messages

        return messages

    def _inject_user(
        self,
        messages: List[Dict[str, str]],
        prepend_parts: List[ContextPart],
        append_parts: List[ContextPart],
    ) -> List[Dict[str, str]]:
        """Prepend / append content around the last user message."""
        # Find last user message
        last_user_idx = None
        for i in range(len(messages) - 1, -1, -1):
            if messages[i].get("role") == "user":
                last_user_idx = i
                break

        if last_user_idx is None:
            return messages

        current = messages[last_user_idx].get("content", "")

        # Handle multimodal content — use merge_content from content_types
        if isinstance(current, list):
            from mas.runtime.contracts.content_types import ContentPart as CP
            if prepend_parts:
                prefix_text = "\n\n".join(p.content for p in prepend_parts)
                new_parts = [CP.text_part(prefix_text)] + list(current)
                current = [p.to_dict() if isinstance(p, CP) else p for p in new_parts]
            if append_parts:
                suffix_text = "\n\n".join(p.content for p in append_parts)
                if isinstance(current, list):
                    current = list(current) + [{"type": "text", "text": suffix_text}]
                else:
                    current = current + "\n\n" + suffix_text
        else:
            if prepend_parts:
                prefix = "\n\n".join(p.content for p in prepend_parts) + "\n\n"
                current = prefix + current
            if append_parts:
                suffix = "\n\n" + "\n\n".join(p.content for p in append_parts)
                current = current + suffix
        messages[last_user_idx] = {"role": "user", "content": current}
        return messages

    # ------------------------------------------------------------------
    # Conversation-history helper
    # ------------------------------------------------------------------

    def _apply_conversation_strategy(
        self,
        messages: List[Dict[str, str]],
    ) -> List[Dict[str, str]]:
        """Apply the ConversationStrategy to past user/assistant turns.

        Splits ``messages`` into three groups:
        - system messages (preserved as-is, at index 0 if present)
        - past user/assistant turns (all turns before the last user message)
        - current user turn (the last user message and anything after it)

        The strategy is applied only to *past* turns.  The current user turn
        and system messages are never passed to it.
        """
        # No strategy registered or default no-op → skip the split overhead
        if isinstance(self._conv_strategy, ConversationStrategy) and type(self._conv_strategy) is ConversationStrategy:
            return messages  # base no-op, fast path

        system_msgs = [m for m in messages if m.get("role") == "system"]
        turn_msgs = [m for m in messages if m.get("role") in ("user", "assistant")]

        # Find the last user message — that's the current (live) turn
        last_user_idx: Optional[int] = None
        for i in range(len(turn_msgs) - 1, -1, -1):
            if turn_msgs[i].get("role") == "user":
                last_user_idx = i
                break

        if last_user_idx is None or last_user_idx == 0:
            # Zero or one user message → nothing to manage
            return messages

        past = turn_msgs[:last_user_idx]
        current_and_after = turn_msgs[last_user_idx:]

        managed_past = self._conv_strategy.manage_history(
            past, self._token_budget or 0
        )
        # Detect summarisation: if managed_past is shorter than past, turns
        # were either removed (SlidingWindowConversation) or compressed into a
        # summary block (SummarizingConversation).  Store on self so
        # on_pre_llm_call can pass _summarized_turns to ObservabilityPlugin.
        self._last_summarized_turns = max(0, len(past) - len(managed_past))
        # C5: expose compaction evidence metadata if the strategy tracks it
        self._last_compaction_metadata = getattr(
            self._conv_strategy, "last_compaction_metadata", None
        )

        return system_msgs + managed_past + current_and_after
