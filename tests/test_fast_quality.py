"""Fast-quality orchestration tests (no LLM/network)."""

from __future__ import annotations

from docbuilder.evaluation.schemas import Finding, JDSchema, LaneId, LaneReviewResult, ResumeContent, Severity
from docbuilder.pipeline.fast_quality import (
    CORE_INTERVIEW_LANES,
    FINAL_FAST_VERIFY_LANES,
    run_fast_quality_with_hooks,
    run_template_fast_quality_with_hooks,
)
from docbuilder.template.docx_regions import DocxTemplateRegion


def _jd() -> JDSchema:
    return JDSchema(must_have=["Python"])


def _resume() -> ResumeContent:
    return ResumeContent(summary="Engineer", skills=["Python"], experience=[])


def test_fast_quality_preserves_core_review_lanes_and_consolidates_revision() -> None:
    calls: list[tuple[str, tuple[LaneId, ...]]] = []
    builder_calls: list[list[LaneId]] = []

    def reviewer(lanes, resume, jd, phase):
        calls.append((phase, tuple(lanes)))
        if phase == "core_review":
            return [
                LaneReviewResult(lane="ats", findings=[]),
                LaneReviewResult(
                    lane="recruiter",
                    findings=[Finding(severity=Severity.P1, code="REC_TARGET", message="tighten target")],
                ),
                LaneReviewResult(lane="hiring_manager", findings=[]),
            ]
        return [LaneReviewResult(lane=lane, findings=[]) for lane in lanes]

    def builder(resume, jd, reviews, phase):
        builder_calls.append([r.lane for r in reviews])
        return resume

    out = run_fast_quality_with_hooks(_jd(), _resume(), reviewer, builder, log_progress=False)

    assert calls == [
        ("core_review", CORE_INTERVIEW_LANES),
        ("final_verification", FINAL_FAST_VERIFY_LANES),
    ]
    assert builder_calls == [["recruiter"]]
    assert [a.lane for a in out.audit_trail[:3]] == list(CORE_INTERVIEW_LANES)
    assert [a.lane for a in out.audit_trail[3:]] == list(FINAL_FAST_VERIFY_LANES)


def test_template_fast_quality_merges_region_updates_once_per_phase() -> None:
    manifest = [DocxTemplateRegion(id="p0", kind="paragraph", text="Summary")]
    initial = {"p0": "Old summary"}
    phases: list[str] = []

    def reviewer(lanes, region_texts, man, jd, phase):
        phases.append(phase)
        if phase == "core_review":
            return [
                LaneReviewResult(
                    lane="ats",
                    findings=[Finding(severity=Severity.P0, code="ATS_MISSING", message="add Python")],
                ),
                *[LaneReviewResult(lane=lane, findings=[]) for lane in lanes if lane != "ats"],
            ]
        return [LaneReviewResult(lane=lane, findings=[]) for lane in lanes]

    def builder(region_texts, man, jd, reviews, phase):
        return {"p0": "Python summary"}

    out = run_template_fast_quality_with_hooks(
        _jd(),
        initial,
        manifest,
        reviewer,
        builder,
        log_progress=False,
        template_source_path="/tmp/template.docx",
    )

    assert phases == ["core_review", "final_verification"]
    assert out.template_region_texts == {"p0": "Python summary"}
    assert out.template_source_path == "/tmp/template.docx"
