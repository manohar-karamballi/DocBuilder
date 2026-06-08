"""Shared helpers for eval tests."""

from __future__ import annotations

from typing import Optional

import pytest

from docbuilder.llm.env_keys import api_key_from_env


@pytest.fixture(scope="module")
def gemini_key() -> Optional[str]:
    # Must match google-genai: GOOGLE_API_KEY precedes GEMINI_API_KEY when both set.
    return api_key_from_env()
