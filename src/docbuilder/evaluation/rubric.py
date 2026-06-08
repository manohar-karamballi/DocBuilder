"""Deterministic 95% lane rules (checklist-first)."""

from __future__ import annotations

import os
from typing import List

from docbuilder.evaluation.schemas import Finding, Severity


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(1, int(raw))
    except ValueError:
        return default


def score_from_findings(findings: List[Finding]) -> float:
    """Derive a 0..1 score from findings (penalize P0 heavily, P1 modestly, P2 lightly)."""

    if not findings:
        return 1.0
    penalty = 0.0
    for f in findings:
        if f.severity == Severity.P0:
            penalty += 0.25
        elif f.severity == Severity.P1:
            penalty += 0.08
        else:
            penalty += 0.02
    return max(0.0, 1.0 - penalty)


def lane_passes_95(findings: List[Finding]) -> bool:
    """
    Whether this reviewer *lane* is "good enough" to stop iterating **for that lane**.

    **Product meaning:** "95% fit" is defined as **clear-to-ship for this gate** (ATS,
    recruiter, hiring manager, level calibrator, or formatter): **no blocking (P0) issues**, and **at most one**
    serious-but-non-blocking (P1) issue. Polish-only (P2) items never block a pass.

    This is a **checklist rule**, not a statistical probability of getting an interview.
    The orchestrator should compute pass from structured ``Finding`` severities; optional
    model ``pass_score`` on ``LaneReviewResult`` is secondary.

    P2-only gaps do not block pass.
    """

    p0 = sum(1 for f in findings if f.severity == Severity.P0)
    p1 = sum(1 for f in findings if f.severity == Severity.P1)
    return p0 == 0 and p1 <= 1


# Per-lane review cap (ATS, recruiter, hiring manager, level calibrator).
# Default lowered from 5 → 3 to reduce token burn on free-tier APIs.
max_review_iterations = _env_int("DOCBUILDER_MAX_REVIEW_ITERATIONS", 3)

# Formatter lane only: extra review/builder rounds (format-heavy feedback).
# Default lowered from 10 → 3 to reduce token burn on Groq/Gemini free tiers.
max_formatter_review_iterations = _env_int("DOCBUILDER_MAX_FORMATTER_ITERATIONS", 3)


def review_iteration_should_stop(
    *,
    lane_passed: bool,
    completed_review_attempts: int,
    max_iterations: int = max_review_iterations,
) -> bool:
    """
    completed_review_attempts = number of reviewer runs finished in this lane (1..max).

    Stop when the lane passes, or when we've hit max reviewer rounds without pass.
    """

    if lane_passed:
        return True
    return completed_review_attempts >= max_iterations
