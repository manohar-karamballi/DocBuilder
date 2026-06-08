"""Fast-quality orchestration: keep core reviewers, reduce serial loops."""

from __future__ import annotations

import logging
import time
from copy import deepcopy
from typing import Callable, Dict, List, Optional, Protocol, Sequence

from docbuilder.evaluation.rubric import lane_passes_95
from docbuilder.evaluation.schemas import JDSchema, LaneId, LaneReviewResult, ResumeContent
from docbuilder.pipeline.gauntlet_progress import LANE_DISPLAY, make_timed_emit, summarize_findings
from docbuilder.pipeline.orchestrator import AuditEntry, GauntletOutcome, PLACEHOLDER_TEMPLATE_RESUME
from docbuilder.pipeline.revision_log import (
    RevisionSection,
    diff_region_maps,
    revision_sections_to_json,
    section_for_diff,
    section_for_lane_review,
    section_for_resume_diff,
)
from docbuilder.template.docx_regions import DocxTemplateRegion, merge_region_patch

logger = logging.getLogger(__name__)

CORE_INTERVIEW_LANES: tuple[LaneId, ...] = ("ats", "recruiter", "hiring_manager")
FINAL_FAST_VERIFY_LANES: tuple[LaneId, ...] = (
    "ats",
    "recruiter",
    "hiring_manager",
    "level_calibrator",
    "formatter",
)


class FastReviewerFn(Protocol):
    def __call__(
        self,
        lanes: Sequence[LaneId],
        resume: ResumeContent,
        jd: JDSchema,
        phase: str,
    ) -> List[LaneReviewResult]: ...


class FastBuilderFn(Protocol):
    def __call__(
        self,
        resume: ResumeContent,
        jd: JDSchema,
        reviews: List[LaneReviewResult],
        phase: str,
    ) -> ResumeContent: ...


class FastTemplateReviewerFn(Protocol):
    def __call__(
        self,
        lanes: Sequence[LaneId],
        region_texts: Dict[str, str],
        manifest: List[DocxTemplateRegion],
        jd: JDSchema,
        phase: str,
    ) -> List[LaneReviewResult]: ...


class FastTemplateBuilderFn(Protocol):
    def __call__(
        self,
        region_texts: Dict[str, str],
        manifest: List[DocxTemplateRegion],
        jd: JDSchema,
        reviews: List[LaneReviewResult],
        phase: str,
    ) -> Dict[str, str]: ...


def _audit_from_reviews(reviews: Sequence[LaneReviewResult], *, attempt_number: int) -> List[AuditEntry]:
    return [
        AuditEntry(
            lane=r.lane,
            attempt_number=attempt_number,
            review=r,
            lane_passed_rubric=lane_passes_95(r.findings),
        )
        for r in reviews
    ]


def _reviews_with_findings(reviews: Sequence[LaneReviewResult]) -> List[LaneReviewResult]:
    return [r for r in reviews if r.findings]


def _ensure_requested_lanes(reviews: Sequence[LaneReviewResult], lanes: Sequence[LaneId]) -> List[LaneReviewResult]:
    by_lane = {r.lane: r for r in reviews}
    return [by_lane.get(lane) or LaneReviewResult(lane=lane, findings=[]) for lane in lanes]


def _summarize_phase(reviews: Sequence[LaneReviewResult]) -> str:
    parts = []
    for r in reviews:
        detail = summarize_findings(r.findings)
        label = LANE_DISPLAY.get(r.lane, r.lane)
        parts.append(f"{label}: {len(r.findings)} finding(s)" + (f" — {detail}" if detail else ""))
    return "; ".join(parts)


def _review_sections(
    reviews: Sequence[LaneReviewResult],
    *,
    attempt: int,
    phase_label: str,
) -> List[RevisionSection]:
    return [
        section_for_lane_review(r, attempt=attempt, phase_label=phase_label)
        for r in reviews
    ]


def run_fast_quality_with_hooks(
    jd: JDSchema,
    initial_resume: ResumeContent,
    reviewer: FastReviewerFn,
    builder: FastBuilderFn,
    *,
    progress: Optional[Callable[[str], None]] = None,
    log_progress: bool = True,
) -> GauntletOutcome:
    emit, t0 = make_timed_emit(log_progress=log_progress, module_logger=logger, progress=progress)
    resume = initial_resume.model_copy(deep=True)
    audit: List[AuditEntry] = []
    revision_sections: List[RevisionSection] = []

    emit("Starting fast-quality pipeline: ATS + recruiter + hiring manager review together.")
    core = _ensure_requested_lanes(reviewer(CORE_INTERVIEW_LANES, resume, jd, "core_review"), CORE_INTERVIEW_LANES)
    audit.extend(_audit_from_reviews(core, attempt_number=1))
    revision_sections.extend(_review_sections(core, attempt=1, phase_label="Core review"))
    emit("Core review complete — " + _summarize_phase(core))

    before_core_build = resume.model_copy(deep=True)
    if _reviews_with_findings(core):
        emit("Fast-quality builder: applying all core reviewer findings in one revision.")
        resume = builder(resume, jd, _reviews_with_findings(core), "core_revision")
        revision_sections.append(
            section_for_resume_diff(
                "core_revision",
                "Builder — core review (ATS + recruiter + hiring manager)",
                before_core_build,
                resume,
            )
        )

    emit("Fast-quality verification: rechecking core fit plus level/format.")
    before_verify = resume.model_copy(deep=True)
    verify = _ensure_requested_lanes(
        reviewer(FINAL_FAST_VERIFY_LANES, resume, jd, "final_verification"),
        FINAL_FAST_VERIFY_LANES,
    )
    audit.extend(_audit_from_reviews(verify, attempt_number=2))
    revision_sections.extend(_review_sections(verify, attempt=2, phase_label="Final verification"))
    emit("Final verification complete — " + _summarize_phase(verify))

    actionable = _reviews_with_findings(verify)
    if actionable:
        emit("Fast-quality final builder: applying remaining verification findings once.")
        resume = builder(resume, jd, actionable, "final_revision")
        revision_sections.append(
            section_for_resume_diff(
                "final_revision",
                "Builder — final verification (all lanes with findings)",
                before_verify,
                resume,
            )
        )

    emit(f"Fast-quality pipeline complete. **Total wall time: {time.perf_counter() - t0:.1f}s**")
    return GauntletOutcome(
        final_resume=resume,
        audit_trail=audit,
        revision_log=revision_sections_to_json(revision_sections),
    )


def run_template_fast_quality_with_hooks(
    jd: JDSchema,
    initial_region_texts: Dict[str, str],
    manifest: List[DocxTemplateRegion],
    reviewer: FastTemplateReviewerFn,
    builder: FastTemplateBuilderFn,
    *,
    progress: Optional[Callable[[str], None]] = None,
    log_progress: bool = True,
    template_source_path: Optional[str] = None,
    baseline_region_texts: Optional[Dict[str, str]] = None,
) -> GauntletOutcome:
    emit, t0 = make_timed_emit(log_progress=log_progress, module_logger=logger, progress=progress)
    ids_expected = frozenset(r.id for r in manifest)
    if frozenset(initial_region_texts.keys()) != ids_expected:
        raise ValueError("initial_region_texts keys must exactly match manifest region ids")
    region_texts = dict(initial_region_texts)
    valid_ids = frozenset(region_texts.keys())
    audit: List[AuditEntry] = []
    revision_sections: List[RevisionSection] = []

    if baseline_region_texts is not None:
        baseline = dict(baseline_region_texts)
        draft_changes = diff_region_maps(baseline, region_texts)
        if draft_changes:
            revision_sections.append(
                RevisionSection(
                    section_id="template_draft",
                    title="Initial template draft",
                    changes=draft_changes,
                    notes=["Compared template sample text to first tailored draft."],
                )
            )

    emit("Starting fast-quality DOCX template pipeline: ATS + recruiter + hiring manager review together.")
    before_core = deepcopy(region_texts)
    core = _ensure_requested_lanes(
        reviewer(CORE_INTERVIEW_LANES, region_texts, manifest, jd, "core_review"),
        CORE_INTERVIEW_LANES,
    )
    audit.extend(_audit_from_reviews(core, attempt_number=1))
    revision_sections.extend(_review_sections(core, attempt=1, phase_label="Core review"))
    emit("Core template review complete — " + _summarize_phase(core))

    if _reviews_with_findings(core):
        emit("Fast-quality template builder: applying all core reviewer findings in one region patch.")
        updates = builder(region_texts, manifest, jd, _reviews_with_findings(core), "core_revision")
        region_texts = merge_region_patch(region_texts, updates, valid_ids)
        revision_sections.append(
            section_for_diff(
                "core_revision",
                "Builder — core review (ATS + recruiter + hiring manager)",
                before_core,
                region_texts,
            )
        )

    emit("Fast-quality template verification: rechecking core fit plus level/format.")
    before_final = deepcopy(region_texts)
    verify = _ensure_requested_lanes(
        reviewer(FINAL_FAST_VERIFY_LANES, region_texts, manifest, jd, "final_verification"),
        FINAL_FAST_VERIFY_LANES,
    )
    audit.extend(_audit_from_reviews(verify, attempt_number=2))
    revision_sections.extend(_review_sections(verify, attempt=2, phase_label="Final verification"))
    emit("Final template verification complete — " + _summarize_phase(verify))

    actionable = _reviews_with_findings(verify)
    if actionable:
        emit("Fast-quality final template builder: applying remaining verification findings once.")
        updates = builder(region_texts, manifest, jd, actionable, "final_revision")
        region_texts = merge_region_patch(region_texts, updates, valid_ids)
        revision_sections.append(
            section_for_diff(
                "final_revision",
                "Builder — final verification (all lanes with findings)",
                before_final,
                region_texts,
            )
        )

    emit(f"Fast-quality template pipeline complete. **Total wall time: {time.perf_counter() - t0:.1f}s**")
    return GauntletOutcome(
        final_resume=PLACEHOLDER_TEMPLATE_RESUME,
        audit_trail=audit,
        template_region_texts=dict(region_texts),
        template_manifest=list(manifest),
        template_source_path=template_source_path,
        revision_log=revision_sections_to_json(revision_sections),
    )
