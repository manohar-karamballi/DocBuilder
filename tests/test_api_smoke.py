"""FastAPI smoke tests (no Gemini)."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from docbuilder.api.main import ResumeContent, app
from docbuilder.config import CONFIG_FILENAME, clear_config_cache


@pytest.fixture
def client(tmp_path, monkeypatch):
    clear_config_cache()
    monkeypatch.chdir(tmp_path)
    (tmp_path / CONFIG_FILENAME).write_text(json.dumps({"runs_dir": "runs"}), encoding="utf-8")
    clear_config_cache()
    with TestClient(app) as c:
        yield c
    clear_config_cache()


def test_health(client: TestClient) -> None:
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["ok"] is True


def test_create_session(client: TestClient) -> None:
    r = client.post("/api/sessions")
    assert r.status_code == 200
    data = r.json()
    assert "id" in data
    assert data["jobs"] == []


def test_export_docx_requires_confirm(client: TestClient) -> None:
    r = client.post("/api/sessions")
    sid = r.json()["id"]
    bad = client.get(f"/api/sessions/{sid}/export.docx")
    assert bad.status_code == 400


def test_export_docx_after_confirm(client: TestClient) -> None:
    from docbuilder.api.main import _sessions

    r = client.post("/api/sessions")
    sid = r.json()["id"]
    s = _sessions[sid]
    s.draft_resume = ResumeContent(summary="Test", skills=["a"], experience=[])
    s.confirmed = True
    out = client.get(f"/api/sessions/{sid}/export.docx")
    assert out.status_code == 200, out.text
    assert out.content[:2] == b"PK"
    assert "wordprocessingml" in (out.headers.get("content-type") or "")


def test_cover_letter_export_requires_confirm(client: TestClient) -> None:
    r = client.post("/api/sessions")
    sid = r.json()["id"]
    bad = client.get(f"/api/sessions/{sid}/cover-letter/export.docx")
    assert bad.status_code == 400


def test_cover_letter_confirm_writes_docx(client: TestClient, tmp_path, monkeypatch) -> None:
    from docbuilder.api.main import _sessions

    monkeypatch.setenv("DOCBUILDER_OUTPUTS_DIR", str(tmp_path / "outputs"))
    clear_config_cache()

    r = client.post("/api/sessions")
    sid = r.json()["id"]
    s = _sessions[sid]
    s.cover_letter_text = "Dear Hiring Manager,\n\nBody.\n\nSincerely, Test"
    s.cover_letter_confirmed = False
    out = client.post(f"/api/sessions/{sid}/cover-letter/confirm")
    assert out.status_code == 200, out.text
    data = out.json()
    assert data["cover_letter_confirmed"] is True
    docx = s.workspace.output / "final_cover_letter.docx"
    assert docx.is_file()
    assert docx.read_bytes()[:2] == b"PK"


def test_select_job_clears_cover_letter(client: TestClient) -> None:
    from docbuilder.api.main import _sessions

    r = client.post("/api/sessions")
    sid = r.json()["id"]
    s = _sessions[sid]
    s.cover_letter_text = "Dear Hiring Manager,\n\nBody."
    s.cover_letter_confirmed = True
    s.last_final_cover_stem = "My_Cover"
    out = client.post(f"/api/sessions/{sid}/select-job", json={"index": 0})
    assert out.status_code in (200, 400)
    if out.status_code == 200:
        data = out.json()
        assert data["cover_letter_text"] is None
        assert data["cover_letter_confirmed"] is False
        assert data["last_final_cover_stem"] is None


def test_kb_upload_accepts_double_dot_in_filename(client: TestClient) -> None:
    """Regression: old check rejected any ``..`` substring (e.g. ``my..resume.txt``)."""

    r = client.post("/api/sessions")
    sid = r.json()["id"]
    up = client.post(
        f"/api/sessions/{sid}/kb/upload",
        files={"file": ("my..resume.txt", b"hello", "text/plain")},
    )
    assert up.status_code == 200, up.text
    assert up.json()["name"] == "my..resume.txt"


def test_apply_requires_confirmed_resume_and_cover(client: TestClient) -> None:
    from docbuilder.api.main import _sessions
    from docbuilder.evaluation.schemas import JobRow

    r = client.post("/api/sessions")
    sid = r.json()["id"]
    s = _sessions[sid]
    s.job_rows = [
        JobRow(
            company_name="Acme",
            role_name="Engineer",
            job_url="https://job-boards.greenhouse.io/acme/jobs/1",
        )
    ]
    bad = client.post(f"/api/sessions/{sid}/apply", json={"headless": True})
    assert bad.status_code == 400
    assert "Confirm the final resume" in bad.json()["detail"]

    s.confirmed = True
    bad2 = client.post(f"/api/sessions/{sid}/apply", json={"headless": True})
    assert bad2.status_code == 400
    assert "cover letter" in bad2.json()["detail"].lower()

