"""Config path resolution for web assets."""

from __future__ import annotations

import json

import pytest

from docbuilder.config import CONFIG_FILENAME, clear_config_cache, resolve_path_relative_to_config


@pytest.fixture(autouse=True)
def _cache() -> None:
    clear_config_cache()
    yield
    clear_config_cache()


def test_resolve_path_relative_to_config_file(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    sub = tmp_path / "proj"
    sub.mkdir()
    (sub / "data").mkdir()
    (sub / "data" / "jobs.xlsx").write_bytes(b"")
    (sub / CONFIG_FILENAME).write_text(json.dumps({"runs_dir": "runs"}), encoding="utf-8")
    monkeypatch.chdir(sub)
    p = resolve_path_relative_to_config("data/jobs.xlsx")
    assert p == (sub / "data" / "jobs.xlsx").resolve()
