"""Revision log helpers for fast-quality UI."""

from __future__ import annotations

from docbuilder.evaluation.schemas import Finding, LaneReviewResult, Severity
from docbuilder.pipeline.revision_log import (
    RevisionSection,
    diff_region_maps,
    revision_log_to_markdown,
    revision_sections_from_json,
    revision_sections_to_json,
    section_for_lane_review,
)


def test_diff_region_maps_detects_changes() -> None:
    before = {"p1": "Old summary", "p2": "Same"}
    after = {"p1": "New summary", "p2": "Same"}
    changes = diff_region_maps(before, after)
    assert len(changes) == 1
    assert changes[0].region_id == "p1"
    assert "Old" in changes[0].before
    assert "New" in changes[0].after


def test_section_for_lane_review_includes_findings() -> None:
    review = LaneReviewResult(
        lane="level_calibrator",
        findings=[
            Finding(severity=Severity.P1, code="LC_HEADCOUNT", message="Remove 110+ org size in p3."),
        ],
    )
    sec = section_for_lane_review(review, attempt=2, phase_label="Final verification")
    assert "level_calibrator" in sec.section_id
    assert len(sec.findings) == 1
    md = revision_log_to_markdown([sec])
    assert "LC_HEADCOUNT" in md
    assert "Final verification" in md


def test_revision_sections_roundtrip_json() -> None:
    original = [
        RevisionSection(
            section_id="core_revision",
            title="Builder — core review",
            changes=[],
            notes=["test"],
        )
    ]
    data = revision_sections_to_json(original)
    restored = revision_sections_from_json(data)
    assert restored[0].section_id == "core_revision"
    assert restored[0].notes == ["test"]
