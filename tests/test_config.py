"""DocBuilder project config file."""

from __future__ import annotations

import json

import pytest

from docbuilder.config import (
    CONFIG_FILENAME,
    DocBuilderConfig,
    clear_config_cache,
    load_config,
    load_config_with_source,
    resolve_default_batch_docx_template,
    resolve_outputs_base,
    resolve_runs_base,
)


@pytest.fixture(autouse=True)
def _reset_config_cache() -> None:
    clear_config_cache()
    yield
    clear_config_cache()


def test_load_config_defaults_when_no_file(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    cfg = load_config(force_reload=True)
    assert cfg.runs_dir == "runs"
    assert cfg.greenhouse_board_by_host == {}


def test_load_config_greenhouse_board_by_host(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / CONFIG_FILENAME).write_text(
        json.dumps(
            {
                "greenhouse_board_by_host": {
                    "careers.example.com": "exampleco",
                }
            }
        ),
        encoding="utf-8",
    )
    cfg = load_config(force_reload=True)
    assert cfg.greenhouse_board_by_host["careers.example.com"] == "exampleco"
    assert cfg.greenhouse_board_by_host == {}


def test_load_config_greenhouse_board_by_host(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / CONFIG_FILENAME).write_text(
        json.dumps(
            {
                "greenhouse_board_by_host": {
                    "careers.example.com": "exampleco",
                }
            }
        ),
        encoding="utf-8",
    )
    cfg = load_config(force_reload=True)
    assert cfg.greenhouse_board_by_host["careers.example.com"] == "exampleco"


def test_load_config_reads_file(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / CONFIG_FILENAME).write_text(
        json.dumps({"runs_dir": "my-runs"}), encoding="utf-8"
    )
    cfg = load_config(force_reload=True)
    assert cfg.runs_dir == "my-runs"


def test_resolve_runs_base_relative_to_config_file(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    sub = tmp_path / "proj"
    sub.mkdir()
    (sub / CONFIG_FILENAME).write_text(
        json.dumps({"runs_dir": "out/runs"}), encoding="utf-8"
    )
    monkeypatch.chdir(sub)
    assert resolve_runs_base() == (sub / "out" / "runs").resolve()


def test_docbuilder_config_env_overrides_discovery(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    custom = tmp_path / "custom.json"
    custom.write_text(json.dumps({"runs_dir": "from-env"}), encoding="utf-8")
    (tmp_path / CONFIG_FILENAME).write_text(
        json.dumps({"runs_dir": "ignored"}), encoding="utf-8"
    )
    monkeypatch.setenv("DOCBUILDER_CONFIG", str(custom))
    path, cfg = load_config_with_source(force_reload=True)
    assert path == custom.resolve()
    assert cfg.runs_dir == "from-env"


def test_resolve_outputs_base_env(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / CONFIG_FILENAME).write_text(
        json.dumps({"outputs_dir": "ignored"}), encoding="utf-8"
    )
    monkeypatch.setenv("DOCBUILDER_OUTPUTS_DIR", str(tmp_path / "env-out"))
    clear_config_cache()
    assert resolve_outputs_base(force_reload=True) == (tmp_path / "env-out").resolve()


def test_resolve_default_batch_docx_template_relative(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    tpl = tmp_path / "templates" / "leader.docx"
    tpl.parent.mkdir(parents=True)
    tpl.write_bytes(b"PK")
    (tmp_path / CONFIG_FILENAME).write_text(
        json.dumps({"default_batch_docx_template": "templates/leader.docx"}),
        encoding="utf-8",
    )
    resolved = resolve_default_batch_docx_template(force_reload=True)
    assert resolved == tpl.resolve()


def test_resolve_default_batch_docx_template_missing_returns_none(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / CONFIG_FILENAME).write_text(json.dumps({}), encoding="utf-8")
    assert resolve_default_batch_docx_template(force_reload=True) is None


def test_docbuilder_runs_dir_env_beats_file(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / CONFIG_FILENAME).write_text(
        json.dumps({"runs_dir": "file-runs"}), encoding="utf-8"
    )
    monkeypatch.setenv("DOCBUILDER_RUNS_DIR", str(tmp_path / "env-runs"))
    assert resolve_runs_base() == (tmp_path / "env-runs").resolve()
