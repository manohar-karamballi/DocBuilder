"""Final resume path helpers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from docbuilder.config import CONFIG_FILENAME, clear_config_cache
from docx import Document as DocxWriter

from docbuilder.evaluation.schemas import ResumeContent
from docbuilder.storage.resume_paths import (
    sanitize_company_dir,
    sanitize_job_subdir,
    sanitize_output_stem,
    write_final_resume_files,
)
from docbuilder.template.docx_regions import DocxTemplateRegion


@pytest.fixture(autouse=True)
def _cache() -> None:
    clear_config_cache()
    yield
    clear_config_cache()


def test_sanitize_company_dir() -> None:
    assert sanitize_company_dir('Acme / "Co"') == "Acme Co"
    assert sanitize_company_dir("") == "unknown-company"


def test_sanitize_job_subdir_prefers_job_id() -> None:
    assert sanitize_job_subdir("Data Engineer", "REQ-42") == "REQ-42"
    assert sanitize_job_subdir("Data Engineer", None) == "Data Engineer"
    assert sanitize_job_subdir("", "") == "role"


def test_sanitize_output_stem() -> None:
    assert sanitize_output_stem("  Manohar_Karamballi_Engineering_Leader  ") == "Manohar_Karamballi_Engineering_Leader"
    assert sanitize_output_stem("My Name.docx") == "My_Name"
    assert sanitize_output_stem('bad<>name') == "badname"
    assert sanitize_output_stem("   ") is None


def test_write_final_resume_files_custom_output_stem(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / CONFIG_FILENAME).write_text(
        json.dumps({"runs_dir": "runs", "outputs_dir": "out-resumes"}),
        encoding="utf-8",
    )
    clear_config_cache()
    ws_out = tmp_path / "runs" / "s-stem" / "output"
    ws_out.mkdir(parents=True)

    r = ResumeContent(summary="Hi", skills=["x"], experience=[])
    paths = write_final_resume_files(
        r,
        company="Gamma Inc",
        role_name="Ignored When Stem Set",
        run_output_dir=ws_out,
        output_file_stem="Manohar_Karamballi_Engineering_Leader",
    )
    assert paths.company_output is not None
    assert paths.company_output_docx is not None
    assert paths.company_output.name == "Manohar_Karamballi_Engineering_Leader.json"
    assert paths.company_output.stem == paths.company_output_docx.stem
    assert paths.company_output.parent.name == "Ignored When Stem Set"


def test_write_final_resume_files_company_folder(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / CONFIG_FILENAME).write_text(
        json.dumps({"runs_dir": "runs", "outputs_dir": "out-resumes"}),
        encoding="utf-8",
    )
    clear_config_cache()
    ws_out = tmp_path / "runs" / "s1" / "output"
    ws_out.mkdir(parents=True)

    r = ResumeContent(summary="Hi", skills=["x"], experience=[])
    paths = write_final_resume_files(
        r,
        company="Beta LLC",
        role_name="Data Engineer",
        run_output_dir=ws_out,
    )
    assert paths.run_workspace_copy.is_file()
    assert paths.run_workspace_docx.is_file()
    assert paths.run_workspace_docx.suffix == ".docx"
    assert paths.run_workspace_docx.read_bytes()[:2] == b"PK"  # OOXML zip
    assert paths.company_output is not None
    assert paths.company_output_docx is not None
    assert paths.company_output_docx.parent == paths.company_output.parent
    assert paths.company_output.stem == paths.company_output_docx.stem
    assert paths.company_output.parent.parent.name == "Beta LLC"
    assert paths.company_output.parent.name == "Data Engineer"
    assert paths.company_output.name == "final_resume.json"
    assert paths.company_output_docx.name == "final_resume.docx"
    assert paths.company_output.read_text(encoding="utf-8") == r.model_dump_json(indent=2)
    assert paths.company_output_docx.read_bytes()[:2] == b"PK"


def test_write_final_resume_files_job_id_subfolder(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / CONFIG_FILENAME).write_text(
        json.dumps({"runs_dir": "runs", "outputs_dir": "out-resumes"}),
        encoding="utf-8",
    )
    clear_config_cache()
    ws_out = tmp_path / "runs" / "s-jobid" / "output"
    ws_out.mkdir(parents=True)

    r = ResumeContent(summary="Hi", skills=["x"], experience=[])
    paths = write_final_resume_files(
        r,
        company="Acme",
        role_name="Staff Engineer",
        job_id="JR-9001",
        run_output_dir=ws_out,
    )
    assert paths.company_output is not None
    assert paths.company_output.parent.name == "JR-9001"
    assert paths.company_output.parent.parent.name == "Acme"
    assert paths.company_output.name == "final_resume.json"


def test_write_final_resume_without_outputs_dir(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / CONFIG_FILENAME).write_text(json.dumps({"runs_dir": "runs"}), encoding="utf-8")
    clear_config_cache()
    ws_out = tmp_path / "w" / "out"
    ws_out.mkdir(parents=True)
    r = ResumeContent(summary="A", skills=[], experience=[])
    paths = write_final_resume_files(
        r,
        company="C",
        role_name="R",
        run_output_dir=ws_out,
    )
    assert paths.company_output is None
    assert paths.company_output_docx is None
    assert paths.run_workspace_copy.name == "final_resume.json"
    assert paths.run_workspace_docx.name == "final_resume.docx"


def test_write_final_resume_files_docx_template(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / CONFIG_FILENAME).write_text(json.dumps({"runs_dir": "runs"}), encoding="utf-8")
    clear_config_cache()
    ws_out = tmp_path / "runs" / "s2" / "output"
    ws_out.mkdir(parents=True)

    tpl = tmp_path / "tpl.docx"
    doc = DocxWriter()
    doc.add_paragraph("Line one")
    doc.save(str(tpl))

    r = ResumeContent(summary="placeholder", skills=[], experience=[])
    regions = {"p0": "Line one"}
    paths = write_final_resume_files(
        r,
        company="Co",
        role_name="Role",
        run_output_dir=ws_out,
        template_docx_source=tpl,
        template_region_texts=regions,
    )
    raw = json.loads(paths.run_workspace_copy.read_text(encoding="utf-8"))
    assert raw["mode"] == "docx_template"
    assert raw["regions"] == regions
    assert paths.run_workspace_docx.read_bytes()[:2] == b"PK"


def test_write_final_resume_files_docx_template_uses_manifest_bullet_regions(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / CONFIG_FILENAME).write_text(json.dumps({"runs_dir": "runs"}), encoding="utf-8")
    clear_config_cache()
    ws_out = tmp_path / "runs" / "s3" / "output"
    ws_out.mkdir(parents=True)

    tpl = tmp_path / "tpl.docx"
    doc = DocxWriter()
    doc.add_paragraph("<<BULLETS>>")
    doc.save(str(tpl))

    r = ResumeContent(summary="placeholder", skills=[], experience=[])
    regions = {"p0": "Owned roadmap\nReduced cost"}
    manifest = [
        DocxTemplateRegion(id="p0", kind="paragraph", text="<<BULLETS>>", bullet_region=True)
    ]
    paths = write_final_resume_files(
        r,
        company="Co",
        role_name="Role",
        run_output_dir=ws_out,
        template_docx_source=tpl,
        template_region_texts=regions,
        template_manifest=manifest,
    )

    raw = json.loads(paths.run_workspace_copy.read_text(encoding="utf-8"))
    assert raw["manifest"][0]["bullet_region"] is True
    result = DocxWriter(str(paths.run_workspace_docx))
    paras = [p for p in result.paragraphs if p.text.strip()]
    assert [p.text for p in paras] == ["Owned roadmap", "Reduced cost"]
    assert all("List Bullet" in p.style.name for p in paras)
