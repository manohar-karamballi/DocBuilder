"""Per-generation LLM call and token counters (for UI progress and logs)."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterator, List

Listener = Callable[[Dict[str, Any]], None]

_listeners: List[Listener] = []


@dataclass(frozen=True)
class LLMCallContext:
    """Optional label attached to the next LLM call (lane review, builder, draft, etc.)."""

    label: str = ""
    operation: str = ""
    lane: str = ""
    attempt: int = 0


_call_context: ContextVar[LLMCallContext | None] = ContextVar("llm_call_context", default=None)

# Warn in UI when session prompt tokens exceed this (Groq Scout TPD ~500k).
TOKEN_USAGE_WARNING_THRESHOLD = 100_000


@dataclass
class LLMUsageSession:
    api_calls: int = 0
    tokens_sent: int = 0
    tokens_received: int = 0


_session: LLMUsageSession | None = None


def reset_llm_usage_session() -> LLMUsageSession:
    global _session
    _session = LLMUsageSession()
    return _session


def get_llm_usage_session() -> LLMUsageSession:
    global _session
    if _session is None:
        _session = LLMUsageSession()
    return _session


def set_llm_usage_listener(listener: Listener | None) -> None:
    global _listeners
    _listeners = [listener] if listener is not None else []


def get_llm_call_context() -> LLMCallContext | None:
    return _call_context.get()


@contextmanager
def llm_call_context(ctx: LLMCallContext | None) -> Iterator[None]:
    token = _call_context.set(ctx)
    try:
        yield
    finally:
        _call_context.reset(token)


def _context_payload() -> Dict[str, Any]:
    ctx = get_llm_call_context()
    if ctx is None:
        return {}
    return {
        "context_label": ctx.label,
        "context_operation": ctx.operation,
        "context_lane": ctx.lane,
        "context_attempt": ctx.attempt,
    }


def _notify(payload: Dict[str, Any]) -> None:
    for listener in _listeners:
        listener(payload)


def record_llm_call_start(*, sent: int) -> int:
    """Register an outbound prompt; returns 1-based call number.

    ``sent`` should be **prompt tokens only** (not reserved max output).
    """

    sess = get_llm_usage_session()
    sess.api_calls += 1
    sent_n = max(0, int(sent))
    sess.tokens_sent += sent_n
    call_n = sess.api_calls
    _notify(
        {
            "event": "before",
            "call": call_n,
            "sent": sent_n,
            "received": 0,
            "total_sent": sess.tokens_sent,
            "total_received": sess.tokens_received,
            "total_calls": sess.api_calls,
            **_context_payload(),
        }
    )
    return call_n


def record_llm_call_complete(*, call_n: int, received: int, sent: int = 0) -> None:
    """Register model response tokens for a completed call."""

    sess = get_llm_usage_session()
    recv_n = max(0, int(received))
    sess.tokens_received += recv_n
    _notify(
        {
            "event": "after",
            "call": int(call_n),
            "sent": max(0, int(sent)),
            "received": recv_n,
            "total_sent": sess.tokens_sent,
            "total_received": sess.tokens_received,
            "total_calls": sess.api_calls,
            **_context_payload(),
        }
    )


def usage_summary_line() -> str:
    sess = get_llm_usage_session()
    return (
        f"Draft complete — {sess.api_calls} prompt(s) sent, "
        f"~{sess.tokens_sent:,} tokens out, ~{sess.tokens_received:,} tokens in."
    )


def token_reduction_warning(tokens_sent: int | None = None) -> str:
    """Actionable tip when cumulative prompt tokens are high."""

    sent = int(tokens_sent if tokens_sent is not None else get_llm_usage_session().tokens_sent)
    if sent < TOKEN_USAGE_WARNING_THRESHOLD:
        return ""
    return (
        f"**High token usage** (~{sent:,} prompt tokens this listing). "
        "Enable **Fast quality mode**, trim knowledge-repo uploads, "
        "and consider Groq 8B or Gemini Flash-Lite for batch runs."
    )
