"""Persist partial pipeline outputs and resume DocBeautifier after gauntlet succeeds."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from docbuilder.evaluation.schemas import JDSchema, ResumeContent
from docbuilder.llm.gemini import GeminiAdapter
from docbuilder.pipeline.doc_beautifier import (
    DocBeautifierPhaseResult,
    run_doc_beautifier_phase,
    run_doc_beautifier_phase_template,
)
from docbuilder.pipeline.orchestrator import AuditEntry, GauntletOutcome
from docbuilder.template.docx_regions import DocxTemplateRegion, apply_region_text_to_docx

GENERATION_RESUME_FILENAME = "generation_resume.json"
GENERATION_FAILURE_NOTE = "generation_failure.txt"


def _audit_trail_to_json(audit_trail: List[AuditEntry]) -> List[dict]:
    return [
        {
            "lane": e.lane,
            "attempt_number": e.attempt_number,
            "lane_passed_rubric": e.lane_passed_rubric,
            "review": e.review.model_dump(mode="json"),
        }
        for e in audit_trail
    ]


def docx_export_dict_for_template(
    resume: ResumeContent,
    regions: Dict[str, str],
    *,
    manifest: Optional[List[DocxTemplateRegion]],
    template_path: Optional[str],
) -> dict:
    d: Dict[str, Any] = {
        "mode": "docx_template",
        "resume_placeholder": resume.model_dump(mode="json"),
        "regions": regions,
        "template_source_path": template_path,
    }
    if manifest:
        d["manifest"] = [r.model_dump(mode="json") for r in manifest]
    return d


def persist_gauntlet_draft_and_audit(
    out_dir: Path,
    outcome: GauntletOutcome,
    *,
    docx_template_mode: bool,
    template_docx_path: Optional[Path],
) -> None:
    """Write post-gauntlet draft JSON (+ optional DOCX) and audit before DocBeautifier runs."""

    out_dir.mkdir(parents=True, exist_ok=True)
    if (
        docx_template_mode
        and outcome.template_region_texts is not None
        and outcome.template_manifest is not None
    ):
        payload = docx_export_dict_for_template(
            outcome.final_resume,
            outcome.template_region_texts,
            manifest=outcome.template_manifest,
            template_path=outcome.template_source_path,
        )
        (out_dir / "draft_resume.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
        if template_docx_path is not None and template_docx_path.is_file():
            apply_region_text_to_docx(
                template_docx_path,
                outcome.template_region_texts,
                out_dir / "draft_resume.docx",
            )
    else:
        (out_dir / "draft_resume.json").write_text(
            outcome.final_resume.model_dump_json(indent=2),
            encoding="utf-8",
        )
    (out_dir / "audit.json").write_text(
        json.dumps(_audit_trail_to_json(outcome.audit_trail), indent=2),
        encoding="utf-8",
    )
    if outcome.revision_log:
        (out_dir / "revision_log.json").write_text(
            json.dumps(outcome.revision_log, indent=2),
            encoding="utf-8",
        )


def write_pending_doc_beautifier_resume(
    out_dir: Path,
    *,
    jd: JDSchema,
    error_message: str,
    kb_context: str,
    seed_resume_json: str,
    fmt: str,
    post_gauntlet_resume: Optional[ResumeContent] = None,
    region_texts: Optional[Dict[str, str]] = None,
    manifest: Optional[List[DocxTemplateRegion]] = None,
    template_source_path: Optional[str] = None,
    extra_context: Optional[str] = None,
) -> None:
    """Record that gauntlet finished but DocBeautifier failed; store inputs to retry beautifier only."""

    out_dir.mkdir(parents=True, exist_ok=True)
    snap: Dict[str, Any] = {
        "version": 1,
        "pending_step": "doc_beautifier",
        "failed_at": datetime.now(timezone.utc).isoformat(),
        "error_message": error_message,
        "format": fmt,
        "jd": jd.model_dump(mode="json"),
        "kb_context": kb_context,
        "seed_resume_json": seed_resume_json,
    }
    if fmt == "classic":
        if post_gauntlet_resume is None:
            raise ValueError("post_gauntlet_resume required for classic format")
        snap["post_gauntlet_resume"] = post_gauntlet_resume.model_dump(mode="json")
    elif fmt == "docx_template":
        if region_texts is None or manifest is None or post_gauntlet_resume is None:
            raise ValueError("post_gauntlet_resume, region_texts and manifest required for docx_template format")
        snap["post_gauntlet_resume"] = post_gauntlet_resume.model_dump(mode="json")
        snap["region_texts"] = dict(region_texts)
        snap["manifest"] = [r.model_dump(mode="json") for r in manifest]
        snap["template_source_path"] = template_source_path
        snap["extra_context"] = extra_context or ""
    else:
        raise ValueError(f"Unknown format {fmt}")

    (out_dir / GENERATION_RESUME_FILENAME).write_text(json.dumps(snap, indent=2), encoding="utf-8")
    (out_dir / GENERATION_FAILURE_NOTE).write_text(
        f"Failed step: DocBeautifier (post-gauntlet)\n"
        f"Time (UTC): {snap['failed_at']}\n"
        f"Error:\n{error_message}\n\n"
        f"Partial draft after gauntlet is in draft_resume.json in this folder.\n"
        f"Use “Resume DocBeautifier only” in the UI or DELETE {GENERATION_RESUME_FILENAME} to run full generate.\n",
        encoding="utf-8",
    )


def clear_generation_resume_files(out_dir: Path) -> None:
    for name in (GENERATION_RESUME_FILENAME, GENERATION_FAILURE_NOTE):
        p = out_dir / name
        if p.is_file():
            p.unlink()


def load_pending_doc_beautifier_snapshot(out_dir: Path) -> Optional[dict]:
    p = out_dir / GENERATION_RESUME_FILENAME
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if data.get("pending_step") != "doc_beautifier":
        return None
    return data


def run_pending_doc_beautifier(
    adapter: GeminiAdapter,
    snapshot: dict,
    *,
    progress: Optional[Callable[[str], None]] = None,
) -> Tuple[Any, DocBeautifierPhaseResult]:
    """Run DocBeautifier only from a snapshot written by :func:`write_pending_doc_beautifier_resume`."""

    jd = JDSchema.model_validate(snapshot["jd"])
    kb = str(snapshot.get("kb_context") or "")
    seed = str(snapshot.get("seed_resume_json") or "")
    fmt = snapshot.get("format") or "classic"

    if fmt == "classic":
        resume = ResumeContent.model_validate(snapshot["post_gauntlet_resume"])
        return run_doc_beautifier_phase(
            adapter,
            jd,
            resume,
            kb_context=kb,
            seed_resume_json=seed,
            progress=progress,
        )

    if fmt == "docx_template":
        region_texts: Dict[str, str] = dict(snapshot["region_texts"])
        manifest = [DocxTemplateRegion.model_validate(x) for x in snapshot["manifest"]]
        extra = str(snapshot.get("extra_context") or "")
        merged, result = run_doc_beautifier_phase_template(
            adapter,
            jd,
            region_texts,
            manifest,
            kb_context=kb,
            seed_resume_json=seed,
            extra_context=extra,
            progress=progress,
        )
        return merged, result

    raise ValueError(f"Unknown snapshot format {fmt!r}")


def write_gauntlet_failure_note(out_dir: Path, *, error_message: str, step: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).isoformat()
    (out_dir / GENERATION_FAILURE_NOTE).write_text(
        f"Failed step: {step}\nTime (UTC): {ts}\n\nError:\n{error_message}\n",
        encoding="utf-8",
    )
