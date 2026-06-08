"""Tests for Gemini failure formatting helpers."""

from __future__ import annotations

import pytest

from docbuilder.llm.gemini import ModelUnavailableError
from docbuilder.llm.gemini_errors import (
    enrich_interrupt_message,
    format_gauntlet_interrupt_log_lines,
    gemini_failure_guidance,
    parse_google_quota_error,
    split_interrupt_detail,
    summarize_google_api_error,
)
from docbuilder.llm.rate_limit import DailyQuotaExceededError
from docbuilder.pipeline.orchestrator import GauntletCheckpoint, GauntletInterruptedError
from docbuilder.evaluation.schemas import ResumeContent

GOOGLE_429_SAMPLE = (
    "429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': "
    "'You exceeded your current quota, please check your plan and billing details. "
    "Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, "
    "limit: 20, model: gemini-2.5-flash Please retry in 195.778695ms.', "
    "'status': 'RESOURCE_EXHAUSTED'}}"
)


def test_parse_google_quota_error_user_sample() -> None:
    info = parse_google_quota_error(GOOGLE_429_SAMPLE)
    assert info.limit == 20
    assert info.model == "gemini-2.5-flash"
    assert info.free_tier is True
    assert info.retry_after_s is not None
    assert info.retry_after_s < 1.0


def test_summarize_google_api_error_not_huge_json() -> None:
    exc = Exception(GOOGLE_429_SAMPLE)
    exc.code = 429  # type: ignore[attr-defined]
    summary = summarize_google_api_error(exc)
    assert "quota limit 20" in summary
    assert "gemini-2.5-flash" in summary
    assert len(summary) < 400


def test_model_unavailable_error_carries_google_detail() -> None:
    root = Exception(GOOGLE_429_SAMPLE)
    root.code = 429  # type: ignore[attr-defined]
    err = ModelUnavailableError(
        "Model is temporarily unavailable after 8 retries.",
        cause_exc=root,
        attempts=8,
    )
    assert "quota limit 20" in err.google_detail


def test_guidance_daily_cap_when_fast_mode_on() -> None:
    root = Exception(GOOGLE_429_SAMPLE)
    model_err = ModelUnavailableError("after 8 retries", cause_exc=root, attempts=8)
    msg = gemini_failure_guidance(
        model_err,
        fast_quality_mode=True,
        exhausted_retries=True,
    )
    assert "already on" in msg
    assert "Turn on **Fast quality mode**" not in msg
    assert "daily" in msg.lower()
    assert "1 hour will not help" in msg


def test_format_gauntlet_interrupt_log_lines_includes_google_detail() -> None:
    root = Exception(GOOGLE_429_SAMPLE)
    root.code = 429  # type: ignore[attr-defined]
    model_err = ModelUnavailableError("after 8 retries", cause_exc=root, attempts=8)
    gauntlet_err = GauntletInterruptedError(
        "Recruiter screen revision stopped: after 8 retries",
        GauntletCheckpoint(
            lane_index=1,
            attempt_number=3,
            phase="builder_after_fail",
            resume=ResumeContent(summary="x", skills=[], experience=[]),
        ),
    )
    gauntlet_err.__cause__ = model_err
    lines = format_gauntlet_interrupt_log_lines(gauntlet_err, fast_quality_mode=True)
    assert any(line.startswith("Google API detail:") for line in lines)
    assert any("already on" in line for line in lines)


def test_gemini_failure_guidance_daily_quota() -> None:
    msg = gemini_failure_guidance(DailyQuotaExceededError("daily cap"))
    assert "midnight Pacific" in msg


def test_split_interrupt_detail() -> None:
    text = (
        "Recruiter stopped\n\n"
        "Google API detail: HTTP 429 — quota limit 20\n"
        "Suggested action: Wait until tomorrow"
    )
    cause, google, guidance = split_interrupt_detail(text)
    assert cause == "Recruiter stopped"
    assert "quota limit 20" in google
    assert guidance == "Wait until tomorrow"


GROQ_TPD_SAMPLE = (
    "Rate limit reached for model `meta-llama/llama-4-scout-17b-16e-instruct` "
    "in organization `org_01ktfc6v18e5s8gny1yz1er559` service tier `on_demand` "
    "on tokens per day (TPD): Limit 500000, Used 493015, Requested 11033. "
    "Please try again in 11m39.4944s."
)


def test_parse_groq_tpd_error() -> None:
    info = parse_google_quota_error(GROQ_TPD_SAMPLE)
    assert info.provider == "groq"
    assert info.limit == 500_000
    assert info.used == 493_015
    assert info.retry_after_s is not None
    assert info.retry_after_s == pytest.approx(11 * 60 + 39.4944, rel=1e-4)


def test_guidance_groq_tpd_exhausted_retries() -> None:
    root = Exception(GROQ_TPD_SAMPLE)
    root.code = 429  # type: ignore[attr-defined]
    model_err = ModelUnavailableError("after 8 retries", cause_exc=root, attempts=8)
    msg = gemini_failure_guidance(model_err, fast_quality_mode=True, exhausted_retries=True)
    assert "Groq rate limit" in msg
    assert "493,015/500,000" in msg
    assert "Resume batch" in msg


def test_format_gauntlet_interrupt_log_lines_groq_label() -> None:
    root = Exception(GROQ_TPD_SAMPLE)
    root.code = 429  # type: ignore[attr-defined]
    model_err = ModelUnavailableError("after 8 retries", cause_exc=root, attempts=8)
    gauntlet_err = GauntletInterruptedError(
        "Formatting review stopped",
        GauntletCheckpoint(
            lane_index=0,
            attempt_number=1,
            phase="review",
            resume=ResumeContent(summary="x", skills=[], experience=[]),
        ),
    )
    gauntlet_err.__cause__ = model_err
    lines = format_gauntlet_interrupt_log_lines(gauntlet_err, fast_quality_mode=True)
    assert any(line.startswith("Groq API detail:") for line in lines)


def test_enrich_interrupt_message_from_log() -> None:
    log = (
        "Recruiter stopped: unavailable\n"
        "Google API detail: HTTP 429 — quota limit 20\n"
        "Suggested action: Wait until tomorrow\n"
    )
    out = enrich_interrupt_message("Recruiter stopped: unavailable", log)
    assert "Google API detail:" in out
    assert "Suggested action:" in out
    assert out.count("Suggested action:") == 1
