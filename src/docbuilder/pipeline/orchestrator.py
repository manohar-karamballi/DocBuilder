"""Multi-lane gauntlet: reviewer → (optional builder revise) until lane_passes_95 or max tries."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Literal, Optional, Protocol, Sequence

from docbuilder.evaluation.lane_runner import DEFAULT_REVIEW_LANE_ORDER
from docbuilder.evaluation.rubric import (
    lane_passes_95,
    max_formatter_review_iterations,
    max_review_iterations,
)
from docbuilder.evaluation.schemas import JDSchema, LaneId, LaneReviewResult, ResumeContent
from docbuilder.pipeline.gauntlet_progress import (
    LANE_DISPLAY,
    format_review_feedback_markdown,
    make_timed_emit,
    summarize_findings,
)
from docbuilder.template.docx_regions import DocxTemplateRegion, merge_region_patch

logger = logging.getLogger(__name__)


class ReviewerFn(Protocol):
    def __call__(
        self,
        lane: LaneId,
        resume: ResumeContent,
        jd: JDSchema,
        attempt_number: int,
    ) -> LaneReviewResult: ...


class BuilderFn(Protocol):
    def __call__(
        self,
        lane: LaneId,
        resume: ResumeContent,
        review: LaneReviewResult,
    ) -> ResumeContent: ...


class TemplateReviewerFn(Protocol):
    def __call__(
        self,
        lane: LaneId,
        region_texts: Dict[str, str],
        manifest: List[DocxTemplateRegion],
        jd: JDSchema,
        attempt_number: int,
    ) -> LaneReviewResult: ...


class TemplateBuilderFn(Protocol):
    def __call__(
        self,
        lane: LaneId,
        region_texts: Dict[str, str],
        manifest: List[DocxTemplateRegion],
        review: LaneReviewResult,
    ) -> Dict[str, str]: ...


PLACEHOLDER_TEMPLATE_RESUME = ResumeContent(
    summary="DOCX template mode: see exported final_resume.docx and regions in JSON.",
    skills=[],
    experience=[],
)


@dataclass
class AuditEntry:
    lane: LaneId
    attempt_number: int
    review: LaneReviewResult
    lane_passed_rubric: bool


@dataclass
class GauntletOutcome:
    final_resume: ResumeContent
    audit_trail: List[AuditEntry] = field(default_factory=list)
    template_region_texts: Optional[Dict[str, str]] = None
    template_manifest: Optional[List[DocxTemplateRegion]] = None
    template_source_path: Optional[str] = None
    revision_log: Optional[List[dict]] = None


GauntletPhase = Literal["review", "builder_after_fail", "builder_after_pass"]


@dataclass
class GauntletCheckpoint:
    lane_index: int
    attempt_number: int
    phase: GauntletPhase
    resume: ResumeContent
    audit_trail: List[AuditEntry] = field(default_factory=list)
    pending_review: Optional[LaneReviewResult] = None
    template_region_texts: Optional[Dict[str, str]] = None
    template_manifest: Optional[List[DocxTemplateRegion]] = None
    template_source_path: Optional[str] = None


class GauntletInterruptedError(RuntimeError):
    """Raised when gauntlet cannot continue and can be resumed from checkpoint."""

    def __init__(self, message: str, checkpoint: GauntletCheckpoint):
        super().__init__(message)
        self.checkpoint = checkpoint


def _max_attempts_for_lane(lane: LaneId, max_iters_per_lane: int) -> int:
    """Non-formatter lanes use ``max_iters_per_lane``; formatter uses a higher cap."""

    if lane == "formatter":
        return max_formatter_review_iterations
    return max_iters_per_lane


def run_gauntlet_with_hooks(
    jd: JDSchema,
    initial_resume: ResumeContent,
    reviewer: ReviewerFn,
    builder: BuilderFn,
    *,
    lane_order: Optional[Sequence[LaneId]] = None,
    max_iters_per_lane: int = max_review_iterations,
    progress: Optional[Callable[[str], None]] = None,
    log_progress: bool = True,
    resume_from: Optional[GauntletCheckpoint] = None,
) -> GauntletOutcome:
    """
    For each lane in order: run reviewer up to ``max_iters_per_lane`` times (``formatter`` uses
    :data:`~docbuilder.evaluation.rubric.max_formatter_review_iterations` instead; other lanes including
    ``level_calibrator`` use ``max_iters_per_lane``).
    After each failed attempt (per ``lane_passes_95``), call ``builder`` with the review
    and continue with the updated resume.

    When the rubric **passes** but the review still lists findings (e.g. one allowed P1,
    or polish P2s), a **final builder pass** runs so the draft still addresses that
    feedback before the next lane.

    Emits human-readable status lines to the ``docbuilder.pipeline`` logger (unless
    ``log_progress`` is false) and to ``progress`` when provided.
    Each line is prefixed with step and cumulative wall time; the final line includes total gauntlet time.
    """

    emit, gauntlet_t0 = make_timed_emit(
        log_progress=log_progress,
        module_logger=logger,
        progress=progress,
    )

    order = tuple(lane_order) if lane_order is not None else DEFAULT_REVIEW_LANE_ORDER
    if resume_from is not None:
        resume = resume_from.resume.model_copy(deep=True)
        audit = [a for a in resume_from.audit_trail]
        start_lane_index = max(0, min(resume_from.lane_index, len(order)))
        start_attempt = max(1, resume_from.attempt_number)
        start_phase = resume_from.phase
        start_pending_review = resume_from.pending_review
        emit("Resuming review pipeline from the last saved checkpoint.")
    else:
        resume = initial_resume.model_copy(deep=True)
        audit = []
        start_lane_index = 0
        start_attempt = 1
        start_phase = "review"
        start_pending_review = None

    emit(
        f"Starting review pipeline ({len(order)} stage(s), up to {max_iters_per_lane} attempt(s) per stage "
        f"(formatting: up to {max_formatter_review_iterations})."
    )

    for lane_index in range(start_lane_index, len(order)):
        lane = order[lane_index]
        label = LANE_DISPLAY.get(lane, lane)
        lane_max = _max_attempts_for_lane(lane, max_iters_per_lane)
        attempt = start_attempt if lane_index == start_lane_index else 1
        phase: GauntletPhase = start_phase if lane_index == start_lane_index else "review"
        pending_review = start_pending_review if lane_index == start_lane_index else None

        while attempt <= lane_max:
            if phase == "review":
                emit(f"{label} review in progress — attempt {attempt} of {lane_max}.")
                try:
                    review = reviewer(lane, resume, jd, attempt)
                except Exception as e:  # noqa: BLE001
                    raise GauntletInterruptedError(
                        f"{label} review stopped: {e}",
                        GauntletCheckpoint(
                            lane_index=lane_index,
                            attempt_number=attempt,
                            phase="review",
                            resume=resume,
                            audit_trail=[a for a in audit],
                            pending_review=None,
                        ),
                    ) from e
                if review.lane != lane:
                    review = review.model_copy(update={"lane": lane})
                passed = lane_passes_95(review.findings)
                audit.append(
                    AuditEntry(
                        lane=lane,
                        attempt_number=attempt,
                        review=review,
                        lane_passed_rubric=passed,
                    )
                )
                if passed:
                    emit(f"{label}: checkpoint passed (rubric clear for this stage).")
                    if review.findings:
                        emit(
                            format_review_feedback_markdown(
                                label,
                                attempt,
                                lane_max,
                                review.findings,
                                headline="Pass with residual feedback — will apply next",
                            )
                        )
                        emit(
                            f"{label}: resume builder applying {len(review.findings)} remaining "
                            "feedback item(s) (rubric allows the pass, but the draft should still reflect these notes)."
                        )
                        phase = "builder_after_pass"
                        pending_review = review
                    else:
                        break
                else:
                    detail = summarize_findings(review.findings)
                    emit(
                        f"{label}: feedback — {len(review.findings)} item(s). "
                        + (detail or "See structured audit for full list.")
                    )
                    emit(
                        format_review_feedback_markdown(
                            label,
                            attempt,
                            lane_max,
                            review.findings,
                            headline="Needs work",
                        )
                    )
                    if attempt == lane_max:
                        emit(
                            f"{label}: max attempts reached without a pass; continuing with the latest draft."
                        )
                        break
                    emit(f"{label}: **In progress** — revising the draft from the feedback above…")
                    phase = "builder_after_fail"
                    pending_review = review

            if phase in ("builder_after_fail", "builder_after_pass"):
                if pending_review is None:
                    raise RuntimeError("Missing pending review for builder phase")
                if pending_review.findings:
                    emit(
                        f"{label}: **In progress** — updating the draft "
                        f"({len(pending_review.findings)} feedback item(s))…"
                    )
                try:
                    resume = builder(lane, resume, pending_review)
                except Exception as e:  # noqa: BLE001
                    raise GauntletInterruptedError(
                        f"{label} revision stopped: {e}",
                        GauntletCheckpoint(
                            lane_index=lane_index,
                            attempt_number=attempt,
                            phase=phase,
                            resume=resume,
                            audit_trail=[a for a in audit],
                            pending_review=pending_review,
                        ),
                    ) from e

                if phase == "builder_after_pass":
                    emit(f"{label}: draft revised from residual reviewer feedback.")
                    break

                emit(f"Resume updated; re-checking {label} on the next attempt.")
                attempt += 1
                phase = "review"
                pending_review = None

        start_attempt = 1
        start_phase = "review"
        start_pending_review = None

    _tw = time.perf_counter() - gauntlet_t0
    emit(f"Review pipeline complete. **Gauntlet total wall time: {_tw:.1f}s**")
    return GauntletOutcome(final_resume=resume, audit_trail=audit)


def run_template_gauntlet_with_hooks(
    jd: JDSchema,
    initial_region_texts: Dict[str, str],
    manifest: List[DocxTemplateRegion],
    reviewer: TemplateReviewerFn,
    builder: TemplateBuilderFn,
    *,
    lane_order: Optional[Sequence[LaneId]] = None,
    max_iters_per_lane: int = max_review_iterations,
    progress: Optional[Callable[[str], None]] = None,
    log_progress: bool = True,
    resume_from: Optional[GauntletCheckpoint] = None,
    template_source_path: Optional[str] = None,
) -> GauntletOutcome:
    """
    Same lane loop as :func:`run_gauntlet_with_hooks`, but state is DOCX template regions.

    Returns :data:`PLACEHOLDER_TEMPLATE_RESUME` as ``final_resume``; real output is
    ``template_region_texts`` plus manifest/path on the outcome.
    """

    emit, gauntlet_t0 = make_timed_emit(
        log_progress=log_progress,
        module_logger=logger,
        progress=progress,
    )

    ids_expected = frozenset(r.id for r in manifest)
    if frozenset(initial_region_texts.keys()) != ids_expected:
        raise ValueError("initial_region_texts keys must exactly match manifest region ids")

    order = tuple(lane_order) if lane_order is not None else DEFAULT_REVIEW_LANE_ORDER

    if resume_from is not None:
        work_manifest = resume_from.template_manifest if resume_from.template_manifest is not None else manifest
        ids_w = frozenset(r.id for r in work_manifest)
        if resume_from.template_region_texts is not None:
            region_texts = dict(resume_from.template_region_texts)
        else:
            region_texts = dict(initial_region_texts)
        if frozenset(region_texts.keys()) != ids_w:
            raise ValueError("checkpoint region texts keys must match template manifest")
        audit = [a for a in resume_from.audit_trail]
        start_lane_index = max(0, min(resume_from.lane_index, len(order)))
        start_attempt = max(1, resume_from.attempt_number)
        start_phase = resume_from.phase
        start_pending_review = resume_from.pending_review
        resolved_path = template_source_path or resume_from.template_source_path
        emit("Resuming review pipeline from the last saved checkpoint.")
    else:
        work_manifest = manifest
        region_texts = dict(initial_region_texts)
        audit = []
        start_lane_index = 0
        start_attempt = 1
        start_phase = "review"
        start_pending_review = None
        resolved_path = template_source_path

    valid_ids = frozenset(region_texts.keys())

    emit(
        f"Starting DOCX template review pipeline ({len(order)} stage(s), "
        f"up to {max_iters_per_lane} attempt(s) per stage "
        f"(formatting: up to {max_formatter_review_iterations})."
    )

    def _checkpoint(
        lane_index: int,
        attempt: int,
        phase: GauntletPhase,
        pending: Optional[LaneReviewResult],
    ) -> GauntletCheckpoint:
        return GauntletCheckpoint(
            lane_index=lane_index,
            attempt_number=attempt,
            phase=phase,
            resume=PLACEHOLDER_TEMPLATE_RESUME,
            audit_trail=[a for a in audit],
            pending_review=pending,
            template_region_texts=dict(region_texts),
            template_manifest=list(work_manifest),
            template_source_path=resolved_path,
        )

    for lane_index in range(start_lane_index, len(order)):
        lane = order[lane_index]
        label = LANE_DISPLAY.get(lane, lane)
        lane_max = _max_attempts_for_lane(lane, max_iters_per_lane)
        attempt = start_attempt if lane_index == start_lane_index else 1
        phase: GauntletPhase = start_phase if lane_index == start_lane_index else "review"
        pending_review = start_pending_review if lane_index == start_lane_index else None

        while attempt <= lane_max:
            if phase == "review":
                emit(f"{label} review in progress — attempt {attempt} of {lane_max}.")
                try:
                    review = reviewer(lane, region_texts, work_manifest, jd, attempt)
                except Exception as e:  # noqa: BLE001
                    raise GauntletInterruptedError(
                        f"{label} review stopped: {e}",
                        _checkpoint(lane_index, attempt, "review", None),
                    ) from e
                if review.lane != lane:
                    review = review.model_copy(update={"lane": lane})
                passed = lane_passes_95(review.findings)
                audit.append(
                    AuditEntry(
                        lane=lane,
                        attempt_number=attempt,
                        review=review,
                        lane_passed_rubric=passed,
                    )
                )
                if passed:
                    emit(f"{label}: checkpoint passed (rubric clear for this stage).")
                    if review.findings:
                        emit(
                            format_review_feedback_markdown(
                                label,
                                attempt,
                                lane_max,
                                review.findings,
                                headline="Pass with residual feedback — will apply next",
                            )
                        )
                        emit(
                            f"{label}: template builder applying {len(review.findings)} remaining "
                            "feedback item(s) (rubric allows the pass, but the draft should still reflect these notes)."
                        )
                        phase = "builder_after_pass"
                        pending_review = review
                    else:
                        break
                else:
                    detail = summarize_findings(review.findings)
                    emit(
                        f"{label}: feedback — {len(review.findings)} item(s). "
                        + (detail or "See structured audit for full list.")
                    )
                    emit(
                        format_review_feedback_markdown(
                            label,
                            attempt,
                            lane_max,
                            review.findings,
                            headline="Needs work",
                        )
                    )
                    if attempt == lane_max:
                        emit(
                            f"{label}: max attempts reached without a pass; continuing with the latest draft."
                        )
                        break
                    emit(f"{label}: **In progress** — revising template regions from the feedback above…")
                    phase = "builder_after_fail"
                    pending_review = review

            if phase in ("builder_after_fail", "builder_after_pass"):
                if pending_review is None:
                    raise RuntimeError("Missing pending review for builder phase")
                if pending_review.findings:
                    emit(
                        f"{label}: **In progress** — updating regions "
                        f"({len(pending_review.findings)} feedback item(s))…"
                    )
                try:
                    updates = builder(lane, region_texts, work_manifest, pending_review)
                    region_texts = merge_region_patch(region_texts, updates, valid_ids)
                except Exception as e:  # noqa: BLE001
                    raise GauntletInterruptedError(
                        f"{label} revision stopped: {e}",
                        _checkpoint(lane_index, attempt, phase, pending_review),
                    ) from e

                if phase == "builder_after_pass":
                    emit(f"{label}: draft revised from residual reviewer feedback.")
                    break

                emit(f"Template updated; re-checking {label} on the next attempt.")
                attempt += 1
                phase = "review"
                pending_review = None

        start_attempt = 1
        start_phase = "review"
        start_pending_review = None

    _tw = time.perf_counter() - gauntlet_t0
    emit(f"Review pipeline complete. **Gauntlet total wall time: {_tw:.1f}s**")
    return GauntletOutcome(
        final_resume=PLACEHOLDER_TEMPLATE_RESUME,
        audit_trail=audit,
        template_region_texts=dict(region_texts),
        template_manifest=list(work_manifest),
        template_source_path=resolved_path,
    )
