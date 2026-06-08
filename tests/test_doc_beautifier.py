"""DocBeautifier checklist loading and phase helpers."""

from __future__ import annotations

import json

from docbuilder.evaluation.doc_beautifier_schemas import BeautifierChange, DocBeautifierReviewOutput
from docbuilder.evaluation.schemas import Finding, Severity
from docbuilder.pipeline import doc_beautifier as doc_beautifier_mod
from docbuilder.pipeline.doc_beautifier import (
    DocBeautifierPhaseResult,
    discover_doc_beautifier_checklist_path,
    load_doc_beautifier_checklist_text,
    persist_doc_beautifier_result,
    run_doc_beautifier_phase,
)


def test_discover_checklist_prefers_cwd(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "DocBeautifierSkills.md").write_text("custom checklist", encoding="utf-8")
    assert discover_doc_beautifier_checklist_path() == (tmp_path / "DocBeautifierSkills.md").resolve()


def test_load_checklist_fallback_when_missing(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    text = load_doc_beautifier_checklist_text()
    assert "line space" in text.lower() or "sections" in text.lower()


def test_ensure_findings_from_planned_synthesizes_p2(monkeypatch) -> None:
    out = DocBeautifierReviewOutput(
        findings=[],
        planned_changes=[
            BeautifierChange(checklist_item="4", summary="Align team size figures"),
        ],
    )
    lr = doc_beautifier_mod._ensure_findings_from_planned(out)
    assert lr.lane == "formatter"
    assert len(lr.findings) == 1
    assert lr.findings[0].severity == Severity.P2
    assert "BEAUTIFIER_CHECKLIST" in lr.findings[0].code


def test_persist_doc_beautifier_roundtrip(tmp_path) -> None:
    rev = DocBeautifierReviewOutput(
        findings=[Finding(severity=Severity.P2, code="BEAUTIFIER_X", message="ok")],
        planned_changes=[BeautifierChange(checklist_item="1", summary="spacing")],
    )
    result = DocBeautifierPhaseResult(ran=True, planned_changes=rev.planned_changes, review=rev)
    path = tmp_path / "doc_beautifier.json"
    persist_doc_beautifier_result(path, result)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["ran"] is True
    assert len(data["planned_changes"]) == 1


def test_doc_beautifier_review_coerces_alternate_llm_shapes() -> None:
    """Gemini sometimes emits rubric_item instead of severity and int checklist_item."""

    raw = {
        "lane": "formatter",
        "findings": [
            {
                "rubric_item": "P0",
                "code": "BEAUTIFIER_SPACE",
                "message": "Too much vertical gap.",
            },
        ],
        "planned_changes": [
            {"checklist_item": 1, "summary": "Fix spacing"},
            {"checklist_item": 7, "summary": "Bullets"},
        ],
    }
    out = DocBeautifierReviewOutput.model_validate(raw)
    assert out.findings[0].severity == Severity.P0
    assert out.planned_changes[0].checklist_item == "1"
    assert out.planned_changes[1].checklist_item == "7"


def test_run_doc_beautifier_phase_skipped_when_disabled(monkeypatch) -> None:
    monkeypatch.setenv("DOCBUILDER_DOC_BEAUTIFIER", "0")
    from docbuilder.evaluation.schemas import JDSchema, ResumeContent
    from unittest.mock import MagicMock

    adapter = MagicMock()
    jd = JDSchema()
    resume = ResumeContent(summary="x")
    updated, meta = run_doc_beautifier_phase(adapter, jd, resume, kb_context="", seed_resume_json="{}")
    assert updated is resume
    assert meta.skipped_reason == "disabled_via_env"
    adapter.review_doc_beautifier_classic.assert_not_called()
