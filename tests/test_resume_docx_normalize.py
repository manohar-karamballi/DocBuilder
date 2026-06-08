"""Classic resume DOCX layout normalization."""

from __future__ import annotations

import zipfile
from io import BytesIO

from docx import Document

from docbuilder.evaluation.schemas import ExperienceEntry, ResumeBullet, ResumeContent
from docbuilder.export.resume_docx import resume_content_to_docx_bytes


def test_resume_docx_uses_heading2_for_roles() -> None:
    resume = ResumeContent(
        summary="Short.",
        skills=["Go"],
        experience=[
            ExperienceEntry(
                title="Engineer",
                company="Acme",
                bullets=[ResumeBullet(text="Shipped features.", metrics=[])],
            )
        ],
    )
    raw = resume_content_to_docx_bytes(resume)
    z = zipfile.ZipFile(BytesIO(raw))
    xml = z.read("word/document.xml").decode("utf-8")
    assert "Heading2" in xml or "heading 2" in xml.lower()


def test_resume_docx_converts_markdown_strong_to_bold_runs() -> None:
    resume = ResumeContent(
        summary="Built **AI platform** for operations.",
        skills=[],
        experience=[
            ExperienceEntry(
                title="Engineer",
                company="Acme",
                bullets=[ResumeBullet(text="Led **migration** across teams.", metrics=["Cut **cost** by 20%."])],
            )
        ],
    )
    raw = resume_content_to_docx_bytes(resume)
    doc = Document(BytesIO(raw))

    body_text = "\n".join(p.text for p in doc.paragraphs)
    assert "**" not in body_text
    assert "AI platform" in body_text
    assert "migration" in body_text

    bold_texts = [run.text for p in doc.paragraphs for run in p.runs if run.bold]
    assert "AI platform" in bold_texts
    assert "migration" in bold_texts
    assert "cost" in bold_texts
