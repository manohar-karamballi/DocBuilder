"""LLM adapters (Gemini, Groq).

``GeminiAdapter`` / ``GroqAdapter`` are loaded lazily so ``import docbuilder.llm.env_keys`` does not
import heavy provider SDKs unnecessarily.
"""

from __future__ import annotations

import importlib
from typing import Any

from docbuilder.llm.env_keys import api_key_from_env
from docbuilder.llm.llm_factory import create_llm_adapter, default_model_id, groq_api_key_from_env
from docbuilder.llm.masking import format_masked_api_key
from docbuilder.llm.model_catalog import FREE_MODELS, get_model_spec, get_model_spec_or_default

__all__ = [
    "FREE_MODELS",
    "GeminiAdapter",
    "GroqAdapter",
    "api_key_from_env",
    "create_llm_adapter",
    "default_model_id",
    "format_masked_api_key",
    "get_model_spec",
    "get_model_spec_or_default",
    "groq_api_key_from_env",
]


def __getattr__(name: str) -> Any:
    if name == "GeminiAdapter":
        g = importlib.import_module("docbuilder.llm.gemini")
        return g.GeminiAdapter
    if name == "GroqAdapter":
        g = importlib.import_module("docbuilder.llm.groq")
        return g.GroqAdapter
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
