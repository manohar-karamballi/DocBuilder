"""Re-export shared rate limiting (genai-llm-kit), scoped to Doc Builder cache."""

from genai_llm_kit.rate_limit import (
    DailyQuotaExceededError,
    GeminiRateLimiter,
    RateLimitConfig,
    TokenQuotaExceededError,
    apply_model_rate_limits,
    estimate_text_tokens,
    format_rate_limit_usage_line as _format_rate_limit_usage_line,
    get_rate_limiter,
    is_rate_limit_error,
    load_rate_limit_config,
    max_attempts_for_error,
    notify_rate_limit_wait,
    parse_retry_after_s,
    rate_limit_config_from_spec,
    reset_rate_limiter_for_tests,
    retry_delay_s,
    set_cache_app_slug,
    set_rate_limit_wait_listener,
    sleep_for_retry,
)

set_cache_app_slug("docbuilder")


def format_rate_limit_usage_line(
    snapshot,
    *,
    app_label: str = "DocBuilder",
):
    return _format_rate_limit_usage_line(snapshot, app_label=app_label)


__all__ = [
    "DailyQuotaExceededError",
    "GeminiRateLimiter",
    "RateLimitConfig",
    "TokenQuotaExceededError",
    "apply_model_rate_limits",
    "estimate_text_tokens",
    "format_rate_limit_usage_line",
    "get_rate_limiter",
    "is_rate_limit_error",
    "load_rate_limit_config",
    "max_attempts_for_error",
    "notify_rate_limit_wait",
    "parse_retry_after_s",
    "rate_limit_config_from_spec",
    "reset_rate_limiter_for_tests",
    "retry_delay_s",
    "set_rate_limit_wait_listener",
    "sleep_for_retry",
]
