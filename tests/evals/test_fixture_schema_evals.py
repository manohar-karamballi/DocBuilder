"""Evals: golden fixtures must validate against reviewer / resume / JD schemas."""

import json
from pathlib import Path

import pytest

from docbuilder.evaluation.schemas import (
    JDSchema,
    LaneReviewResult,
    ResumeContent,
)

pytestmark = pytest.mark.eval

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "evals"


def _load(name: str) -> dict:
    path = FIXTURES / name
    assert path.is_file(), f"missing fixture {path}"
    return json.loads(path.read_text(encoding="utf-8"))


def test_fixture_lane_review_ats_pass_parses() -> None:
    data = _load("lane_review_ats_pass.json")
    obj = LaneReviewResult.model_validate(data)
    assert obj.lane == "ats"
    assert obj.findings == []


def test_fixture_lane_review_recruiter_fail_parses() -> None:
    data = _load("lane_review_recruiter_two_p1.json")
    obj = LaneReviewResult.model_validate(data)
    assert obj.lane == "recruiter"
    assert len(obj.findings) == 2
    from docbuilder.evaluation import lane_passes_95

    assert lane_passes_95(obj.findings) is False


def test_fixture_jd_schema_sample_parses() -> None:
    data = _load("jd_schema_sample.json")
    jd = JDSchema.model_validate(data)
    assert "Python" in jd.must_have


def test_fixture_resume_content_sample_parses() -> None:
    data = _load("resume_content_sample.json")
    resume = ResumeContent.model_validate(data)
    assert resume.summary
    assert resume.experience
