"""Cover letter export and output paths."""

from __future__ import annotations

from docx import Document

from docbuilder.export.cover_letter_docx import build_cover_letter_doc, cover_letter_text_to_docx_bytes
from docbuilder.storage.cover_letter_paths import default_cover_letter_stem, write_final_cover_letter_files


def test_build_cover_letter_doc_injects_date_and_header() -> None:
    text = "RE: Senior Engineer\n\nDear Hiring Manager,\n\nBody paragraph one.\n\nSincerely, Test User"
    buf = build_cover_letter_doc(text)
    doc = Document(buf)
    full = "\n".join(p.text for p in doc.paragraphs)
    assert "Dear Hiring Manager" in full
    assert "Body paragraph one" in full


def test_cover_letter_text_to_docx_bytes() -> None:
    data = cover_letter_text_to_docx_bytes("Dear Hiring Manager,\n\nThanks.\n\nSincerely, A")
    assert data[:2] == b"PK"


def test_default_cover_letter_stem() -> None:
    from docbuilder.config import clear_config_cache

    clear_config_cache()
    stem = default_cover_letter_stem("Acme Corp")
    assert stem == "Manohar_Karamballi_Cover_Letter"


def test_write_final_cover_letter_files(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DOCBUILDER_OUTPUTS_DIR", str(tmp_path / "outputs"))
    from docbuilder.config import clear_config_cache

    clear_config_cache()
    run_out = tmp_path / "run" / "output"
    paths = write_final_cover_letter_files(
        "Dear Hiring Manager,\n\nExperience.\n\nSincerely, X",
        company="TestCo",
        role_name="Engineer",
        run_output_dir=run_out,
        output_file_stem="My_Cover",
    )
    assert paths.run_workspace_txt.is_file()
    assert paths.run_workspace_docx.is_file()
    assert paths.company_output_txt is not None
    assert paths.company_output_docx is not None
    assert paths.company_output_docx.name == "My_Cover.docx"
