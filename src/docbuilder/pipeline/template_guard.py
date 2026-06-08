"""Strict guard to preserve resume template structure across revisions."""

from __future__ import annotations

from docbuilder.evaluation.schemas import ResumeContent


def _signature(resume: ResumeContent) -> dict[str, object]:
    """Return a compact, comparable template shape signature."""

    return {
        "has_summary": bool((resume.summary or "").strip()),
        "experience_count": len(resume.experience),
        "bullets_per_experience": [len(e.bullets) for e in resume.experience],
    }


def assert_same_resume_template(reference: ResumeContent, candidate: ResumeContent) -> None:
    """
    Raise ``ValueError`` when the candidate changes section layout.

    This intentionally blocks structural drift so revisions only update content.
    """

    ref = _signature(reference)
    got = _signature(candidate)
    if ref == got:
        return

    parts: list[str] = []
    for key in ("has_summary", "experience_count", "bullets_per_experience"):
        if ref[key] != got[key]:
            parts.append(f"{key}: expected {ref[key]!r}, got {got[key]!r}")
    detail = "; ".join(parts) if parts else "unknown structural mismatch"
    raise ValueError(
        "Resume template structure changed during revision. "
        "Keep the same sections/layout and update content only. "
        + detail
    )


__all__ = ["assert_same_resume_template"]
