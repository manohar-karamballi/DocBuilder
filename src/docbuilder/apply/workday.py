"""Workday job application auto-fill (multi-step wizard)."""

from __future__ import annotations

import re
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

_MAX_WORKDAY_STEPS = 8


def _click_workday_next(page: "Page", *, log: Callable[[str], None]) -> bool:
    for pat in (re.compile(r"^next$", re.I), re.compile(r"continue", re.I), re.compile(r"save and continue", re.I)):
        btn = page.get_by_role("button", name=pat)
        if btn.count():
            try:
                if btn.first.is_visible():
                    btn.first.click(timeout=5000)
                    page.wait_for_load_state("domcontentloaded", timeout=15000)
                    log("Workday: clicked Next / Continue")
                    return True
            except Exception:  # noqa: BLE001
                continue
    return False


def _fill_workday_step(
    page: "Page",
    profile: CandidateProfile,
    *,
    resume_path: Path,
    cover_letter_path: Path | None,
    cover_letter_text: str | None,
    resume_upload_name: str,
    cover_upload_name: str | None,
    filled: List[str],
    report: FillReport,
    log: Callable[[str], None],
) -> None:
    fill_application_form(page, profile, filled=filled, report=report, log=log)

    remove_existing_file_uploads(page, log=log)
    upload_file_inputs(
        page,
        resume_path,
        keywords=["resume", "cv", "document"],
        filled=filled,
        log=log,
        upload_as_name=resume_upload_name,
    )
    if cover_letter_path and cover_letter_path.is_file():
        upload_file_inputs(
            page,
            cover_letter_path,
            keywords=["cover", "letter"],
            filled=filled,
            log=log,
            upload_as_name=cover_upload_name,
        )
    elif cover_letter_text:
        fill_cover_letter_textarea(page, cover_letter_text, filled=filled)


def fill_workday_application(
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
    filled: List[str] = []
    report = FillReport()
    page.goto(job_url, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(1200)
    click_apply_entry(page, log=log)
    page.wait_for_timeout(1000)

    for step in range(_MAX_WORKDAY_STEPS):
        log(f"Workday step {step + 1}")
        _fill_workday_step(
            page,
            profile,
            resume_path=resume_path,
            cover_letter_path=cover_letter_path,
            cover_letter_text=cover_letter_text,
            resume_upload_name=resume_upload_name,
            cover_upload_name=cover_upload_name,
            filled=filled,
            report=report,
            log=log,
        )
        submit = page.get_by_role("button", name=re.compile(r"submit", re.I))
        review = page.get_by_role("heading", name=re.compile(r"review", re.I))
        if submit.count() or review.count():
            log("Workday: reached review/submit step")
            break
        if not _click_workday_next(page, log=log):
            break
        page.wait_for_timeout(800)

    show_review_prompt(page, report_lines=report.summary_lines())
    log("Workday wizard prefilled — review every step before submitting")
    return filled, report
