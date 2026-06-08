"""Launch browser, detect portal, prefill application, leave open for user review."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Literal, Optional

from docbuilder.apply.documents import ApplyDocumentPaths, resolve_apply_document_paths
from docbuilder.apply.fill_report import FillReport
from docbuilder.apply.portals import PortalKind, detect_portal
from docbuilder.apply.profile import CandidateProfile, load_candidate_profile

ApplyStatus = Literal["ready_for_review", "failed"]


@dataclass
class ApplyResult:
    status: ApplyStatus
    portal: PortalKind
    job_url: str
    filled_fields: List[str] = field(default_factory=list)
    log_lines: List[str] = field(default_factory=list)
    fill_report: Optional[FillReport] = None
    unfilled_summary: List[str] = field(default_factory=list)
    message: str = ""
    error: Optional[str] = None


_active_browsers: dict[str, object] = {}


def _log_sink(lines: List[str]) -> Callable[[str], None]:
    def _emit(msg: str) -> None:
        lines.append(msg)

    return _emit


def run_job_application(
    *,
    job_url: str,
    resume_path: Path,
    cover_letter_path: Optional[Path] = None,
    cover_letter_text: Optional[str] = None,
    resume_upload_name: Optional[str] = None,
    cover_upload_name: Optional[str] = None,
    profile: Optional[CandidateProfile] = None,
    headless: bool = False,
    session_id: Optional[str] = None,
) -> ApplyResult:
    """
    Open a headed Chromium window, navigate the posting, fill fields, upload documents.

    Does **not** click Submit — shows an in-page alert asking the user to review first.
    """

    prof = profile or load_candidate_profile()
    portal = detect_portal(job_url)
    lines: List[str] = []
    log = _log_sink(lines)

    if not resume_path.is_file():
        return ApplyResult(
            status="failed",
            portal=portal,
            job_url=job_url,
            log_lines=lines,
            error=f"Resume file not found: {resume_path}",
            message="Confirm the resume and ensure the Word file exists.",
        )

    upload_resume_name = resume_upload_name or resume_path.name
    upload_cover_name = cover_upload_name or (cover_letter_path.name if cover_letter_path else None)

    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        return ApplyResult(
            status="failed",
            portal=portal,
            job_url=job_url,
            log_lines=lines,
            error=str(exc),
            message='Install apply extras: pip install -e ".[apply]" && playwright install chromium',
        )

    filled: List[str] = []
    report = FillReport()
    p = sync_playwright().start()
    browser = None
    try:
        browser = p.chromium.launch(headless=headless, slow_mo=80)
        context = browser.new_context()
        page = context.new_page()

        common = dict(
            page=page,
            job_url=job_url,
            profile=prof,
            resume_path=resume_path,
            cover_letter_path=cover_letter_path,
            cover_letter_text=cover_letter_text,
            resume_upload_name=upload_resume_name,
            cover_upload_name=upload_cover_name,
            log=log,
        )

        if portal == "greenhouse":
            from docbuilder.apply.greenhouse import fill_greenhouse_application

            filled, report = fill_greenhouse_application(**common)
        elif portal == "workday":
            from docbuilder.apply.workday import fill_workday_application

            filled, report = fill_workday_application(**common)
        elif portal == "vantana":
            from docbuilder.apply.vantana import fill_vantana_application

            filled, report = fill_vantana_application(**common)
        else:
            from docbuilder.apply.vantana import fill_vantana_application

            log(f"Unknown portal — using generic field heuristics for {job_url}")
            filled, report = fill_vantana_application(**common)

        if session_id:
            _active_browsers[session_id] = {"playwright": p, "browser": browser}

        unfilled = report.summary_lines()
        msg = (
            "Application prefilled in the browser. Review all pages and questions, "
            "then click Submit when ready. Close the browser window when done."
        )
        return ApplyResult(
            status="ready_for_review",
            portal=portal,
            job_url=job_url,
            filled_fields=filled,
            log_lines=lines,
            fill_report=report,
            unfilled_summary=unfilled,
            message=msg,
        )
    except Exception as exc:  # noqa: BLE001
        if browser is not None:
            try:
                browser.close()
            except Exception:  # noqa: BLE001
                pass
        p.stop()
        return ApplyResult(
            status="failed",
            portal=portal,
            job_url=job_url,
            filled_fields=filled,
            log_lines=lines,
            fill_report=report,
            unfilled_summary=report.summary_lines(),
            error=str(exc),
            message="Application auto-fill failed. See log_lines for details.",
        )


def close_apply_browser(session_id: str) -> bool:
    """Close a browser opened for ``session_id`` if still tracked."""

    entry = _active_browsers.pop(session_id, None)
    if not entry:
        return False
    try:
        entry["browser"].close()  # type: ignore[index]
    except Exception:  # noqa: BLE001
        pass
    try:
        entry["playwright"].stop()  # type: ignore[index]
    except Exception:  # noqa: BLE001
        pass
    return True


def resolve_apply_documents_for_run(
    run_output_dir: Path,
    *,
    resume_stem: Optional[str] = None,
    cover_stem: Optional[str] = None,
    company_resume_docx: Optional[Path] = None,
    company_cover_docx: Optional[Path] = None,
) -> ApplyDocumentPaths:
    return resolve_apply_document_paths(
        run_output_dir,
        resume_stem=resume_stem,
        cover_stem=cover_stem,
        company_resume_docx=company_resume_docx,
        company_cover_docx=company_cover_docx,
    )
