"""Paths for final cover letter files under configured ``outputs_dir``."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from docbuilder.candidate import candidate_name
from docbuilder.config import default_cover_letter_export_stem, resolve_outputs_base
from docbuilder.export.cover_letter_docx import cover_letter_text_to_docx_bytes
from docbuilder.storage.resume_paths import sanitize_company_dir, sanitize_job_subdir, sanitize_output_stem

_DEFAULT_FINAL_STEM = "final_cover_letter"


def default_cover_letter_stem(company: str = "") -> str:
    """
    Export stem: ``export_defaults.cover_letter_stem`` from docbuilder.json when set,
    else ``{Candidate} - Cover Letter - {Company}``.
    """

    configured = default_cover_letter_export_stem().strip()
    if configured:
        return sanitize_output_stem(configured) or _DEFAULT_FINAL_STEM
    co = sanitize_company_dir(company)
    name = sanitize_output_stem(candidate_name()) or "Candidate"
    raw = f"{name} - Cover Letter - {co}"
    return sanitize_output_stem(raw) or _DEFAULT_FINAL_STEM


def _final_cover_pair(
    outputs_base: Path,
    company: str,
    role_name: str,
    *,
    job_id: Optional[str] = None,
    output_file_stem: Optional[str] = None,
) -> tuple[Path, Path]:
    dest_dir = outputs_base / sanitize_company_dir(company) / sanitize_job_subdir(role_name, job_id)
    custom = sanitize_output_stem(output_file_stem) if output_file_stem else None
    stem = custom if custom else default_cover_letter_stem(company)
    return dest_dir / f"{stem}.txt", dest_dir / f"{stem}.docx"


@dataclass(frozen=True)
class FinalCoverLetterPaths:
    run_workspace_txt: Path
    run_workspace_docx: Path
    company_output_txt: Optional[Path]
    company_output_docx: Optional[Path]


def write_final_cover_letter_files(
    cover_letter_text: str,
    *,
    company: str,
    role_name: str,
    run_output_dir: Path,
    job_id: Optional[str] = None,
    output_file_stem: Optional[str] = None,
) -> FinalCoverLetterPaths:
    """
    Write ``final_cover_letter.txt`` and ``final_cover_letter.docx`` under the run workspace,
    and—if configured—matching files under ``outputs_dir/<company>/<job>/``.
    """

    run_output_dir.mkdir(parents=True, exist_ok=True)
    run_txt = run_output_dir / "final_cover_letter.txt"
    run_docx = run_output_dir / "final_cover_letter.docx"
    run_txt.write_text(cover_letter_text, encoding="utf-8")
    run_docx.write_bytes(cover_letter_text_to_docx_bytes(cover_letter_text))

    configured_txt: Optional[Path] = None
    configured_docx: Optional[Path] = None
    base = resolve_outputs_base()
    if base is not None:
        dest_txt, dest_docx = _final_cover_pair(
            base,
            company,
            role_name,
            job_id=job_id,
            output_file_stem=output_file_stem,
        )
        dest_txt.parent.mkdir(parents=True, exist_ok=True)
        dest_txt.write_text(cover_letter_text, encoding="utf-8")
        dest_docx.write_bytes(cover_letter_text_to_docx_bytes(cover_letter_text))
        configured_txt = dest_txt
        configured_docx = dest_docx

    return FinalCoverLetterPaths(
        run_workspace_txt=run_txt,
        run_workspace_docx=run_docx,
        company_output_txt=configured_txt,
        company_output_docx=configured_docx,
    )
