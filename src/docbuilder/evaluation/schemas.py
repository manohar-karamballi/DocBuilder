"""Contract schemas for reviewer outputs and job ingestion (eval-driven)."""

from __future__ import annotations

from enum import Enum
from typing import List, Literal, Optional

from pydantic import BaseModel, Field


class Severity(str, Enum):
    """Issue tiers aligned with product rubric (P0 blocking, P1 serious, P2 polish)."""

    P0 = "P0"
    P1 = "P1"
    P2 = "P2"


LaneId = Literal["ats", "recruiter", "hiring_manager", "level_calibrator", "formatter"]


class Finding(BaseModel):
    """Single actionable finding from a reviewer."""

    severity: Severity
    code: str = Field(min_length=1, description="Stable machine-readable id, e.g. ATS_PARSE_TABLE.")
    message: str = Field(min_length=1)
    section: Optional[str] = None
    bullet_index: Optional[int] = None


class LaneReviewResult(BaseModel):
    """Structured output expected from each reviewer lane before orchestration wires builder."""

    lane: LaneId
    findings: List[Finding] = Field(default_factory=list)
    pass_score: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="Optional model self-score; orchestrator should prefer checklist-derived pass.",
    )


class MultiLaneReviewResult(BaseModel):
    """Combined output for fast-quality review while preserving per-lane findings."""

    reviews: List[LaneReviewResult] = Field(default_factory=list)


class JobRow(BaseModel):
    """One row from the user's job-list spreadsheet."""

    company_name: str = Field(min_length=1)
    role_name: str = Field(min_length=1)
    job_url: str = Field(min_length=1)
    job_id: Optional[str] = None


class JDRequirement(BaseModel):
    """Extracted JD constraint used by ATS / builder."""

    text: str = Field(min_length=1)
    kind: Literal["must_have", "nice_to_have"] = "must_have"


class JDSchema(BaseModel):
    """Normalized job description for templating and reviewer context."""

    title_guess: Optional[str] = None
    seniority_guess: Optional[Literal["IC", "manager", "director_plus"]] = None
    emphasis: Optional[Literal["tech", "leadership", "mixed"]] = None
    must_have: List[str] = Field(default_factory=list)
    nice_to_have: List[str] = Field(default_factory=list)


class ResumeBullet(BaseModel):
    text: str = Field(min_length=1)
    metrics: List[str] = Field(default_factory=list)


class ExperienceEntry(BaseModel):
    title: str = Field(min_length=1)
    company: str = Field(min_length=1)
    bullets: List[ResumeBullet] = Field(default_factory=list)


class ResumeContent(BaseModel):
    """Canonical resume payload merged into Word templates (future builder output)."""

    summary: Optional[str] = None
    skills: List[str] = Field(default_factory=list)
    experience: List[ExperienceEntry] = Field(default_factory=list)
