"""Disk-backed run recovery for the Streamlit UI (no LLM calls)."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, List, Optional, Sequence

from docbuilder.config import resolve_runs_base
from docbuilder.evaluation.schemas import JobRow

RUN_META_FILENAME = "run_meta.json"
BATCH_MANIFEST_REL = Path("batch_jobs") / "manifest.json"


class ListingStatus(str, Enum):
    NOT_STARTED = "not_started"
    JD_FAILED = "jd_failed"
    GENERATION_PARTIAL = "generation_partial"
    DRAFT_READY = "draft_ready"
    FINALIZED = "finalized"


@dataclass(frozen=True)
class ListingStatusRow:
    index: int
    status: ListingStatus
    company_name: str
    role_name: str


@dataclass(frozen=True)
class RunStatusSummary:
    total: int
    not_started: int
    jd_failed: int
    generation_partial: int
    draft_ready: int
    finalized: int
    pending_finalize: int
    generation_in_progress: bool
    generation_paused_by_user: bool


def job_list_fingerprint(jobs: Sequence[JobRow]) -> List[str]:
    return [(j.job_url or "").strip() for j in jobs]


def run_meta_path(run_root: Path) -> Path:
    return run_root / RUN_META_FILENAME


def read_run_meta(run_root: Path) -> Optional[dict]:
    path = run_meta_path(run_root)
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    return raw if isinstance(raw, dict) else None


def write_run_meta(
    run_root: Path,
    *,
    jobs: Sequence[JobRow],
    spreadsheet_path: Optional[str] = None,
    workflow_mode: Optional[str] = None,
    generation_in_progress: Optional[bool] = None,
    generation_paused_by_user: Optional[bool] = None,
) -> None:
    run_root.mkdir(parents=True, exist_ok=True)
    existing = read_run_meta(run_root) or {}
    payload: dict[str, Any] = {
        "version": 1,
        "job_urls": job_list_fingerprint(jobs),
        "job_count": len(jobs),
        "last_updated_epoch": time.time(),
    }
    if spreadsheet_path is not None:
        payload["spreadsheet_path"] = spreadsheet_path
    elif existing.get("spreadsheet_path"):
        payload["spreadsheet_path"] = existing["spreadsheet_path"]

    wf = workflow_mode if workflow_mode is not None else existing.get("workflow_mode")
    if wf:
        payload["workflow_mode"] = wf

    if generation_in_progress is not None:
        payload["generation_in_progress"] = generation_in_progress
    elif "generation_in_progress" in existing:
        payload["generation_in_progress"] = existing["generation_in_progress"]

    if generation_paused_by_user is not None:
        payload["generation_paused_by_user"] = generation_paused_by_user
    elif "generation_paused_by_user" in existing:
        payload["generation_paused_by_user"] = existing["generation_paused_by_user"]

    run_meta_path(run_root).write_text(json.dumps(payload, indent=2), encoding="utf-8")


def spreadsheet_matches_run(
    run_root: Path,
    jobs: Sequence[JobRow],
    *,
    spreadsheet_path: Optional[str] = None,
) -> Optional[str]:
    """
    Return an error message when the run does not match the current spreadsheet, else None.
    """

    meta = read_run_meta(run_root)
    urls = job_list_fingerprint(jobs)
    if meta:
        stored_urls = meta.get("job_urls")
        if isinstance(stored_urls, list) and stored_urls != urls:
            return (
                "This run was created for a different job listing set. "
                "Start a new workspace from **Control pane** if the spreadsheet changed."
            )
        stored_count = meta.get("job_count")
        if stored_count is not None and int(stored_count) != len(jobs):
            return (
                f"This run expects {stored_count} listing(s) but the spreadsheet has {len(jobs)}. "
                "Start a new workspace from **Control pane**."
            )
        if spreadsheet_path and meta.get("spreadsheet_path"):
            if str(meta["spreadsheet_path"]) != str(spreadsheet_path):
                return (
                    "The configured jobs spreadsheet path changed since this run was saved. "
                    "Start a new workspace from **Control pane**."
                )
        return None

    manifest = _read_batch_manifest_dict(run_root)
    if manifest and manifest.get("total_jobs") is not None:
        if int(manifest["total_jobs"]) != len(jobs):
            return (
                f"Run folder `{run_root.name}` has batch data for "
                f"{manifest['total_jobs']} listing(s), not {len(jobs)}. "
                "Start a new workspace from **Control pane**."
            )
    return None


def _read_batch_manifest_dict(run_root: Path) -> Optional[dict]:
    path = run_root / BATCH_MANIFEST_REL
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    return raw if isinstance(raw, dict) else None


def batch_pending_indices_from_manifest(manifest: Optional[dict], total: int) -> List[int]:
    if not manifest or total <= 0:
        return []
    raw = manifest.get("pending_indices")
    if isinstance(raw, list) and raw:
        return [int(x) for x in raw]
    fa = manifest.get("failed_at")
    if fa is not None:
        return list(range(int(fa), total))
    ct = manifest.get("completed_through")
    if ct is not None and int(ct) + 1 < total:
        return list(range(int(ct) + 1, total))
    return []


def _listing_output_dir(run_root: Path, job_index: int, *, batch_mode: bool) -> Path:
    if batch_mode:
        return run_root / "batch_jobs" / str(job_index) / "output"
    return run_root / "output"


def _listing_base_dir(run_root: Path, job_index: int, *, batch_mode: bool) -> Path:
    if batch_mode:
        return run_root / "batch_jobs" / str(job_index)
    return run_root


def classify_listing_status(
    run_root: Path,
    job_index: int,
    *,
    batch_mode: bool,
) -> ListingStatus:
    base = _listing_base_dir(run_root, job_index, batch_mode=batch_mode)
    out = _listing_output_dir(run_root, job_index, batch_mode=batch_mode)

    if (out / "final_resume.json").is_file():
        return ListingStatus.FINALIZED
    if (out / "draft_resume.json").is_file():
        return ListingStatus.DRAFT_READY
    if (base / "jd_fetch_failure.json").is_file():
        return ListingStatus.JD_FAILED
    if (out / "gauntlet_checkpoint.json").is_file():
        return ListingStatus.GENERATION_PARTIAL
    if (out / "generation_failure.txt").is_file():
        return ListingStatus.GENERATION_PARTIAL
    if batch_mode and base.is_dir() and any(base.iterdir()):
        if (base / "jd.json").is_file():
            return ListingStatus.GENERATION_PARTIAL
    if not batch_mode and (run_root / "jd.json").is_file() and not (out / "draft_resume.json").is_file():
        return ListingStatus.GENERATION_PARTIAL
    return ListingStatus.NOT_STARTED


def summarize_run_status(
    run_root: Path,
    jobs: Sequence[JobRow],
    *,
    batch_mode: bool,
) -> RunStatusSummary:
    rows = [
        classify_listing_status(run_root, i, batch_mode=batch_mode)
        for i in range(len(jobs))
    ]
    meta = read_run_meta(run_root) or {}
    manifest = _read_batch_manifest_dict(run_root)
    pending = batch_pending_indices_from_manifest(manifest, len(jobs))
    gen_in_progress = bool(meta.get("generation_in_progress")) or bool(pending)
    gen_paused = bool(meta.get("generation_paused_by_user"))

    draft_ready = sum(1 for s in rows if s == ListingStatus.DRAFT_READY)
    finalized = sum(1 for s in rows if s == ListingStatus.FINALIZED)
    pending_finalize = draft_ready

    return RunStatusSummary(
        total=len(jobs),
        not_started=sum(1 for s in rows if s == ListingStatus.NOT_STARTED),
        jd_failed=sum(1 for s in rows if s == ListingStatus.JD_FAILED),
        generation_partial=sum(1 for s in rows if s == ListingStatus.GENERATION_PARTIAL),
        draft_ready=draft_ready,
        finalized=finalized,
        pending_finalize=pending_finalize,
        generation_in_progress=gen_in_progress and not gen_paused,
        generation_paused_by_user=gen_paused,
    )


def listing_status_rows(
    run_root: Path,
    jobs: Sequence[JobRow],
    *,
    batch_mode: bool,
) -> List[ListingStatusRow]:
    out: List[ListingStatusRow] = []
    for i, job in enumerate(jobs):
        out.append(
            ListingStatusRow(
                index=i,
                status=classify_listing_status(run_root, i, batch_mode=batch_mode),
                company_name=job.company_name,
                role_name=job.role_name,
            )
        )
    return out


def find_latest_matching_run(
    jobs: Sequence[JobRow],
    *,
    runs_base: Optional[Path] = None,
) -> Optional[Path]:
    """Return the newest run folder whose saved listings match ``jobs`` (by URL order)."""

    if not jobs:
        return None
    base = runs_base if runs_base is not None else resolve_runs_base()
    if not base.is_dir():
        return None

    urls = job_list_fingerprint(jobs)
    candidates: List[tuple[float, Path]] = []

    for child in base.iterdir():
        if not child.is_dir():
            continue
        meta = read_run_meta(child)
        if meta:
            stored = meta.get("job_urls")
            if not isinstance(stored, list) or stored != urls:
                continue
            if int(meta.get("job_count", len(stored))) != len(jobs):
                continue
            ts = float(meta.get("last_updated_epoch") or child.stat().st_mtime)
            candidates.append((ts, child))
            continue

        manifest = _read_batch_manifest_dict(child)
        if manifest and int(manifest.get("total_jobs", -1)) == len(jobs):
            if (child / "batch_jobs").is_dir() or (child / "output" / "draft_resume.json").is_file():
                candidates.append((child.stat().st_mtime, child))

    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]


def resume_is_finalized(run_root: Path, job_index: int, *, batch_mode: bool) -> bool:
    out = _listing_output_dir(run_root, job_index, batch_mode=batch_mode)
    return (out / "final_resume.json").is_file()


def cover_is_finalized(run_root: Path, job_index: int, *, batch_mode: bool) -> bool:
    out = _listing_output_dir(run_root, job_index, batch_mode=batch_mode)
    return (out / "final_cover_letter.txt").is_file() or (out / "final_cover_letter.docx").is_file()


def jd_path_for_job(run_root: Path, job_index: int, *, batch_mode: bool) -> Path:
    if batch_mode:
        return run_root / "batch_jobs" / str(job_index) / "jd.json"
    return run_root / "jd.json"


def persist_jd_json(run_root: Path, job_index: int, jd_payload: str, *, batch_mode: bool) -> Path:
    path = jd_path_for_job(run_root, job_index, batch_mode=batch_mode)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(jd_payload, encoding="utf-8")
    return path


def first_review_job_index(run_root: Path, jobs: Sequence[JobRow], *, batch_mode: bool) -> Optional[int]:
    """First listing with a draft that is not finalized."""

    for i in range(len(jobs)):
        status = classify_listing_status(run_root, i, batch_mode=batch_mode)
        if status == ListingStatus.DRAFT_READY:
            return i
    return None
