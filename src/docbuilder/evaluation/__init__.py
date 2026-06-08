"""Evaluation contracts: rubric, schemas, and fixture validation."""

from docbuilder.evaluation.lane_runner import (
    DEFAULT_REVIEW_LANE_ORDER,
    LaneLoopResult,
    resolve_lane_loop,
    run_gauntlet,
)
from docbuilder.evaluation.rubric import (
    lane_passes_95,
    max_formatter_review_iterations,
    max_review_iterations,
    review_iteration_should_stop,
    score_from_findings,
)
from docbuilder.evaluation.schemas import (
    Finding,
    JobRow,
    LaneId,
    LaneReviewResult,
    Severity,
)

__all__ = [
    "DEFAULT_REVIEW_LANE_ORDER",
    "Finding",
    "JobRow",
    "LaneId",
    "LaneLoopResult",
    "LaneReviewResult",
    "Severity",
    "lane_passes_95",
    "max_formatter_review_iterations",
    "max_review_iterations",
    "resolve_lane_loop",
    "review_iteration_should_stop",
    "run_gauntlet",
    "score_from_findings",
]
