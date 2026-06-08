"""Re-export shared model catalog (genai-llm-kit)."""

from genai_llm_kit.model_catalog import *  # noqa: F403

from genai_llm_kit.model_catalog import (
    APP_DEFAULT_MODEL_IDS,
    DEFAULT_MODEL_ID,
    FREE_MODELS,
    ModelSpec,
    Provider,
    app_default_model_id,
    get_model_spec,
    get_model_spec_or_default,
    groq_limits_for_api_model,
    list_free_models,
)

__all__ = [
    "APP_DEFAULT_MODEL_IDS",
    "DEFAULT_MODEL_ID",
    "FREE_MODELS",
    "ModelSpec",
    "Provider",
    "app_default_model_id",
    "get_model_spec",
    "get_model_spec_or_default",
    "groq_limits_for_api_model",
    "list_free_models",
]
