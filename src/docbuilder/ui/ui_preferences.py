"""Persisted Streamlit UI preferences (model choice, etc.) — via genai-llm-kit."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from docbuilder.config import load_config_with_source
from docbuilder.llm.model_catalog import DEFAULT_MODEL_ID, get_model_spec_or_default
from genai_llm_kit import preferences as _prefs

APP = "docbuilder"
PREFERENCES_FILENAME = _prefs.PREFERENCES_FILENAME


def _sync_preferences_dir() -> None:
    config_path, _ = load_config_with_source()
    if config_path is not None:
        _prefs.set_preferences_dir(APP, config_path.parent)
    else:
        _prefs.set_preferences_dir(APP, Path.home() / ".cache" / APP)


def preferences_path() -> Path:
    load_config_with_source(force_reload=True)
    _sync_preferences_dir()
    return _prefs.preferences_path(APP)


def read_ui_preferences() -> dict[str, Any]:
    load_config_with_source(force_reload=True)
    _sync_preferences_dir()
    return _prefs.read_ui_preferences(APP)


def write_ui_preferences(updates: dict[str, Any]) -> Path:
    _sync_preferences_dir()
    return _prefs.write_ui_preferences(APP, updates)


def saved_llm_model_id() -> Optional[str]:
    _sync_preferences_dir()
    return _prefs.saved_llm_model_id(APP)


def save_llm_model_id(model_id: str) -> Path:
    _sync_preferences_dir()
    return _prefs.save_llm_model_id(APP, model_id)


def default_llm_model_id() -> str:
    _sync_preferences_dir()
    return _prefs.default_llm_model_id(APP)
