"""Tests for apply document path resolution."""

from __future__ import annotations

from docbuilder.apply.documents import resolve_apply_document_paths


def test_resolve_prefers_company_stem_docx(tmp_path) -> None:
    run_out = tmp_path / "output"
    run_out.mkdir()
    company = tmp_path / "Acme" / "Role" / "Manohar_Karamballi.docx"
    company.parent.mkdir(parents=True)
    company.write_bytes(b"resume")
    (run_out / "final_resume.docx").write_bytes(b"default")

    docs = resolve_apply_document_paths(
        run_out,
        resume_stem="Manohar_Karamballi",
        company_resume_docx=company,
    )
    assert docs.resume_path == company
    assert docs.resume_upload_name == "Manohar_Karamballi.docx"


def test_resolve_run_stem_before_default(tmp_path) -> None:
    run_out = tmp_path / "output"
    run_out.mkdir()
    named = run_out / "Custom_Resume.docx"
    named.write_bytes(b"resume")
    (run_out / "final_resume.docx").write_bytes(b"default")

    docs = resolve_apply_document_paths(run_out, resume_stem="Custom_Resume")
    assert docs.resume_path == named
    assert docs.resume_upload_name == "Custom_Resume.docx"
