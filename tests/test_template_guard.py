"""Tests for strict resume template-structure guard."""

from docbuilder.evaluation.schemas import ExperienceEntry, ResumeBullet, ResumeContent
from docbuilder.pipeline.template_guard import assert_same_resume_template


def _sample_resume() -> ResumeContent:
    return ResumeContent(
        summary="Platform engineering leader with 10+ years.",
        skills=["Python", "AWS", "Terraform"],
        experience=[
            ExperienceEntry(
                title="Staff Engineer",
                company="Acme",
                bullets=[
                    ResumeBullet(text="Reduced incident volume by 35%.", metrics=["35%"]),
                    ResumeBullet(text="Cut deploy time from 25m to 8m.", metrics=["68%"]),
                ],
            ),
            ExperienceEntry(
                title="Senior Engineer",
                company="Beta",
                bullets=[ResumeBullet(text="Built internal platform APIs.", metrics=[])],
            ),
        ],
    )


def test_template_guard_allows_content_only_changes() -> None:
    ref = _sample_resume()
    candidate = _sample_resume()
    candidate.summary = "Platform engineering leader focused on reliability."
    candidate.skills = ["Python", "AWS", "Kubernetes", "GCP"]
    candidate.experience[0].bullets[0].text = "Lowered incident volume with better SLOs."
    assert_same_resume_template(ref, candidate)


def test_template_guard_blocks_experience_count_change() -> None:
    ref = _sample_resume()
    candidate = _sample_resume()
    candidate.experience = candidate.experience[:1]
    try:
        assert_same_resume_template(ref, candidate)
    except ValueError as e:
        assert "experience_count" in str(e)
    else:
        raise AssertionError("Expected ValueError for changed experience_count")


def test_template_guard_blocks_bullet_layout_change() -> None:
    ref = _sample_resume()
    candidate = _sample_resume()
    candidate.experience[0].bullets = candidate.experience[0].bullets[:1]
    try:
        assert_same_resume_template(ref, candidate)
    except ValueError as e:
        assert "bullets_per_experience" in str(e)
    else:
        raise AssertionError("Expected ValueError for changed bullets_per_experience")
