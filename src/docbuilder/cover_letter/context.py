"""Assemble JD and profile text for cover letter generation."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, Optional

from docbuilder.evaluation.schemas import JDSchema, ResumeContent
from docbuilder.ingest.kb_read import read_kb_plaintext_files


def jd_text_for_cover_letter(jd: JDSchema) -> str:
    parts = []
    if jd.title_guess:
        parts.append(f"Title: {jd.title_guess}")
    if jd.seniority_guess:
        parts.append(f"Seniority: {jd.seniority_guess}")
    if jd.emphasis:
        parts.append(f"Emphasis: {jd.emphasis}")
    if jd.must_have:
        parts.append("Must have:\n" + "\n".join(f"- {x}" for x in jd.must_have))
    if jd.nice_to_have:
        parts.append("Nice to have:\n" + "\n".join(f"- {x}" for x in jd.nice_to_have))
    return "\n\n".join(parts).strip()


def resume_content_to_profile_text(resume: ResumeContent) -> str:
    parts = []
    if resume.summary:
        parts.append(resume.summary)
    if resume.skills:
        parts.append("Skills: " + ", ".join(resume.skills))
    for ex in resume.experience:
        parts.append(f"{ex.title} at {ex.company}")
        for b in ex.bullets:
            parts.append(f"- {b.text}")
    return "\n\n".join(parts).strip()


def template_regions_to_profile_text(regions: Dict[str, str]) -> str:
    if not regions:
        return ""
    chunks = [t.strip() for t in regions.values() if t and t.strip()]
    return "\n\n".join(chunks)[:8000]


def gather_profile_text_for_cover_letter(
    *,
    kb_root: Optional[Path],
    resume: Optional[ResumeContent] = None,
    template_regions: Optional[Dict[str, str]] = None,
    kb_recursive: bool = True,
    max_kb_chars: int = 6000,
) -> str:
    """KB snippets first, then resume JSON, then template region text."""

    parts = []
    if kb_root is not None and kb_root.is_dir():
        kb_text = read_kb_plaintext_files(kb_root, max_chars=max_kb_chars, recursive=kb_recursive)
        if kb_text.strip():
            parts.append(kb_text.strip())
    if resume is not None:
        rtxt = resume_content_to_profile_text(resume)
        if rtxt:
            parts.append(rtxt)
    if template_regions:
        ttxt = template_regions_to_profile_text(template_regions)
        if ttxt:
            parts.append(ttxt)
    return "\n\n".join(parts).strip()[:8000]
