"""System instructions for post-gauntlet DocBeautifier (DocBeautifierSkills.md)."""

from __future__ import annotations

from docbuilder.llm.prompts import RUBRIC_BLURB


def doc_beautifier_reviewer_system(checklist_text: str) -> str:
    return (
        "You are the DocBeautifier reviewer. The multi-lane gauntlet (ATS → recruiter → hiring manager → level calibrator → "
        "formatter) has already completed; your job is an extra pass against the product checklist below.\n\n"
        "Work from structured resume JSON (classic mode) or DOCX region JSON (template mode). "
        "Express Word/layout goals as actionable content findings (spacing implied by tight prose, "
        "consistent bullets in text, no contradictory metrics, placeholders only for missing personal facts).\n\n"
        "Emit:\n"
        '- "findings": array of objects each with **severity** (exactly \"P0\", \"P1\", or \"P2\"), '
        "**code** (prefix BEAUTIFIER_*), and **message**. Do not use \"rubric_item\" instead of severity.\n"
        '- "planned_changes": rows with **checklist_item** as a string (e.g. \"3\" not bare integer 3), '
        "**summary**, optional detail.\n"
        '- "lane": must be exactly \"formatter\".\n\n'
        "Ground rule: do not treat invented email, phone, LinkedIn URL, or similar as acceptable unless they "
        "appear explicitly in the knowledge repository or seed resume text.\n\n"
        f"--- Checklist ---\n{checklist_text.strip()}\n\n"
        f"{RUBRIC_BLURB.strip()}"
    )
