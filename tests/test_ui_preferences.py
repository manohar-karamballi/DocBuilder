"""Tests for persisted UI preferences."""

from __future__ import annotations

from docbuilder.config import clear_config_cache
from docbuilder.llm.model_catalog import DEFAULT_MODEL_ID
from docbuilder.ui.ui_preferences import (
    preferences_path,
    read_ui_preferences,
    save_llm_model_id,
    saved_llm_model_id,
    write_ui_preferences,
)


def test_save_and_load_llm_model_id(tmp_path, monkeypatch) -> None:
    cfg = tmp_path / "docbuilder.json"
    cfg.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("DOCBUILDER_CONFIG", str(cfg))
    clear_config_cache()

    path = save_llm_model_id("groq:llama-3.1-8b-instant")
    assert path == tmp_path / "ui_preferences.json"
    assert path.is_file()
    assert saved_llm_model_id() == "groq:llama-3.1-8b-instant"


def test_invalid_saved_model_falls_back_to_default(tmp_path, monkeypatch) -> None:
    cfg = tmp_path / "docbuilder.json"
    cfg.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("DOCBUILDER_CONFIG", str(cfg))
    clear_config_cache()
    write_ui_preferences({"llm_model_id": "not-a-real-model"})

    assert saved_llm_model_id() == DEFAULT_MODEL_ID


def test_preferences_path_beside_config(tmp_path, monkeypatch) -> None:
    cfg = tmp_path / "docbuilder.json"
    cfg.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("DOCBUILDER_CONFIG", str(cfg))
    clear_config_cache()
    assert preferences_path() == tmp_path / "ui_preferences.json"
