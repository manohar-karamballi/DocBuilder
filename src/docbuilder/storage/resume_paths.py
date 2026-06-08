"""Paths for final resume files (company subfolders under configured ``outputs_dir``)."""

from __future__ import annotations

import re
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

from docbuilder.config import default_resume_export_stem, resolve_outputs_base
from docbuilder.evaluation.schemas import ResumeContent

_MAX_COMPANY_LEN = 80
_MAX_JOB_SUBDIR_LEN = 80
_MAX_ROLE_SLUG = 50
_MAX_OUTPUT_STEM_LEN = 120
_DEFAULT_FINAL_STEM = "final_resume"


def _sanitize_path_segment(name: str, *, default: str, max_len: int) -> str:
    s = re.sub(r'[<>:"/\\|?\x00-\x1f]', "", (name or "").strip())
    s = re.sub(r"\s+", " ", s).strip(" .")
    if not s:
        return default
    return s[:max_len]


def sanitize_company_dir(name: str) -> str:
    """Filesystem-safe single path segment for a company name."""

    return _sanitize_path_segment(name, default="unknown-company", max_len=_MAX_COMPANY_LEN)


def sanitize_job_subdir(role_name: str, job_id: Optional[str] = None) -> str:
    """Subfolder under the company dir: ``job_id`` when set, else sanitized job title."""

    if job_id is not None:
        jid = str(job_id).strip()
        if jid:
            seg = _sanitize_path_segment(jid, default="", max_len=_MAX_JOB_SUBDIR_LEN)
            if seg:
                return seg
    title = _sanitize_path_segment(role_name, default="", max_len=_MAX_JOB_SUBDIR_LEN)
    if title:
        return title
    return slug_role(role_name)


def slug_role(role_name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", (role_name or "").strip())
    s = s.strip("-").lower()
    return (s[:_MAX_ROLE_SLUG] if s else "role").rstrip("-")


def sanitize_output_stem(name: str) -> Optional[str]:
    """Filesystem-safe base name for final exports (no extension). Returns None if unusable."""

    s = (name or "").strip()
    low = s.lower()
    for ext in (".docx", ".json", ".md", ".txt"):
        if low.endswith(ext):
            s = s[: -len(ext)].strip()
            low = s.lower()
            break
    s = re.sub(r'[<>:"/\\|?\x00-\x1f]', "", s)
    s = re.sub(r"\s+", "_", s).strip(" ._")
    if not s:
        return None
    return s[:_MAX_OUTPUT_STEM_LEN]


def _final_resume_pair(
    outputs_base: Path,
    company: str,
    role_name: str,
    *,
    job_id: Optional[str] = None,
    output_file_stem: Optional[str] = None,
) -> tuple[Path, Path]:
    """``.json`` / ``.docx`` under ``outputs_base/<company>/<job>/`` (no timestamp suffix)."""

    dest_dir = outputs_base / sanitize_company_dir(company) / sanitize_job_subdir(role_name, job_id)
    custom = sanitize_output_stem(output_file_stem) if output_file_stem else None
    if custom:
        stem = custom
    else:
        configured = sanitize_output_stem(default_resume_export_stem())
        stem = configured if configured else _DEFAULT_FINAL_STEM
    return dest_dir / f"{stem}.json", dest_dir / f"{stem}.docx"


def build_final_resume_path(
    outputs_base: Path,
    company: str,
    role_name: str,
    *,
    job_id: Optional[str] = None,
    output_file_stem: Optional[str] = None,
) -> Path:
    """``outputs_base / <company> / <job> /`` final JSON (paired with same-stem ``.docx``)."""

    return _final_resume_pair(
        outputs_base, company, role_name, job_id=job_id, output_file_stem=output_file_stem
    )[0]


@dataclass(frozen=True)
class FinalResumePaths:
    """Where the confirmed resume was written."""

    run_workspace_copy: Path
    """JSON under the run workspace (e.g. ``.../runs/<id>/output/final_resume.json``)."""

    run_workspace_docx: Path
    """Word document under the run workspace (``.../output/final_resume.docx``)."""

    company_output: Optional[Path]
    """JSON under ``outputs_dir/<company>/<job>/`` when configured."""

    company_output_docx: Optional[Path]
    """``.docx`` next to ``company_output`` (same stem) when configured."""


def write_final_resume_files(
    resume: ResumeContent,
    *,
    company: str,
    role_name: str,
    run_output_dir: Path,
    job_id: Optional[str] = None,
    template_docx_source: Optional[Path] = None,
    template_region_texts: Optional[Dict[str, str]] = None,
    template_manifest: Optional[Sequence[Any]] = None,
    output_file_stem: Optional[str] = None,
) -> FinalResumePaths:
    """
    Write ``final_resume.json`` and ``final_resume.docx`` under the run workspace, and—if
    configured—matching ``.json`` / ``.docx`` under ``outputs_dir/<company>/<job>/``.

    The job subfolder uses ``job_id`` when provided, otherwise the sanitized job title.
    Filenames use ``output_file_stem`` when set, else ``final_resume`` (no date suffix).

    When ``template_docx_source`` and ``template_region_texts`` are set, the Word file is
    produced by applying region texts to the template (layout preserved); JSON contains a
    structured snapshot including ``mode: docx_template``.
    """

    from docbuilder.export.resume_docx import write_resume_docx
    from docbuilder.template.docx_regions import DocxTemplateRegion, apply_region_text_to_docx

    run_output_dir.mkdir(parents=True, exist_ok=True)
    run_copy = run_output_dir / "final_resume.json"
    run_docx = run_output_dir / "final_resume.docx"

    if template_docx_source is not None and template_region_texts is not None:
        manifest_models = [DocxTemplateRegion.model_validate(x) for x in (template_manifest or [])]
        bullet_region_ids = {r.id for r in manifest_models if r.bullet_region}
        payload = {
            "mode": "docx_template",
            "resume_placeholder": resume.model_dump(mode="json"),
            "regions": template_region_texts,
            "template_source_path": str(template_docx_source.resolve()),
        }
        if manifest_models:
            payload["manifest"] = [r.model_dump(mode="json") for r in manifest_models]
        text = json.dumps(payload, indent=2)
        run_copy.write_text(text, encoding="utf-8")
        apply_region_text_to_docx(
            template_docx_source,
            template_region_texts,
            run_docx,
            bullet_region_ids=bullet_region_ids,
        )
    else:
        text = resume.model_dump_json(indent=2)
        run_copy.write_text(text, encoding="utf-8")
        write_resume_docx(run_docx, resume)

    configured_json: Optional[Path] = None
    configured_docx: Optional[Path] = None
    base = resolve_outputs_base()
    if base is not None:
        dest_json, dest_docx = _final_resume_pair(
            base,
            company,
            role_name,
            job_id=job_id,
            output_file_stem=output_file_stem,
        )
        dest_json.parent.mkdir(parents=True, exist_ok=True)
        dest_json.write_text(run_copy.read_text(encoding="utf-8"), encoding="utf-8")
        if template_docx_source is not None and template_region_texts is not None:
            apply_region_text_to_docx(
                template_docx_source,
                template_region_texts,
                dest_docx,
                bullet_region_ids=bullet_region_ids,
            )
        else:
            write_resume_docx(dest_docx, resume)
        configured_json = dest_json
        configured_docx = dest_docx

    return FinalResumePaths(
        run_workspace_copy=run_copy,
        run_workspace_docx=run_docx,
        company_output=configured_json,
        company_output_docx=configured_docx,
    )
