"""Build a .docx from :class:`~docbuilder.evaluation.schemas.ResumeContent`."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from docbuilder.evaluation.schemas import ResumeContent
from docbuilder.export.docx_inline import set_paragraph_markdown_text


def _normalize_classic_resume_layout(doc) -> None:
    """Best-effort spacing and bullet alignment for DocBeautifier checklist (classic export only)."""

    from docx.shared import Pt

    # Drop wholly empty body paragraphs (no runs / empty text).
    for p in list(doc.paragraphs):
        if p.text.strip():
            continue
        if not p.runs:
            el = p._element
            parent = el.getparent()
            if parent is not None:
                parent.remove(el)

    bullet_indent = Pt(22)
    for p in doc.paragraphs:
        pf = p.paragraph_format
        name = (p.style.name if p.style is not None else "") or ""
        if name.startswith("Heading"):
            pf.space_before = Pt(6)
            pf.space_after = Pt(6)
        elif "List" in name:
            pf.space_before = Pt(0)
            pf.space_after = Pt(3)
            pf.left_indent = bullet_indent
        else:
            pf.space_before = Pt(0)
            pf.space_after = Pt(6)


def _build_document(resume: ResumeContent):
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    style = doc.styles["Normal"]
    style.font.size = Pt(11)

    doc.add_heading("Resume", 0)

    if resume.summary and resume.summary.strip():
        doc.add_heading("Summary", level=1)
        p = doc.add_paragraph()
        set_paragraph_markdown_text(p, resume.summary.strip())

    if resume.skills:
        doc.add_heading("Skills", level=1)
        p = doc.add_paragraph()
        set_paragraph_markdown_text(p, ", ".join(resume.skills))

    if resume.experience:
        doc.add_heading("Experience", level=1)
        for ex in resume.experience:
            doc.add_heading(f"{ex.title} — {ex.company}", level=2)
            for bullet in ex.bullets:
                p = doc.add_paragraph(style="List Bullet")
                set_paragraph_markdown_text(p, bullet.text)
                for m in bullet.metrics:
                    if m.strip():
                        p = doc.add_paragraph(style="List Bullet 2")
                        set_paragraph_markdown_text(p, m)

    _normalize_classic_resume_layout(doc)
    return doc


def resume_content_to_docx_bytes(resume: ResumeContent) -> bytes:
    """Serialize resume to a Word document in memory."""

    doc = _build_document(resume)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def write_resume_docx(path: Path, resume: ResumeContent) -> None:
    """Write ``resume`` to ``path`` as .docx."""

    path.parent.mkdir(parents=True, exist_ok=True)
    doc = _build_document(resume)
    doc.save(str(path))
