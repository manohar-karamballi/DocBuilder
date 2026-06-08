"""Placeholder for live Gemini evals — opt-in when API key is present."""

import os

import pytest

pytestmark = [pytest.mark.eval, pytest.mark.live_llm]


def test_live_llm_evals_not_run_without_key() -> None:
    """When no key, we skip; when key present, future tests can run harness."""

    if not os.environ.get("GEMINI_API_KEY"):
        pytest.skip("GEMINI_API_KEY not set — live LLM evals are opt-in")
