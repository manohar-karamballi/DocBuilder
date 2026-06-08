"""Vantana / Ventana and similar embedded ATS auto-fill."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Callable, List, Tuple

if TYPE_CHECKING:
    from playwright.sync_api import Page

from docbuilder.apply.fill_report import FillReport
from docbuilder.apply.forms import (
    click_apply_entry,
    fill_cover_letter_textarea,
    remove_existing_file_uploads,
    show_review_prompt,
    upload_file_inputs,
)
from docbuilder.apply.mapping import fill_application_form
from docbuilder.apply.profile import CandidateProfile


def fill_vantana_application(
    page: "Page",
    job_url: str,
    profile: CandidateProfile,
    *,
    resume_path: Path,
    cover_letter_path: Path | None,
    cover_letter_text: str | None,
    resume_upload_name: str,
    cover_upload_name: str | None,
    log: Callable[[str], None],
) -> Tuple[List[str], FillReport]:
    """Generic multi-field fill when vendor-specific ids are unknown."""

    filled: List[str] = []
    report = FillReport()
    page.goto(job_url, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(1000)
    click_apply_entry(page, log=log)
    page.wait_for_timeout(800)

    fill_application_form(page, profile, filled=filled, report=report, log=log)

    remove_existing_file_uploads(page, log=log)
    n = upload_file_inputs(
        page,
        resume_path,
        keywords=["resume", "cv"],
        filled=filled,
        log=log,
        upload_as_name=resume_upload_name,
    )
    if n:
        report.add("resume_upload", "filled", f"Uploaded resume as {resume_upload_name}")
    else:
        report.add("resume_upload", "not_found", "No resume/CV file input matched on this page")

    if cover_letter_path and cover_letter_path.is_file():
        cn = upload_file_inputs(
            page,
            cover_letter_path,
            keywords=["cover", "letter"],
            filled=filled,
            log=log,
            upload_as_name=cover_upload_name,
        )
        if cn:
            report.add(
                "cover_letter_upload",
                "filled",
                f"Uploaded cover letter as {cover_upload_name or cover_letter_path.name}",
            )
        else:
            report.add("cover_letter_upload", "not_found", "No cover letter file input matched on this page")
    elif cover_letter_text:
        if fill_cover_letter_textarea(page, cover_letter_text, filled=filled):
            report.add("cover_letter_text", "filled", "Pasted cover letter into textarea")
        else:
            report.add("cover_letter_text", "not_found", "No cover letter textarea matched on this page")

    show_review_prompt(page, report_lines=report.summary_lines())
    log("Vantana form prefilled — review in browser before submitting")
    return filled, report
