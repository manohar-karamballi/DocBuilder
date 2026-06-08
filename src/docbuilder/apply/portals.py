"""Detect ATS portal from job URL."""

from __future__ import annotations

from typing import Literal

PortalKind = Literal[
    "greenhouse",
    "workday",
    "lever",
    "ashby",
    "smartrecruiters",
    "workable",
    "vantana",
    "generic",
]


def detect_portal(job_url: str) -> PortalKind:
    u = (job_url or "").lower()
    if "greenhouse.io" in u or "grnhse.com" in u or "boards.greenhouse" in u:
        return "greenhouse"
    if "jobs.lever.co" in u or "jobs.eu.lever.co" in u or "api.lever.co" in u or "api.eu.lever.co" in u:
        return "lever"
    if "ashbyhq.com" in u:
        return "ashby"
    if "smartrecruiters.com" in u:
        return "smartrecruiters"
    if "workable.com" in u or "apply.workable.com" in u:
        return "workable"
    if (
        "myworkdayjobs.com" in u
        or "workday.com" in u
        or "myworkday.com" in u
        or "wd1.myworkday" in u
        or "wd3.myworkday" in u
        or "wd5.myworkday" in u
    ):
        return "workday"
    if "vantana" in u or "ventana" in u:
        return "vantana"
    return "generic"
