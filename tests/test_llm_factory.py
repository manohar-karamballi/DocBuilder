"""Tests for LLM model catalog and factory."""

from __future__ import annotations

import pytest

from docbuilder.llm.llm_factory import (
    create_llm_adapter,
    groq_api_key_from_env,
    resolve_api_key_for_model,
)
from docbuilder.llm.model_catalog import FREE_MODELS, get_model_spec, list_free_models
from docbuilder.llm.rate_limit import get_rate_limiter, reset_rate_limiter_for_tests


def test_free_models_include_gemini_and_groq() -> None:
    providers = {m.provider for m in FREE_MODELS}
    assert providers == {"gemini", "groq"}
    assert len(list_free_models(provider="groq")) >= 4


def test_model_limits_summary_includes_rpm_rpd() -> None:
    spec = get_model_spec("gemini:gemini-2.5-flash")
    summary = spec.limits_summary()
    assert "RPM" in summary
    assert "RPD" in summary
    assert "RPS" in summary


def test_create_gemini_adapter_applies_model_limits(monkeypatch) -> None:
    reset_rate_limiter_for_tests()
    spec = get_model_spec("gemini:gemini-2.5-flash")
    create_llm_adapter(spec=spec, api_key="fake-gemini")
    snap = get_rate_limiter().usage_snapshot()
    assert snap["rpm_limit"] == spec.rpm
    assert snap["rpd_limit"] == spec.rpd


def test_create_groq_adapter_applies_model_limits(monkeypatch) -> None:
    reset_rate_limiter_for_tests()
    spec = get_model_spec("groq:llama-3.1-8b-instant")
    adapter = create_llm_adapter(spec=spec, api_key="fake-groq")
    assert adapter.review_model == "llama-3.1-8b-instant"
    snap = get_rate_limiter().usage_snapshot()
    assert snap["rpm_limit"] == 30
    assert snap["rps_limit_approx"] == pytest.approx(0.5, abs=0.01)
    assert snap["rpd_limit"] == 14_400
    assert snap["tpm_limit"] == 6_000


def test_resolve_api_key_for_model(monkeypatch) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    spec = get_model_spec("groq:llama-3.3-70b-versatile")
    assert resolve_api_key_for_model(spec, groq_key="gsk_test") == "gsk_test"
    with pytest.raises(KeyError):
        get_model_spec("unknown:model")


def test_groq_api_key_from_env_strips_duplicate_prefix(monkeypatch) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "GROQ_API_KEY=gsk_real")
    assert groq_api_key_from_env() == "gsk_real"


def test_gemma_models_in_catalog() -> None:
    spec_31b = get_model_spec("gemini:gemma-4-31b-it")
    assert spec_31b.model_id == "gemma-4-31b-it"
    assert spec_31b.context_tokens == 262_144
    assert "Gemma ·" in spec_31b.selectbox_label()
    assert "Gemini ·" not in spec_31b.selectbox_label()

    spec_26b = get_model_spec("gemini:gemma-4-26b-a4b-it")
    assert spec_26b.model_id == "gemma-4-26b-a4b-it"
    assert "Gemma ·" in spec_26b.selectbox_label()

    gemma_ids = [
        m.id for m in list_free_models(provider="gemini") if m.model_id.startswith("gemma")
    ]
    assert gemma_ids == ["gemini:gemma-4-31b-it", "gemini:gemma-4-26b-a4b-it"]
