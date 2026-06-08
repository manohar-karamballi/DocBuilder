"""Post-gauntlet DocBeautifier phase (checklist-driven review + revision)."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from docbuilder.evaluation.doc_beautifier_schemas import BeautifierChange, DocBeautifierReviewOutput
from docbuilder.evaluation.schemas import Finding, JDSchema, LaneReviewResult, ResumeContent, Severity
from docbuilder.llm.gemini import GeminiAdapter
from docbuilder.pipeline.gauntlet_progress import format_review_feedback_markdown, make_timed_list_emit
from docbuilder.template.docx_regions import DocxTemplateRegion

CHECKLIST_FILENAME = "DocBeautifierSkills.md"
ENV_DOC_BEAUTIFIER = "DOCBUILDER_DOC_BEAUTIFIER"

_FALLBACK_CHECKLIST = """Goal - Ensure generated doc met these conditions in addition to reviewer feedback.
1) Has no more than 1 line space between different sections
2) All section headers, experience headers are of same size and font and in bold. Also they are aligned properly.
3) No substitution of any personal data if it is not present in the base document(s) provided. For e.g. details like email ID or linked in. If needed, leave a place holder.
4) Ensure numbers referred are consistent across sections. E.g. team size cannot be 100+ in one place 65+ in another place.
5) No Empty pages in between.
6) If final page has only 1-3 line, see whether we can squeeze the document content in one less page.
7) All bullets are same and aligned at the same position.
8) Ensure doc looks professional , neat without any cosmetic or awkward.
"""


@dataclass
class DocBeautifierPhaseResult:
    ran: bool = False
    skipped_reason: Optional[str] = None
    planned_changes: List[BeautifierChange] = field(default_factory=list)
    review: Optional[DocBeautifierReviewOutput] = None
    log_lines: List[str] = field(default_factory=list)

    def to_json_dict(self) -> dict:
        return {
            "ran": self.ran,
            "skipped_reason": self.skipped_reason,
            "planned_changes": [c.model_dump(mode="json") for c in self.planned_changes],
            "review": self.review.model_dump(mode="json") if self.review else None,
            "log_lines": list(self.log_lines),
        }


def doc_beautifier_enabled() -> bool:
    v = os.environ.get(ENV_DOC_BEAUTIFIER, "").strip().lower()
    if v in ("0", "false", "no", "off"):
        return False
    return True


def discover_doc_beautifier_checklist_path() -> Optional[Path]:
    """Resolve ``DocBeautifierSkills.md`` from cwd upward or next to the docbuilder package root."""

    here = Path.cwd().resolve()
    for directory in (here, *here.parents):
        candidate = directory / CHECKLIST_FILENAME
        if candidate.is_file():
            return candidate.resolve()
    try:
        import docbuilder as _pkg

        pkg_root = Path(_pkg.__file__).resolve().parent.parent.parent
        candidate = pkg_root / CHECKLIST_FILENAME
        if candidate.is_file():
            return candidate
    except Exception:  # noqa: BLE001
        pass
    return None


def load_doc_beautifier_checklist_text() -> str:
    path = discover_doc_beautifier_checklist_path()
    if path is None:
        return _FALLBACK_CHECKLIST
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return _FALLBACK_CHECKLIST


def _ensure_findings_from_planned(output: DocBeautifierReviewOutput) -> LaneReviewResult:
    """If the model returned planned_changes but empty findings, synthesize low-severity findings."""

    findings = list(output.findings)
    if not findings and output.planned_changes:
        for i, ch in enumerate(output.planned_changes):
            findings.append(
                Finding(
                    severity=Severity.P2,
                    code=f"BEAUTIFIER_CHECKLIST_{ch.checklist_item}_{i}",
                    message=f"[Checklist {ch.checklist_item}] {ch.summary}",
                    section=None,
                )
            )
    return LaneReviewResult(lane="formatter", findings=findings)


def run_doc_beautifier_phase(
    adapter: GeminiAdapter,
    jd: JDSchema,
    resume: ResumeContent,
    *,
    kb_context: str,
    seed_resume_json: str,
    progress: Optional[Callable[[str], None]] = None,
) -> tuple[ResumeContent, DocBeautifierPhaseResult]:
    """Classic JSON resume path: review + optional revision after gauntlet."""

    log: List[str] = []
    emit, phase_t0 = make_timed_list_emit(log, progress)
    if not doc_beautifier_enabled():
        emit("DocBeautifier phase skipped (DOCBUILDER_DOC_BEAUTIFIER=0).")
        _tw = time.perf_counter() - phase_t0
        emit(f"DocBeautifier phase complete. **Total wall time: {_tw:.1f}s**")
        return resume, DocBeautifierPhaseResult(skipped_reason="disabled_via_env", log_lines=log)

    checklist = load_doc_beautifier_checklist_text()
    emit("DocBeautifier (post-review): analyzing draft against checklist…")

    review_out = adapter.review_doc_beautifier_classic(
        resume=resume,
        jd=jd,
        kb_context=kb_context,
        seed_resume_json=seed_resume_json,
        checklist_text=checklist,
    )

    if not review_out.findings and not review_out.planned_changes:
        emit("DocBeautifier: no checklist issues reported; draft unchanged.")
        _tw = time.perf_counter() - phase_t0
        emit(f"DocBeautifier phase complete. **Total wall time: {_tw:.1f}s**")
        return resume, DocBeautifierPhaseResult(
            ran=True,
            planned_changes=[],
            review=review_out,
            log_lines=log,
        )

    lr = _ensure_findings_from_planned(review_out)

    if review_out.findings:
        emit(
            format_review_feedback_markdown(
                "DocBeautifier",
                1,
                1,
                review_out.findings,
                headline="Checklist review (DocBeautifierSkills)",
            ),
        )
    elif review_out.planned_changes:
        pc_lines = ["**DocBeautifier** · planned checklist updates", ""]
        for i, ch in enumerate(review_out.planned_changes, 1):
            pc_lines.append(f"{i}. Item **{ch.checklist_item}** — {ch.summary}")
        emit("\n".join(pc_lines))

    emit(
        f"DocBeautifier: **In progress** — applying revision ({len(lr.findings)} finding(s), "
        f"{len(review_out.planned_changes)} planned change note(s))…",
    )
    updated = adapter.revise_resume_for_doc_beautifier(
        resume=resume,
        review=lr,
        kb_context=kb_context,
        checklist_text=checklist,
    )
    emit("DocBeautifier: revision complete.")
    _tw = time.perf_counter() - phase_t0
    emit(f"DocBeautifier phase complete. **Total wall time: {_tw:.1f}s**")
    return updated, DocBeautifierPhaseResult(
        ran=True,
        planned_changes=list(review_out.planned_changes),
        review=review_out,
        log_lines=log,
    )


def run_doc_beautifier_phase_template(
    adapter: GeminiAdapter,
    jd: JDSchema,
    region_texts: Dict[str, str],
    manifest: List[DocxTemplateRegion],
    *,
    kb_context: str,
    seed_resume_json: str,
    extra_context: str,
    progress: Optional[Callable[[str], None]] = None,
) -> tuple[Dict[str, str], DocBeautifierPhaseResult]:
    """DOCX template path: review regions + merge patch updates."""

    log: List[str] = []
    emit, phase_t0 = make_timed_list_emit(log, progress)
    if not doc_beautifier_enabled():
        emit("DocBeautifier phase skipped (DOCBUILDER_DOC_BEAUTIFIER=0).")
        _tw = time.perf_counter() - phase_t0
        emit(f"DocBeautifier phase complete. **Total wall time: {_tw:.1f}s**")
        return dict(region_texts), DocBeautifierPhaseResult(skipped_reason="disabled_via_env", log_lines=log)

    checklist = load_doc_beautifier_checklist_text()
    emit("DocBeautifier (post-review): analyzing template regions against checklist…")

    review_out = adapter.review_doc_beautifier_template(
        region_texts=region_texts,
        manifest=manifest,
        jd=jd,
        kb_context=kb_context,
        seed_resume_json=seed_resume_json,
        extra_context=extra_context,
        checklist_text=checklist,
    )

    if not review_out.findings and not review_out.planned_changes:
        emit("DocBeautifier: no checklist issues reported; regions unchanged.")
        _tw = time.perf_counter() - phase_t0
        emit(f"DocBeautifier phase complete. **Total wall time: {_tw:.1f}s**")
        return dict(region_texts), DocBeautifierPhaseResult(
            ran=True,
            planned_changes=[],
            review=review_out,
            log_lines=log,
        )

    lr = _ensure_findings_from_planned(review_out)

    if review_out.findings:
        emit(
            format_review_feedback_markdown(
                "DocBeautifier",
                1,
                1,
                review_out.findings,
                headline="Checklist review (DocBeautifierSkills)",
            ),
        )
    elif review_out.planned_changes:
        pc_lines = ["**DocBeautifier** · planned checklist updates", ""]
        for i, ch in enumerate(review_out.planned_changes, 1):
            pc_lines.append(f"{i}. Item **{ch.checklist_item}** — {ch.summary}")
        emit("\n".join(pc_lines))

    emit(
        f"DocBeautifier: **In progress** — revising regions ({len(lr.findings)} finding(s))…",
    )
    patch_updates = adapter.revise_template_regions_for_doc_beautifier(
        region_texts=region_texts,
        manifest=manifest,
        review=lr,
        kb_context=kb_context,
        extra_context=extra_context,
        checklist_text=checklist,
    )
    merged = dict(region_texts)
    merged.update(patch_updates)
    emit("DocBeautifier: template regions updated.")
    _tw = time.perf_counter() - phase_t0
    emit(f"DocBeautifier phase complete. **Total wall time: {_tw:.1f}s**")
    return merged, DocBeautifierPhaseResult(
        ran=True,
        planned_changes=list(review_out.planned_changes),
        review=review_out,
        log_lines=log,
    )


def persist_doc_beautifier_result(path: Path, result: DocBeautifierPhaseResult) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result.to_json_dict(), indent=2), encoding="utf-8")
