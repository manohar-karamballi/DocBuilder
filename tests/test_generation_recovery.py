"""Partial generation / DocBeautifier resume file helpers."""

from __future__ import annotations

import json
from pathlib import Path

from docbuilder.evaluation.schemas import JDSchema, ResumeContent
from docbuilder.pipeline.generation_recovery import (
    clear_generation_resume_files,
    load_pending_doc_beautifier_snapshot,
    write_pending_doc_beautifier_resume,
)
def test_write_and_load_pending_beautifier_classic(tmp_path: Path) -> None:
    jd = JDSchema(must_have=["x"])
    resume = ResumeContent(summary="s", skills=[], experience=[])
    err = "model timeout"
    write_pending_doc_beautifier_resume(
        tmp_path,
        jd=jd,
        error_message=err,
        kb_context="kb",
        seed_resume_json="{}",
        fmt="classic",
        post_gauntlet_resume=resume,
    )
    data = load_pending_doc_beautifier_snapshot(tmp_path)
    assert data is not None
    assert data["pending_step"] == "doc_beautifier"
    assert err in data["error_message"]
    assert (tmp_path / "generation_failure.txt").is_file()
    clear_generation_resume_files(tmp_path)
    assert load_pending_doc_beautifier_snapshot(tmp_path) is None


def test_clear_removes_resume_json(tmp_path: Path) -> None:
    p = tmp_path / "generation_resume.json"
    p.write_text(json.dumps({"pending_step": "doc_beautifier"}), encoding="utf-8")
    clear_generation_resume_files(tmp_path)
    assert not p.is_file()
