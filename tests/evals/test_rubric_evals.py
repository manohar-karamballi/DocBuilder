"""Evals: deterministic 95% rubric and iteration cap (TDD / contract for orchestration)."""

import pytest

from docbuilder.evaluation import (
    Finding,
    Severity,
    lane_passes_95,
    max_review_iterations,
    review_iteration_should_stop,
    score_from_findings,
)

pytestmark = pytest.mark.eval


def test_lane_passes_95_with_no_findings() -> None:
    assert lane_passes_95([]) is True
    assert score_from_findings([]) == 1.0


def test_lane_passes_95_allows_at_most_one_p1() -> None:
    p1a = Finding(severity=Severity.P1, code="SKIM_DENSE", message="Slightly dense layout")
    assert lane_passes_95([p1a]) is True
    p1b = Finding(severity=Severity.P1, code="WEAK_VERB", message="Task-style bullets")
    assert lane_passes_95([p1a, p1b]) is False


def test_lane_passes_95_fails_on_any_p0() -> None:
    f0 = Finding(severity=Severity.P0, code="ATS_KEYWORD", message="Missing must-have: Kubernetes")
    f1 = Finding(severity=Severity.P1, code="X", message="Minor")
    assert lane_passes_95([f0]) is False
    assert lane_passes_95([f1]) is True
    assert lane_passes_95([f0, f1]) is False


def test_p2_only_does_not_block_pass() -> None:
    polish = Finding(severity=Severity.P2, code="WORD_SMITH", message="Tighter headline wording")
    assert lane_passes_95([polish]) is True


def test_score_from_findings_penalizes_severity_order() -> None:
    assert score_from_findings([Finding(severity=Severity.P2, code="A", message="x")]) == pytest.approx(0.98)
    assert score_from_findings([Finding(severity=Severity.P1, code="A", message="x")]) == pytest.approx(0.92)
    assert score_from_findings([Finding(severity=Severity.P0, code="A", message="x")]) == pytest.approx(0.75)


def test_iteration_stops_early_when_lane_passes() -> None:
    assert (
        review_iteration_should_stop(lane_passed=True, completed_review_attempts=1) is True
    )


@pytest.mark.parametrize(
    ("completed", "should_stop"),
    [
        (1, False),
        (2, False),
        (max_review_iterations - 1, False),
        (max_review_iterations, True),
    ],
)
def test_iteration_stops_after_max_attempts_without_pass(
    completed: int,
    should_stop: bool,
) -> None:
    assert (
        review_iteration_should_stop(
            lane_passed=False,
            completed_review_attempts=completed,
        )
        == should_stop
    )


def test_max_review_iterations_env_default() -> None:
    assert max_review_iterations >= 1
    assert max_review_iterations == 3
