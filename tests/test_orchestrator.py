"""Unit tests for gauntlet orchestrator (no network)."""

from docbuilder.evaluation.schemas import (
    Finding,
    JDSchema,
    LaneReviewResult,
    ResumeContent,
    Severity,
)
from docbuilder.evaluation.rubric import max_formatter_review_iterations
from docbuilder.pipeline import GauntletInterruptedError, run_gauntlet_with_hooks


def _jd() -> JDSchema:
    return JDSchema(must_have=["Python"])


def _resume() -> ResumeContent:
    return ResumeContent(summary="Engineer", skills=["Python"], experience=[])


def test_single_attempt_pass_per_lane_no_builder_calls() -> None:
    def reviewer(lane, resume, jd, attempt_number):
        return LaneReviewResult(lane=lane, findings=[])

    def builder(lane, resume, review):
        raise AssertionError("builder should not run when lane passes with no findings")

    out = run_gauntlet_with_hooks(
        _jd(),
        _resume(),
        reviewer,
        builder,
        lane_order=("ats", "recruiter"),
    )
    assert len(out.audit_trail) == 2
    assert all(a.lane_passed_rubric for a in out.audit_trail)


def test_builder_runs_when_lane_passes_with_allowed_p1_residual() -> None:
    """Rubric can pass with ≤1 P1; builder must still run to apply that residual feedback."""

    p1 = Finding(severity=Severity.P1, code="ATS_GAP", message="mention Slack")

    def reviewer(lane, resume, jd, attempt_number):
        return LaneReviewResult(lane=lane, findings=[p1])

    builds = {"n": 0}

    def builder(lane, resume, review):
        builds["n"] += 1
        return resume

    out = run_gauntlet_with_hooks(_jd(), _resume(), reviewer, builder, lane_order=("ats",))
    assert builds["n"] == 1
    assert out.audit_trail[0].lane_passed_rubric is True


def test_builder_runs_when_first_review_fails_then_passes() -> None:
    p0 = Finding(severity=Severity.P0, code="MISSING", message="fix")
    attempts = {"n": 0}

    def reviewer(lane, resume, jd, attempt_number):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return LaneReviewResult(lane=lane, findings=[p0])
        return LaneReviewResult(lane=lane, findings=[])

    builds = {"n": 0}

    def builder(lane, resume, review):
        builds["n"] += 1
        return resume

    out = run_gauntlet_with_hooks(
        _jd(),
        _resume(),
        reviewer,
        builder,
        lane_order=("ats",),
    )
    assert attempts["n"] == 2
    assert builds["n"] == 1
    assert out.audit_trail[-1].lane_passed_rubric is True


def test_formatter_lane_uses_higher_iteration_cap() -> None:
    """Formatter ignores lowered ``max_iters_per_lane`` and uses ``max_formatter_review_iterations``."""

    bad = Finding(severity=Severity.P0, code="X", message="format")

    def reviewer(lane, resume, jd, attempt_number):
        return LaneReviewResult(lane=lane, findings=[bad])

    def builder(lane, resume, review):
        return resume

    out = run_gauntlet_with_hooks(
        _jd(),
        _resume(),
        reviewer,
        builder,
        lane_order=("formatter",),
        max_iters_per_lane=3,
    )
    assert len(out.audit_trail) == max_formatter_review_iterations


def test_exhausts_iterations_without_pass_no_extra_builder() -> None:
    bad = Finding(severity=Severity.P0, code="X", message="never")

    def reviewer(lane, resume, jd, attempt_number):
        return LaneReviewResult(lane=lane, findings=[bad])

    builds = []

    def builder(lane, resume, review):
        builds.append(True)
        return resume

    out = run_gauntlet_with_hooks(
        _jd(),
        _resume(),
        reviewer,
        builder,
        lane_order=("ats",),
        max_iters_per_lane=3,
    )
    assert len(out.audit_trail) == 3
    assert all(not a.lane_passed_rubric for a in out.audit_trail)
    assert len(builds) == 2


def test_progress_callback_records_messages() -> None:
    logged: list[str] = []

    def reviewer(lane, resume, jd, attempt_number):
        return LaneReviewResult(lane=lane, findings=[])

    def builder(lane, resume, review):
        return resume

    run_gauntlet_with_hooks(
        _jd(),
        _resume(),
        reviewer,
        builder,
        lane_order=("ats",),
        progress=logged.append,
        log_progress=False,
    )
    assert any("Starting review pipeline" in x for x in logged)
    assert any("ATS review in progress" in x for x in logged)
    assert any("Review pipeline complete" in x for x in logged)


def test_resume_from_checkpoint_after_interruption() -> None:
    calls = {"review": 0}

    def reviewer(lane, resume, jd, attempt_number):
        calls["review"] += 1
        if calls["review"] == 1:
            raise RuntimeError("model unavailable")
        return LaneReviewResult(lane=lane, findings=[])

    def builder(lane, resume, review):
        return resume

    try:
        run_gauntlet_with_hooks(_jd(), _resume(), reviewer, builder, lane_order=("ats",))
    except GauntletInterruptedError as e:
        cp = e.checkpoint
    else:
        raise AssertionError("Expected interruption")

    out = run_gauntlet_with_hooks(
        _jd(),
        _resume(),
        reviewer,
        builder,
        lane_order=("ats",),
        resume_from=cp,
    )
    assert len(out.audit_trail) == 1
    assert out.audit_trail[0].lane == "ats"
