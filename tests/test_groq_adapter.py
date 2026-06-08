"""Tests for Groq adapter HTTP transport."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.genai import types

from docbuilder.llm.groq import (
    GROQ_MIN_OUTPUT,
    GroqAdapter,
    _cap_groq_max_tokens,
    _groq_http_error,
)
from docbuilder.llm.model_catalog import get_model_spec, groq_limits_for_api_model
from docbuilder.llm.rate_limit import RateLimitConfig, reset_rate_limiter_for_tests
from docbuilder.llm.rate_limit import GeminiRateLimiter
import docbuilder.llm.rate_limit as rate_limit_mod


@pytest.fixture(autouse=True)
def _disable_rate_limit(monkeypatch) -> None:
    reset_rate_limiter_for_tests()
    monkeypatch.setattr(
        rate_limit_mod,
        "get_rate_limiter",
        lambda: GeminiRateLimiter(RateLimitConfig(enabled=False, rpm=0, rpd=0, min_interval_s=0.0)),
    )


def test_groq_generate_content_returns_text(monkeypatch) -> None:
    adapter = GroqAdapter(api_key="gsk_test", review_model="llama-3.1-8b-instant", build_model="llama-3.1-8b-instant")

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "choices": [{"message": {"content": '{"summary": "Hello"}'}, "finish_reason": "stop"}]
    }

    mock_http = MagicMock()
    mock_http.post.return_value = mock_resp
    monkeypatch.setattr(adapter, "_http", lambda: mock_http)

    config = types.GenerateContentConfig(
        system_instruction="Return JSON",
        temperature=0.2,
        response_mime_type="application/json",
    )
    out = adapter._generate_content_with_retry(
        model="llama-3.1-8b-instant",
        contents='{"task": "test"}',
        config=config,
    )
    assert out.text == '{"summary": "Hello"}'
    payload = mock_http.post.call_args.kwargs["json"]
    assert payload["response_format"] == {"type": "json_object"}


def test_groq_adapter_uses_catalog_model_id() -> None:
    spec = get_model_spec("groq:llama-3.3-70b-versatile")
    adapter = GroqAdapter(api_key="x", review_model=spec.model_id, build_model=spec.model_id)
    assert adapter.build_model == "llama-3.3-70b-versatile"


def test_groq_caps_max_tokens_when_prompt_is_large() -> None:
    messages = [
        {"role": "system", "content": "Return JSON only."},
        {"role": "user", "content": "x" * 24_000},
    ]
    capped = _cap_groq_max_tokens(
        model="llama-3.1-8b-instant",
        messages=messages,
        requested=8192,
    )
    assert GROQ_MIN_OUTPUT <= capped < 8192


def test_groq_scout_allows_large_prompts() -> None:
    messages = [
        {"role": "system", "content": "Return JSON only."},
        {"role": "user", "content": "x" * 24_000},
    ]
    capped = _cap_groq_max_tokens(
        model="meta-llama/llama-4-scout-17b-16e-instruct",
        messages=messages,
        requested=8192,
    )
    assert capped == 8192


def test_groq_rejects_prompt_larger_than_context() -> None:
    messages = [{"role": "user", "content": "x" * 40_000}]
    with pytest.raises(RuntimeError, match="Prompt too large"):
        _cap_groq_max_tokens(
            model="llama-3.1-8b-instant",
            messages=messages,
            requested=4096,
        )


def test_groq_generate_content_caps_payload_max_tokens(monkeypatch) -> None:
    adapter = GroqAdapter(
        api_key="gsk_test",
        review_model="llama-3.1-8b-instant",
        build_model="llama-3.1-8b-instant",
    )

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "choices": [{"message": {"content": '{"summary": "Hello"}'}, "finish_reason": "stop"}]
    }

    mock_http = MagicMock()
    mock_http.post.return_value = mock_resp
    monkeypatch.setattr(adapter, "_http", lambda: mock_http)

    config = types.GenerateContentConfig(
        system_instruction="Return JSON",
        temperature=0.2,
        response_mime_type="application/json",
        max_output_tokens=8192,
    )
    adapter._generate_content_with_retry(
        model="llama-3.1-8b-instant",
        contents="y" * 20_000,
        config=config,
    )
    payload = mock_http.post.call_args.kwargs["json"]
    assert payload["max_tokens"] < 8192


def test_groq_limits_for_api_model() -> None:
    ctx, max_out = groq_limits_for_api_model("meta-llama/llama-4-scout-17b-16e-instruct")
    assert ctx == 131_072
    assert max_out == 8_192


def test_groq_http_error_extracts_message() -> None:
    resp = MagicMock()
    resp.status_code = 400
    resp.text = '{"error":{"message":"max_tokens too high","type":"invalid_request_error"}}'
    resp.json.return_value = {"error": {"message": "max_tokens too high", "type": "invalid_request_error"}}
    exc = _groq_http_error(resp)
    assert "max_tokens too high" in str(exc)
    assert exc.code == 400
