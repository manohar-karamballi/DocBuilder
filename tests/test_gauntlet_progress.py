"""Gauntlet progress formatting."""

from docbuilder.evaluation.schemas import Finding, Severity
from docbuilder.pipeline.gauntlet_progress import format_review_feedback_markdown


def test_format_review_feedback_markdown_lists_findings() -> None:
    md = format_review_feedback_markdown(
        "ATS",
        2,
        5,
        [
            Finding(severity=Severity.P1, code="GAP", message="Add keyword"),
            Finding(severity=Severity.P2, code="POL", message="Trim"),
        ],
        headline="Needs work",
    )
    assert "ATS" in md
    assert "attempt **2**" in md
    assert "P1" in md
    assert "GAP" in md
    assert "1." in md and "2." in md
