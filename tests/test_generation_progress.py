"""Tests for LLM usage tracking and generation progress UI helpers."""

from __future__ import annotations

from docbuilder.llm.usage_tracker import (
    get_llm_usage_session,
    record_llm_call_complete,
    record_llm_call_start,
    reset_llm_usage_session,
    set_llm_usage_listener,
    usage_summary_line,
)
from docbuilder.ui.generation_progress import (
    GenerationProgressUI,
    compact_step_label,
    format_model_banner,
    format_rate_limit_wait_step,
    format_status_markdown,
    format_usage_counters,
    idle_status_from_counters,
)
from docbuilder.llm.model_catalog import get_model_spec


def test_record_llm_calls_accumulate_tokens() -> None:
    reset_llm_usage_session()
    events: list[dict] = []
    set_llm_usage_listener(lambda info: events.append(dict(info)))

    call_n = record_llm_call_start(sent=1000)
    record_llm_call_complete(call_n=call_n, received=500, sent=1000)
    record_llm_call_start(sent=2000)
    record_llm_call_complete(call_n=2, received=800, sent=2000)

    sess = get_llm_usage_session()
    assert sess.api_calls == 2
    assert sess.tokens_sent == 3000
    assert sess.tokens_received == 1300
    assert events[0]["event"] == "before"
    assert events[1]["event"] == "after"
    assert "2 prompt(s)" in usage_summary_line()


def test_compact_step_label_strips_timing_prefix() -> None:
    line = "[+  2.0s this step |   10.0s total] ATS review in progress — attempt 1 of 3."
    assert compact_step_label(line) == "ATS review in progress — attempt 1 of 3."


def test_format_usage_counters() -> None:
    reset_llm_usage_session()
    call_n = record_llm_call_start(sent=1234)
    record_llm_call_complete(call_n=call_n, received=567)
    text = format_usage_counters()
    assert "**Prompts:** 1" in text
    assert "1,234" in text
    assert "567" in text
    spec = get_model_spec("groq:llama-3.1-8b-instant")
    banner = format_model_banner(spec)
    assert "Groq" in banner
    assert "llama-3.1-8b-instant" in banner


def test_format_status_markdown_includes_now_and_counters() -> None:
    reset_llm_usage_session()
    call_n = record_llm_call_start(sent=500)
    record_llm_call_complete(call_n=call_n, received=200)
    body = format_status_markdown(current_step="ATS review…", trace=["step 1", "step 2"])
    assert "**Now:** ATS review…" in body
    assert "**Prompts:** 1" in body
    assert "500" in body
    assert "200" in body
    assert "**Recent steps**" in body


def test_idle_status_from_counters() -> None:
    counters = {
        "api_calls": 3,
        "tokens_sent": 4000,
        "tokens_received": 1200,
        "current_step": "Draft complete",
    }
    text = idle_status_from_counters(counters)
    assert "**Now:** Draft complete" in text
    assert "**Prompts:** 3" in text
    assert "4,000" in text


def test_format_rate_limit_wait_step_includes_timestamps() -> None:
    from datetime import datetime

    line = format_rate_limit_wait_step(
        label="Groq",
        delay_s=900.0,
        started_at=datetime(2026, 6, 5, 14, 32, 5),
    )
    assert line.startswith("[14:32:05] Groq rate limit")
    assert "waiting 15m 0s" in line
    assert "retry ~14:47:05" in line


def test_llm_usage_listener_shows_review_context() -> None:
    reset_llm_usage_session()

    class _Ph:
        def markdown(self, _body: str) -> None:
            pass

    ui = GenerationProgressUI(_Ph())
    ui.llm_usage_listener(
        {
            "event": "after",
            "call": 1,
            "sent": 7400,
            "received": 820,
            "total_sent": 7400,
            "total_received": 820,
            "context_label": "Formatting review attempt 1",
            "context_operation": "review",
        }
    )
    assert "Formatting review attempt 1" in ui.trace[-1]
    assert "7,400" in ui.trace[-1]
    assert "820" in ui.trace[-1]
