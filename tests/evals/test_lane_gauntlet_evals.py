"""Evals: multi-lane gauntlet orchestration (deterministic, no LLM)."""

import pytest

from docbuilder.evaluation import (
    DEFAULT_REVIEW_LANE_ORDER,
    Finding,
    Severity,
    lane_passes_95,
    max_review_iterations,
    resolve_lane_loop,
    run_gauntlet,
)

pytestmark = pytest.mark.eval


def _p1(code: str, msg: str = "x") -> Finding:
    return Finding(severity=Severity.P1, code=code, message=msg)


def _p0(code: str, msg: str = "x") -> Finding:
    return Finding(severity=Severity.P0, code=code, message=msg)


def test_resolve_lane_passes_first_attempt() -> None:
    r = resolve_lane_loop(
        "ats",
        [
            [],
        ],
    )
    assert r.passed is True
    assert r.attempts_used == 1
    assert lane_passes_95(r.final_findings)


def test_resolve_lane_passes_on_second_attempt() -> None:
    r = resolve_lane_loop(
        "recruiter",
        [
            [_p1("A"), _p1("B")],
            [_p1("A")],
        ],
    )
    assert r.passed is True
    assert r.attempts_used == 2


def test_resolve_lane_fails_after_max_iterations() -> None:
    bad = [_p0("BLOCK")]
    attempts = [bad] * max_review_iterations
    r = resolve_lane_loop("ats", attempts)
    assert r.passed is False
    assert r.attempts_used == max_review_iterations


def test_resolve_lane_truncates_extra_attempts_beyond_cap() -> None:
    """More than 5 attempt rows: only first max_review_iterations count."""

    fail_twice_p1 = [_p1("a"), _p1("b")]
    pass_one_p1 = [_p1("a")]
    attempts = [fail_twice_p1] * max_review_iterations + [pass_one_p1]
    r = resolve_lane_loop("recruiter", attempts)
    assert r.passed is False
    assert r.attempts_used == max_review_iterations
    assert len(r.final_findings) == 2


def test_resolve_lane_empty_sequence_no_pass() -> None:
    r = resolve_lane_loop("formatter", [])
    assert r.passed is False
    assert r.attempts_used == 0


def test_run_gauntlet_order_all_lanes() -> None:
    # One reviewer attempt per lane; empty findings ⇒ lane_passes_95 is True.
    ok = [[]]
    specs = [(lane, ok) for lane in DEFAULT_REVIEW_LANE_ORDER]
    results = run_gauntlet(specs)
    assert len(results) == len(DEFAULT_REVIEW_LANE_ORDER)
    assert all(r.passed for r in results)
    assert [r.lane for r in results] == list(DEFAULT_REVIEW_LANE_ORDER)


def test_gauntlet_later_lane_runs_even_if_prior_failed() -> None:
    """Lanes are independent in this helper; product may short-circuit later."""

    fail_ats = [[_p0("ATS")]] * max_review_iterations
    ok = [[]]
    results = run_gauntlet(
        [
            ("ats", fail_ats),
            ("recruiter", ok),
        ]
    )
    assert results[0].passed is False
    assert results[1].passed is True
