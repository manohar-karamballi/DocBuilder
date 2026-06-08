"""Factory for LLM adapters and API key resolution."""

from __future__ import annotations

import os
from typing import Any, Optional, Protocol

from docbuilder.llm.gemini import GeminiAdapter
from docbuilder.llm.groq import GroqAdapter
from docbuilder.llm.model_catalog import DEFAULT_MODEL_ID, ModelSpec, get_model_spec_or_default
from docbuilder.llm.rate_limit import apply_model_rate_limits
from genai_llm_kit.env_keys import api_key_from_env
from genai_llm_kit.keys import groq_api_key_from_env, resolve_api_key_for_model


class LLMAdapter(Protocol):
    """Structural type shared by Gemini and Groq adapters."""

    review_model: str
    build_model: str

    def as_reviewer(self): ...
    def as_builder(self): ...
    def as_template_reviewer(self, *, extra_context: str = ""): ...
    def as_template_builder(self, *, extra_context: str = ""): ...


def create_llm_adapter(*, spec: ModelSpec, api_key: str) -> Any:
    """Build a provider adapter and apply that model's free-tier rate limits."""

    apply_model_rate_limits(spec)
    key = api_key.strip()
    if spec.provider == "gemini":
        return GeminiAdapter(
            api_key=key,
            review_model=spec.model_id,
            build_model=spec.model_id,
        )
    if spec.provider == "groq":
        return GroqAdapter(
            api_key=key,
            review_model=spec.model_id,
            build_model=spec.model_id,
        )
    raise ValueError(f"Unsupported provider: {spec.provider}")


def create_llm_adapter_by_id(*, model_id: str | None, api_key: str) -> Any:
    spec = get_model_spec_or_default(model_id)
    return create_llm_adapter(spec=spec, api_key=api_key)


def default_model_id() -> str:
    return DEFAULT_MODEL_ID


__all__ = [
    "LLMAdapter",
    "api_key_from_env",
    "create_llm_adapter",
    "create_llm_adapter_by_id",
    "default_model_id",
    "groq_api_key_from_env",
    "resolve_api_key_for_model",
]
