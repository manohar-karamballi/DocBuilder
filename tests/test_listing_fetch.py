"""Listing URL fetch: JD heuristic, apply-link discovery, API fallback ordering."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import httpx
import pytest

from docbuilder.ingest.listing_fetch import (
    _discover_action_links,
    fetch_listing_job_text,
    looks_like_job_description,
)


def test_looks_like_job_description_positive() -> None:
    text = (
        "About the Role\n\n"
        "You will lead the engineering team and own the platform roadmap.\n\n"
        "Requirements:\n- 8 years experience\n- Strong communication\n"
        "- Distributed systems and compliance experience preferred for this tier-0 service."
    )
    assert looks_like_job_description(text)


def test_looks_like_job_description_negative_short() -> None:
    assert not looks_like_job_description("Apply now")


def test_discover_action_links_prefers_greenhouse() -> None:
    html = """
    <html><body>
    <a href="/jobs/foo/99">View job</a>
    <a href="https://job-boards.greenhouse.io/doordashcanada/jobs/7782911">Apply</a>
    </body></html>
    """
    links = _discover_action_links(html, "https://careers.example.com/jobs/foo/99/")
    assert links
    assert "greenhouse.io" in links[0]


def test_fetch_listing_page_first_without_api_when_jd_present() -> None:
    html = (
        "<html><body><h1>Engineer</h1>"
        "<p>About the Role</p><p>You will build systems and lead the tax platform team.</p>"
        "<p>Requirements: Python, leadership, and distributed systems experience across regions. "
        "We are looking for a manager who can partner with finance and legal stakeholders.</p>"
        "</body></html>"
    )

    def fake_fetch(url: str, *, timeout: float):
        return html, url, None

    with patch("docbuilder.ingest.listing_fetch._fetch_html", side_effect=fake_fetch):
        with patch("docbuilder.ingest.listing_fetch.try_ats_fallbacks") as api:
            api.return_value.ok = False
            result = fetch_listing_job_text("https://careers.example.com/jobs/x/1/", timeout=5.0)
    assert result.ok
    assert result.source == "listing_page"
    api.assert_not_called()


def test_fetch_follows_apply_link_before_api() -> None:
    listing_html = "<html><body><a href='https://boards.example.com/acme/jobs/42'>Apply now</a></body></html>"
    job_html = (
        "<html><body><h1>Role</h1><p>About the job and team mission for this platform.</p>"
        "<p>Requirements: Must have 5+ years of software engineering and leadership skills. "
        "You will own the roadmap and partner with product and finance stakeholders daily.</p>"
        "</body></html>"
    )
    calls: list[str] = []

    def fake_fetch(url: str, *, timeout: float):
        calls.append(url)
        if "careers.example.com" in url:
            return listing_html, url, None
        return job_html, url, None

    with patch("docbuilder.ingest.listing_fetch._fetch_html", side_effect=fake_fetch):
        with patch("docbuilder.ingest.listing_fetch.try_ats_fallbacks") as api:
            api.return_value = MagicMock(ok=False, reason="api unused")
            result = fetch_listing_job_text("https://careers.example.com/jobs/slug/42/", timeout=5.0)
    assert result.ok
    assert result.source == "apply_link"
    assert len(calls) >= 2


def test_fetch_api_fallback_when_listing_blocked() -> None:
    api_result = MagicMock(ok=True, text="Title\n\nAbout the Role\n\nRequirements: x", fetched_url="u", source="greenhouse_api")

    with patch("docbuilder.ingest.listing_fetch._fetch_html", return_value=(None, "https://careers.example.com/j/1/", "HTTP 403")):
        with patch("docbuilder.ingest.listing_fetch.try_ats_fallbacks", return_value=api_result):
            result = fetch_listing_job_text("https://careers.example.com/j/1/", timeout=5.0)
    assert result.ok
    assert result.source == "greenhouse_api"


def test_fetch_respects_max_apply_links() -> None:
    listing_html = "<html><body>" + "".join(
        f"<a href='https://careers.example.com/apply/{i}'>Apply {i}</a>" for i in range(6)
    ) + "</body></html>"
    job_html = (
        "<html><body><h1>Role</h1><p>About the job and team mission for this platform.</p>"
        "<p>Requirements: Must have 5+ years of software engineering and leadership skills. "
        "You will own the roadmap and partner with product and finance stakeholders daily.</p>"
        "</body></html>"
    )
    calls: list[str] = []

    def fake_fetch(url: str, *, timeout: float):
        calls.append(url)
        if "careers.example.com/jobs/x" in url:
            return listing_html, url, None
        return job_html, url, None

    with patch("docbuilder.ingest.listing_fetch._fetch_html", side_effect=fake_fetch):
        with patch("docbuilder.ingest.listing_fetch.try_ats_fallbacks") as api:
            api.return_value = MagicMock(ok=False, reason="api unused")
            result = fetch_listing_job_text(
                "https://careers.example.com/jobs/x/1/",
                timeout=5.0,
                max_apply_links=2,
            )
    assert result.ok
    assert result.source == "apply_link"
    assert len([u for u in calls if "/apply/" in u]) <= 2


def test_fetch_failure_one_liner() -> None:
    with patch("docbuilder.ingest.listing_fetch._fetch_html", return_value=(None, "https://x.com/j/1", "HTTP 403")):
        with patch(
            "docbuilder.ingest.listing_fetch.try_ats_fallbacks",
            return_value=MagicMock(ok=False, reason="Greenhouse API HTTP 404"),
        ):
            result = fetch_listing_job_text("https://x.com/j/1", timeout=5.0)
    assert not result.ok
    assert "403" in result.reason or "404" in result.reason
