"""Run workspace layout — step 1 on-disk storage."""

from __future__ import annotations

import pytest

from docbuilder.config import resolve_runs_base
from docbuilder.storage.run_workspace import (
    RunWorkspace,
    ensure_run_workspace,
    new_run_id,
    sanitize_run_id,
)


def test_sanitize_run_id_allows_uuid_like() -> None:
    rid = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"
    assert sanitize_run_id(rid) == rid


def test_sanitize_run_id_strips_unsafe_characters() -> None:
    assert sanitize_run_id("my/../run") == "myrun"
    assert sanitize_run_id("bad id!") == "badid"


def test_sanitize_run_id_empty_raises() -> None:
    with pytest.raises(ValueError, match="run_id"):
        sanitize_run_id("")


def test_new_run_id_is_unique_hex() -> None:
    a = new_run_id()
    b = new_run_id()
    assert a != b
    assert len(a) == 32
    assert all(c in "0123456789abcdef" for c in a)


def test_ensure_run_workspace_creates_layout(tmp_path) -> None:
    ws = ensure_run_workspace(tmp_path, "test-run-001")
    assert isinstance(ws, RunWorkspace)
    assert ws.root == tmp_path / "test-run-001"
    assert ws.uploads == ws.root / "uploads"
    assert ws.output == ws.root / "output"
    assert ws.logs == ws.root / "logs"
    assert ws.uploads.is_dir()
    assert ws.output.is_dir()
    assert ws.logs.is_dir()


def test_ensure_run_workspace_uses_sanitized_id_for_path(tmp_path) -> None:
    ws = ensure_run_workspace(tmp_path, "Hello World")
    assert " " not in str(ws.root)
    assert ws.root.name == "HelloWorld"


def test_resolve_runs_base_env_override(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("DOCBUILDER_RUNS_DIR", str(tmp_path / "custom"))
    assert resolve_runs_base() == (tmp_path / "custom").resolve()
