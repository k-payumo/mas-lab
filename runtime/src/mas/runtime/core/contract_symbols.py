"""Contract input symbols — global alphabet for the agent product machine.

Every symbol that can be emitted on the product is defined here as a string
constant.  Using plain strings (not a closed Enum) allows new contract types to
be added without modifying this file; the product composer accepts any hashable
input symbol.

Organisation
------------
Symbols are grouped by their role in the 7-symbol call envelope
(see mealy-product-formal-design.md §3 and automaton-product-model.md §3.4):

    {contract}_{op}_start          — Obs opens span
    governance_authorize           — Gov checks; Obs records decision
    observability_pre_execute      — Obs pre-execution snapshot
    [execute_fn() — outside product]
    {contract}_{op}_execute        — product notified with result
    observability_post_execute     — Obs post-execution snapshot
    governance_validate            — Gov validates; Obs records decision
    {contract}_{op}_end            — Obs closes span

Shared governance / observability symbols are reused across all envelopes.
Contract-specific symbols carry the contract name as a prefix.

Reference: automaton-product-model.md §10 (Global input alphabet)
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Shared envelope symbols (reused by every contract call)
# ---------------------------------------------------------------------------

# Symbol 2 — governance authorization check
GOVERNANCE_AUTHORIZE = "governance_authorize"

# Symbol 3 — observability pre-execution snapshot
OBS_PRE_EXECUTE = "observability_pre_execute"

# Symbol 5 — observability post-execution snapshot
OBS_POST_EXECUTE = "observability_post_execute"

# Symbol 6 — governance validation check
GOVERNANCE_VALIDATE = "governance_validate"

# Error path (replaces symbols 4b–7 on exception)
CONTRACT_ERROR = "contract_error"

# ---------------------------------------------------------------------------
# Agent lifecycle
# ---------------------------------------------------------------------------

AGENT_START = "agent_start"
AGENT_END = "agent_end"
ITERATION_START = "iteration_start"
ITERATION_END = "iteration_end"
SHUTDOWN = "shutdown"
INTERRUPT_SIGNAL = "interrupt_signal"

# ---------------------------------------------------------------------------
# LLM / Model contract  (M_model)
# ---------------------------------------------------------------------------

LLM_START = "model_generate_start"        # Symbol 1
LLM_EXECUTE = "model_generate_execute"    # Symbol 4b
LLM_END = "model_generate_end"            # Symbol 7
LLM_ERROR = "model_generate_error"

LLM_EMBED_START = "model_embed_start"
LLM_EMBED_EXECUTE = "model_embed_execute"
LLM_EMBED_END = "model_embed_end"
LLM_EMBED_ERROR = "model_embed_error"

# ---------------------------------------------------------------------------
# Tool contract  (M_src — stochastic path)
# ---------------------------------------------------------------------------

TOOL_START = "tool_execute_start"         # Symbol 1
TOOL_EXECUTE = "tool_execute_execute"     # Symbol 4b
TOOL_END = "tool_execute_end"             # Symbol 7
TOOL_ERROR = "tool_execute_error"

# ---------------------------------------------------------------------------
# Memory contract  (M_src — rag / inject paths)
# ---------------------------------------------------------------------------

MEMORY_READ_START = "memory_read_start"
MEMORY_READ_EXECUTE = "memory_read_execute"
MEMORY_READ_END = "memory_read_end"
MEMORY_READ_ERROR = "memory_read_error"

MEMORY_WRITE_START = "memory_write_start"
MEMORY_WRITE_EXECUTE = "memory_write_execute"
MEMORY_WRITE_END = "memory_write_end"
MEMORY_WRITE_ERROR = "memory_write_error"

MEMORY_QUERY_START = "memory_query_start"
MEMORY_QUERY_EXECUTE = "memory_query_execute"
MEMORY_QUERY_END = "memory_query_end"
MEMORY_QUERY_ERROR = "memory_query_error"

# ---------------------------------------------------------------------------
# Context assembly  (M_ctx — three sub-phases)
# ---------------------------------------------------------------------------

CTX_COLLECT_START = "ctx_collect_start"
CTX_COLLECT_EXECUTE = "ctx_collect_execute"
CTX_COLLECT_END = "ctx_collect_end"

CTX_FILTER_START = "ctx_filter_start"
CTX_FILTER_EXECUTE = "ctx_filter_execute"
CTX_FILTER_END = "ctx_filter_end"

CTX_ASSEMBLE_START = "ctx_assemble_start"
CTX_ASSEMBLE_EXECUTE = "ctx_assemble_execute"
CTX_ASSEMBLE_END = "ctx_assemble_end"

# Post-tool context merge (same M_ctx, second pass)
CTX_POST_TOOL_COLLECT_START = "ctx_post_tool_collect_start"
CTX_POST_TOOL_COLLECT_EXECUTE = "ctx_post_tool_collect_execute"
CTX_POST_TOOL_COLLECT_END = "ctx_post_tool_collect_end"

# ---------------------------------------------------------------------------
# Transport contract  (M_transport)
# ---------------------------------------------------------------------------

TRANSPORT_SEND_START = "transport_send_start"
TRANSPORT_SEND_EXECUTE = "transport_send_execute"
TRANSPORT_SEND_END = "transport_send_end"
TRANSPORT_SEND_ERROR = "transport_send_error"

TRANSPORT_RECV_START = "transport_recv_start"
TRANSPORT_RECV_EXECUTE = "transport_recv_execute"
TRANSPORT_RECV_END = "transport_recv_end"

# ---------------------------------------------------------------------------
# Session contract  (M_session)
# ---------------------------------------------------------------------------

SESSION_LOAD_START = "session_load_start"
SESSION_LOAD_EXECUTE = "session_load_execute"
SESSION_LOAD_END = "session_load_end"

SESSION_SAVE_START = "session_save_start"
SESSION_SAVE_EXECUTE = "session_save_execute"
SESSION_SAVE_END = "session_save_end"

# ---------------------------------------------------------------------------
# Prompt contract
# ---------------------------------------------------------------------------

PROMPT_FETCH_START = "prompt_fetch_start"
PROMPT_FETCH_EXECUTE = "prompt_fetch_execute"
PROMPT_FETCH_END = "prompt_fetch_end"

# ---------------------------------------------------------------------------
# Delegation contract  (tool envelope + coord dispatch)
# ---------------------------------------------------------------------------

DELEGATION_START = "delegation_start"
DELEGATION_EXECUTE = "delegation_execute"
DELEGATION_END = "delegation_end"
DELEGATION_ERROR = "delegation_error"

# ---------------------------------------------------------------------------
# DP-specific inputs (consumed by M_DP)
# ---------------------------------------------------------------------------

DP_USER_MESSAGE = "user_message"
DP_LLM_RESPONSE = "llm_response"
DP_TOOL_RESULT = "tool_result"
DP_PLAN_READY = "plan_ready"
DP_SENSOR_EVENT = "sensor_event"
DP_FINALIZE = "dp_finalize"

# ---------------------------------------------------------------------------
# Helper: build the 7-symbol envelope for any contract call
# ---------------------------------------------------------------------------

def envelope(contract: str, op: str) -> tuple[str, str, str, str, str, str, str]:
    """Return the 7 symbols for a contract call envelope.

    Usage::

        sym = envelope("model", "generate")
        # sym[0] == "model_generate_start"
        # sym[3] == "model_generate_execute"
        # sym[6] == "model_generate_end"

    The shared governance/observability symbols occupy positions 1, 2, 4, 5.
    """
    return (
        f"{contract}_{op}_start",       # 1 — Obs opens span
        GOVERNANCE_AUTHORIZE,            # 2 — Gov checks
        OBS_PRE_EXECUTE,                 # 3 — Obs pre-snapshot
        f"{contract}_{op}_execute",      # 4b — product notified
        OBS_POST_EXECUTE,                # 5 — Obs post-snapshot
        GOVERNANCE_VALIDATE,             # 6 — Gov validates
        f"{contract}_{op}_end",          # 7 — Obs closes span
    )
