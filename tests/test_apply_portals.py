"""Portal detection for job application auto-fill."""

from __future__ import annotations

from docbuilder.apply.portals import detect_portal


def test_detect_greenhouse() -> None:
    assert detect_portal("https://job-boards.greenhouse.io/anthropic/jobs/123") == "greenhouse"
    assert detect_portal("https://boards.greenhouse.io/acme/jobs/1") == "greenhouse"


def test_detect_workday() -> None:
    assert detect_portal("https://acme.wd5.myworkdayjobs.com/en-US/careers/job/123") == "workday"
    assert detect_portal("https://company.myworkdayjobs.com/role") == "workday"


def test_detect_vantana() -> None:
    assert detect_portal("https://careers.example.com/vantana/posting/1") == "vantana"
    assert detect_portal("https://jobs.example.com/ventana/apply") == "vantana"


def test_detect_lever() -> None:
    assert detect_portal("https://jobs.lever.co/acme/abc-123") == "lever"


def test_detect_ashby() -> None:
    assert detect_portal("https://jobs.ashbyhq.com/acme/145ff46b-1441-4773-bcd3-c8c90baa598a") == "ashby"


def test_detect_smartrecruiters() -> None:
    assert detect_portal("https://jobs.smartrecruiters.com/Acme/123456") == "smartrecruiters"


def test_detect_workable() -> None:
    assert detect_portal("https://apply.workable.com/acme/j/ABC123") == "workable"


def test_detect_generic() -> None:
    assert detect_portal("https://example.com/jobs/123") == "generic"
