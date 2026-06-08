"""Build Word documents from generated cover letter text (Job Application Assistant format)."""

from __future__ import annotations

import re
from datetime import date
from io import BytesIO
from typing import List, Tuple

from docx import Document
from docx.shared import Inches, Pt

from docbuilder.candidate import candidate_name, default_email, default_phone

RESUME_BODY_FONT = "Calibri"
RESUME_BODY_SIZE = Pt(10)
COVER_LETTER_MARGINS = 1.0  # inches


def _parse_cover_letter(text: str) -> List[Tuple[str, bool]]:
    """Parse cover letter into (paragraph_text, should_bold) per Coinbase layout."""
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    name = candidate_name()
    result: List[Tuple[str, bool]] = []
    for para in paragraphs:
        is_bold = (
            para.upper().startswith("RE:")
            or "Sincerely" in para
            or "Best regards" in para
            or (name in para and len(para) < 80)
            or ("@" in para and len(para) < 120 and name not in para)
        )
        result.append((para, is_bold))
    return result


def build_cover_letter_doc(cover_letter_text: str) -> BytesIO:
    """
    Build a Word document from cover letter text.

    Margins 1\", header (name+contact) bold, RE line bold, body normal, sign-off bold.
    """
    doc = Document()

    for section in doc.sections:
        section.top_margin = Inches(COVER_LETTER_MARGINS)
        section.bottom_margin = Inches(COVER_LETTER_MARGINS)
        section.left_margin = Inches(COVER_LETTER_MARGINS)
        section.right_margin = Inches(COVER_LETTER_MARGINS)

    style = doc.styles["Normal"]
    style.font.name = RESUME_BODY_FONT
    style.font.size = RESUME_BODY_SIZE

    today_str = date.today().strftime("%B %d, %Y")
    text = cover_letter_text or ""
    for pat in (r"\[DATE\]", r"<DATE>", r"\bDATE_HERE\b", r"\bTODAY'S DATE\b"):
        text = re.sub(pat, today_str, text, flags=re.IGNORECASE)
    if today_str not in text:
        text = f"{today_str}\n\n{text.lstrip()}"

    parsed = _parse_cover_letter(text)
    name = candidate_name()
    has_header = any(
        "@" in t and ("425" in t or "588" in t or name.lower() in t.lower()) for t, _ in parsed
    )
    if not has_header and parsed:
        phone = default_phone().replace(" ", "-")
        header = f"{name}  {phone} | {default_email()}"
        parsed.insert(0, (header, True))

    for para_text, is_bold in parsed:
        p = doc.add_paragraph()
        run = p.add_run(para_text)
        run.bold = is_bold

    buf = BytesIO()
    doc.save(buf)
    buf.seek(0)
    return buf


def cover_letter_text_to_docx_bytes(cover_letter_text: str) -> bytes:
    return build_cover_letter_doc(cover_letter_text).getvalue()
