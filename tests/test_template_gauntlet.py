"""Template gauntlet orchestration (no LLM)."""

from docbuilder.evaluation.schemas import Finding, JDSchema, LaneReviewResult, Severity
from docbuilder.pipeline.orchestrator import (
    PLACEHOLDER_TEMPLATE_RESUME,
    run_template_gauntlet_with_hooks,
)
from docbuilder.template.docx_regions import DocxTemplateRegion


def test_template_gauntlet_passes_without_builder_when_empty_findings() -> None:
    jd = JDSchema(must_have=["Python"])
    manifest = [
        DocxTemplateRegion(id="p0", kind="paragraph", text="Hello"),
    ]
    initial = {"p0": "Hello"}

    def reviewer(lane, region_texts, man, j, attempt_number):
        return LaneReviewResult(lane=lane, findings=[])

    def builder(lane, region_texts, man, review):
        raise AssertionError("builder should not run")

    out = run_template_gauntlet_with_hooks(
        jd,
        initial,
        manifest,
        reviewer,
        builder,
        lane_order=("ats",),
    )
    assert out.final_resume == PLACEHOLDER_TEMPLATE_RESUME
    assert out.template_region_texts == {"p0": "Hello"}
    assert len(out.audit_trail) == 1


def test_template_gauntlet_builder_applies_patch() -> None:
    jd = JDSchema(must_have=["Python"])
    manifest = [
        DocxTemplateRegion(id="p0", kind="paragraph", text="Hello"),
    ]
    initial = {"p0": "Hello"}

    def reviewer(lane, region_texts, man, j, attempt_number):
        if attempt_number == 1:
            return LaneReviewResult(
                lane=lane,
                findings=[
                    Finding(severity=Severity.P0, code="X", message="fix"),
                ],
            )
        return LaneReviewResult(lane=lane, findings=[])

    def builder(lane, region_texts, man, review):
        return {"p0": "Hello world"}

    out = run_template_gauntlet_with_hooks(
        jd,
        initial,
        manifest,
        reviewer,
        builder,
        lane_order=("ats",),
        max_iters_per_lane=3,
    )
    assert out.template_region_texts == {"p0": "Hello world"}
