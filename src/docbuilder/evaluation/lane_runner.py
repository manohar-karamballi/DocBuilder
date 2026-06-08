"""Sequential reviewer lanes: ATS → recruiter → hiring_manager → level_calibrator → formatter (then builder loops).

Uses ``lane_passes_95`` on each reviewer output to decide whether a lane is clear.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Sequence

from docbuilder.evaluation.rubric import lane_passes_95, max_review_iterations
from docbuilder.evaluation.schemas import Finding, LaneId


DEFAULT_REVIEW_LANE_ORDER: Sequence[LaneId] = (
    "ats",
    "recruiter",
    "hiring_manager",
    "level_calibrator",
    "formatter",
)


@dataclass(frozen=True)
class LaneLoopResult:
    """Outcome after running one lane (up to ``max_review_iterations`` reviewer rounds)."""

    lane: LaneId
    passed: bool
    attempts_used: int
    final_findings: List[Finding]


def resolve_lane_loop(
    lane: LaneId,
    findings_per_attempt: List[List[Finding]],
    *,
    max_iters: int = max_review_iterations,
) -> LaneLoopResult:
    """
    Simulate one lane: each inner list is the findings after review attempt 1, 2, ...

    Stops at the first attempt that satisfies ``lane_passes_95``, or after ``max_iters`` attempts.
    """

    if not findings_per_attempt:
        return LaneLoopResult(lane=lane, passed=False, attempts_used=0, final_findings=[])

    last_findings: List[Finding] = []
    for i in range(min(len(findings_per_attempt), max_iters)):
        last_findings = findings_per_attempt[i]
        if lane_passes_95(last_findings):
            return LaneLoopResult(
                lane=lane,
                passed=True,
                attempts_used=i + 1,
                final_findings=last_findings,
            )

    used = min(len(findings_per_attempt), max_iters)
    final = findings_per_attempt[used - 1] if used else []
    return LaneLoopResult(lane=lane, passed=False, attempts_used=used, final_findings=final)


def run_gauntlet(
    lane_specs: List[tuple[LaneId, List[List[Finding]]]],
) -> List[LaneLoopResult]:
    """
    Run lanes in order (caller supplies order, usually ``DEFAULT_REVIEW_LANE_ORDER``).

    Each entry is ``(lane_id, findings_per_attempt)`` for that lane only.
    """

    return [resolve_lane_loop(lane, attempts) for lane, attempts in lane_specs]
