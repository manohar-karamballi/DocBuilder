"""Tests for LLM usage tracking context and warnings."""

from __future__ import annotations

from docbuilder.llm.usage_tracker import (
    LLMCallContext,
    TOKEN_USAGE_WARNING_THRESHOLD,
    llm_call_context,
    record_llm_call_complete,
    record_llm_call_start,
    reset_llm_usage_session,
    set_llm_usage_listener,
    token_reduction_warning,
)


def test_call_context_in_listener_payload() -> None:
    reset_llm_usage_session()
    events: list[dict] = []
    set_llm_usage_listener(lambda info: events.append(dict(info)))

    with llm_call_context(
        LLMCallContext(
            label="Formatting review attempt 2",
            operation="review",
            lane="formatter",
            attempt=2,
        )
    ):
        call_n = record_llm_call_start(sent=7000)
        record_llm_call_complete(call_n=call_n, received=800, sent=7000)

    assert events[0]["context_label"] == "Formatting review attempt 2"
    assert events[0]["context_operation"] == "review"
    assert events[1]["sent"] == 7000
    assert events[1]["received"] == 800


def test_token_reduction_warning_threshold() -> None:
    reset_llm_usage_session()
    assert token_reduction_warning() == ""
    record_llm_call_start(sent=TOKEN_USAGE_WARNING_THRESHOLD)
    text = token_reduction_warning()
    assert "Fast quality mode" in text
    assert f"{TOKEN_USAGE_WARNING_THRESHOLD:,}" in text
