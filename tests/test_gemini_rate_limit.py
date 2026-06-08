"""Tests for Gemini API rate limiting."""

from __future__ import annotations

import time

import pytest

from docbuilder.llm.gemini import GeminiAdapter, ModelUnavailableError
from docbuilder.llm.model_catalog import FREE_MODELS, get_model_spec
from docbuilder.llm.rate_limit import (
    DailyQuotaExceededError,
    GeminiRateLimiter,
    RateLimitConfig,
    apply_model_rate_limits,
    estimate_text_tokens,
    format_rate_limit_usage_line,
    get_rate_limiter,
    is_rate_limit_error,
    load_rate_limit_config,
    max_attempts_for_error,
    parse_retry_after_s,
    rate_limit_config_from_spec,
    reset_rate_limiter_for_tests,
    retry_delay_s,
    sleep_for_retry,
)


def test_load_rate_limit_config_free_default(monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_RATE_LIMIT", raising=False)
    monkeypatch.delenv("GEMINI_RPM", raising=False)
    monkeypatch.delenv("GEMINI_RPD", raising=False)
    monkeypatch.delenv("GEMINI_MIN_INTERVAL_S", raising=False)
    cfg = load_rate_limit_config()
    assert cfg.enabled is True
    assert cfg.rpm == 4
    assert cfg.rpd == 200
    assert cfg.min_interval_s == 12.5


def test_load_rate_limit_config_off(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_RATE_LIMIT", "off")
    cfg = load_rate_limit_config()
    assert cfg.enabled is False


def test_is_rate_limit_error_detects_429() -> None:
    exc = Exception("quota")
    exc.code = 429  # type: ignore[attr-defined]
    assert is_rate_limit_error(exc) is True


def test_retry_delay_longer_for_rate_limits() -> None:
    exc = Exception("RESOURCE_EXHAUSTED")
    assert retry_delay_s(exc, 1) == 15.0
    assert retry_delay_s(exc, 4) == 60.0
    assert retry_delay_s(Exception("server error"), 2, base_delay_s=1.0) == 2.0


def test_parse_retry_after_groq_minutes_seconds() -> None:
    msg = (
        "Rate limit reached on tokens per day (TPD): Limit 500000, Used 493015. "
        "Please try again in 11m39.4944s."
    )
    assert parse_retry_after_s(msg) == pytest.approx(11 * 60 + 39.4944, rel=1e-4)


def test_retry_delay_honors_groq_try_again_hint() -> None:
    exc = Exception("Please try again in 11m39.4944s")
    assert retry_delay_s(exc, 1) == pytest.approx(11 * 60 + 39.4944 + 5.0, rel=1e-3)


def test_sleep_for_retry_notifies_listener(monkeypatch) -> None:
    waits: list[tuple[float, str]] = []

    def listener(delay_s: float, message: str) -> None:
        waits.append((delay_s, message))

    from docbuilder.llm import rate_limit as rl

    rl.set_rate_limit_wait_listener(listener)
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    slept = sleep_for_retry(Exception("Please try again in 2.5s"), 1)
    rl.set_rate_limit_wait_listener(None)
    assert slept == pytest.approx(7.5, rel=1e-3)
    assert waits and waits[0][0] == pytest.approx(7.5, rel=1e-3)


def test_max_attempts_for_rate_limit_error() -> None:
    exc = Exception("rate limit")
    assert max_attempts_for_error(exc, 3) == 8


def test_min_interval_waits_between_calls(monkeypatch) -> None:
    clock = [0.0]
    sleeps: list[float] = []

    monkeypatch.setattr(time, "monotonic", lambda: clock[0])

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(time, "sleep", fake_sleep)

    limiter = GeminiRateLimiter(
        RateLimitConfig(enabled=True, rpm=4, rpd=0, min_interval_s=12.5)
    )
    limiter.acquire()
    limiter.acquire()
    assert sleeps, "second acquire should wait for min interval"
    assert sleeps[0] >= 12.5


def test_sliding_window_waits_when_rpm_exceeded(monkeypatch) -> None:
    clock = [0.0]
    sleeps: list[float] = []

    monkeypatch.setattr(time, "monotonic", lambda: clock[0])

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(time, "sleep", fake_sleep)

    limiter = GeminiRateLimiter(RateLimitConfig(enabled=True, rpm=3, rpd=0, min_interval_s=0.0))
    for _ in range(3):
        limiter.acquire()
    limiter.acquire()
    assert sleeps, "fourth acquire should wait for RPM window"
    assert sleeps[-1] >= 0.0


def test_rpd_blocks_when_daily_cap_reached(monkeypatch, tmp_path) -> None:
    cache = tmp_path / "rpd.json"
    monkeypatch.setenv("GEMINI_RPD_CACHE", str(cache))
    reset_rate_limiter_for_tests()

    limiter = GeminiRateLimiter(RateLimitConfig(enabled=True, rpm=0, rpd=2, min_interval_s=0.0))
    limiter.acquire()
    limiter.record_success()
    limiter.acquire()
    limiter.record_success()
    with pytest.raises(DailyQuotaExceededError):
        limiter.acquire()


def test_generate_content_with_retry_waits_on_rate_limit(monkeypatch) -> None:
    reset_rate_limiter_for_tests()
    monkeypatch.setenv("GEMINI_RATE_LIMIT", "off")

    adapter = GeminiAdapter(api_key="fake")
    attempts = {"n": 0}
    sleeps: list[float] = []

    def fake_client():
        class Models:
            def generate_content(self, *, model, contents, config):
                attempts["n"] += 1
                if attempts["n"] < 2:
                    exc = Exception("429 RESOURCE_EXHAUSTED")
                    exc.code = 429  # type: ignore[attr-defined]
                    raise exc
                return object()

        class Client:
            models = Models()

        return Client()

    monkeypatch.setattr(adapter, "_client", fake_client)
    monkeypatch.setattr(time, "sleep", lambda s: sleeps.append(s))

    adapter._generate_content_with_retry(
        model="gemini-2.5-flash",
        contents="hi",
        config=object(),  # type: ignore[arg-type]
    )
    assert attempts["n"] == 2
    assert sleeps and sleeps[0] == 15.0


def test_generate_content_raises_after_exhausted_retries(monkeypatch) -> None:
    reset_rate_limiter_for_tests()
    monkeypatch.setenv("GEMINI_RATE_LIMIT", "off")

    adapter = GeminiAdapter(api_key="fake")

    def fake_client():
        class Models:
            def generate_content(self, *, model, contents, config):
                exc = Exception("503 service unavailable")
                exc.code = 503  # type: ignore[attr-defined]
                raise exc

        class Client:
            models = Models()

        return Client()

    monkeypatch.setattr(adapter, "_client", fake_client)
    monkeypatch.setattr(time, "sleep", lambda _s: None)

    with pytest.raises(ModelUnavailableError):
        adapter._generate_content_with_retry(
            model="gemini-2.5-flash",
            contents="hi",
            config=object(),  # type: ignore[arg-type]
        )


def test_rate_limit_config_from_spec_uses_rpm_rps_and_tpm() -> None:
    spec = get_model_spec("groq:llama-3.1-8b-instant")
    cfg = rate_limit_config_from_spec(spec)
    assert cfg.model_key == spec.id
    assert cfg.rpm == 30
    assert cfg.rpd == 14_400
    assert cfg.tpm == 6_000
    assert cfg.min_interval_s == pytest.approx(2.1, abs=0.05)


def test_apply_model_rate_limits_sets_global_limiter() -> None:
    reset_rate_limiter_for_tests()
    spec = get_model_spec("gemini:gemini-2.5-flash-lite")
    apply_model_rate_limits(spec)
    snap = get_rate_limiter().usage_snapshot()
    assert snap["model_key"] == spec.id
    assert snap["rpm_limit"] == 30
    assert snap["rpm_used_window"] == 0
    assert snap["rps_limit_approx"] == pytest.approx(0.5, abs=0.01)
    assert snap["tpm_limit"] == 1_000_000


def test_rpm_used_window_counts_recent_acquires() -> None:
    limiter = GeminiRateLimiter(
        RateLimitConfig(
            enabled=True,
            rpm=30,
            rpd=0,
            min_interval_s=0.0,
            tpm=0,
            model_key="test:rpm",
        )
    )
    limiter.acquire()
    limiter.acquire()
    snap = limiter.usage_snapshot()
    assert snap["rpm_used_window"] == 2


def test_format_rate_limit_usage_line_includes_all_counters() -> None:
    line = format_rate_limit_usage_line(
        {
            "enabled": True,
            "model_key": "groq:scout",
            "rpm_used_window": 12,
            "rpm_limit": 30,
            "rpd_used": 400,
            "rpd_limit": 1000,
            "tpm_used_window": 18_400,
            "tpm_limit": 30_000,
            "quota_day": "2026-06-07",
        }
    )
    assert "RPM **12/30**" in line
    assert "RPD **400/1,000**" in line
    assert "TPM **18,400/30,000**" in line
    assert "2026-06-07" in line


def test_all_catalog_models_have_rate_limit_config() -> None:
    for spec in FREE_MODELS:
        cfg = rate_limit_config_from_spec(spec)
        assert cfg.enabled is True
        assert cfg.rpm > 0
        assert cfg.min_interval_s > 0
        assert cfg.model_key == spec.id


def test_tpm_waits_when_minute_cap_would_be_exceeded(monkeypatch) -> None:
    clock = [0.0]
    sleeps: list[float] = []

    monkeypatch.setattr(time, "monotonic", lambda: clock[0])

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(time, "sleep", fake_sleep)

    limiter = GeminiRateLimiter(
        RateLimitConfig(
            enabled=True,
            rpm=0,
            rpd=0,
            min_interval_s=0.0,
            tpm=100,
            model_key="test:tpm",
        )
    )
    limiter.acquire(token_estimate=60)
    limiter.record_success(tokens=60)
    limiter.acquire(token_estimate=50)
    assert sleeps, "second acquire should wait for TPM window"


def test_rpd_is_tracked_per_model_key(monkeypatch, tmp_path) -> None:
    cache = tmp_path / "rpd.json"
    monkeypatch.setenv("GEMINI_RPD_CACHE", str(cache))
    reset_rate_limiter_for_tests()

    limiter_a = GeminiRateLimiter(
        RateLimitConfig(enabled=True, rpm=0, rpd=2, min_interval_s=0.0, model_key="model:a")
    )
    limiter_a.acquire()
    limiter_a.record_success()
    limiter_a.acquire()
    limiter_a.record_success()
    with pytest.raises(DailyQuotaExceededError):
        limiter_a.acquire()

    reset_rate_limiter_for_tests()
    limiter_b = GeminiRateLimiter(
        RateLimitConfig(enabled=True, rpm=0, rpd=2, min_interval_s=0.0, model_key="model:b")
    )
    limiter_b.acquire()
    limiter_b.record_success()


def test_estimate_text_tokens() -> None:
    assert estimate_text_tokens("abcd") == 1
    assert estimate_text_tokens("x" * 400) == 100
