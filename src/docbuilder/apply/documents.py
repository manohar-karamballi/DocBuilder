"""Resolve confirmed resume/cover files for portal upload (prefer user-provided stems)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class ApplyDocumentPaths:
    resume_path: Path
    cover_letter_path: Optional[Path]
    resume_upload_name: str
    cover_upload_name: Optional[str]


def _pick_existing(*candidates: Optional[Path]) -> Optional[Path]:
    for p in candidates:
        if p is not None and p.is_file():
            return p
    return None


def resolve_apply_document_paths(
    run_output_dir: Path,
    *,
    resume_stem: Optional[str] = None,
    cover_stem: Optional[str] = None,
    company_resume_docx: Optional[Path] = None,
    company_cover_docx: Optional[Path] = None,
) -> ApplyDocumentPaths:
    """
    Prefer company-folder exports with the user's chosen file stem, then run workspace
    ``{stem}.docx``, then default ``final_*.docx`` / ``draft_*.docx`` names.
    """

    stem_r = (resume_stem or "").strip()
    stem_c = (cover_stem or "").strip()

    resume = _pick_existing(
        company_resume_docx,
        run_output_dir / f"{stem_r}.docx" if stem_r else None,
        run_output_dir / "final_resume.docx",
        run_output_dir / "draft_resume.docx",
    )
    if resume is None:
        resume = run_output_dir / "final_resume.docx"

    cover = _pick_existing(
        company_cover_docx,
        run_output_dir / f"{stem_c}.docx" if stem_c else None,
        run_output_dir / "final_cover_letter.docx",
        run_output_dir / "draft_cover_letter.docx",
    )

    resume_name = f"{stem_r}.docx" if stem_r else resume.name
    cover_name = f"{stem_c}.docx" if stem_c and cover else (cover.name if cover else None)

    return ApplyDocumentPaths(
        resume_path=resume,
        cover_letter_path=cover,
        resume_upload_name=resume_name,
        cover_upload_name=cover_name,
    )
