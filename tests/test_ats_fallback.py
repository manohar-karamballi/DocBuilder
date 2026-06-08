"""ATS-specific listing fallbacks."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from docbuilder.apply.portals import detect_portal
from docbuilder.ingest.ats_fallback import try_ats_fallbacks


def test_detect_portal_routes_workday() -> None:
    url = "https://acme.wd5.myworkdayjobs.com/en-US/careers/job/Engineer_R123"
    assert detect_portal(url) == "workday"


def test_try_ats_fallbacks_uses_greenhouse_for_board_url() -> None:
    ok = MagicMock(ok=True, text="Title\n\nAbout the Role\n\nRequirements: Python and leadership.", source="greenhouse_api")
    with patch("docbuilder.ingest.ats_fallback._try_greenhouse", return_value=ok):
        result = try_ats_fallbacks(
            ["https://job-boards.greenhouse.io/doordashcanada/jobs/7782911"],
            timeout=5.0,
        )
    assert result.ok
    assert result.source == "greenhouse_api"


def test_try_ats_fallbacks_tries_workday_page() -> None:
    url = "https://acme.wd5.myworkdayjobs.com/en-US/job/123"
    page_ok = MagicMock(
        ok=True,
        text="About the Role\n\nYou will lead the team.\n\nRequirements: 8+ years and distributed systems.",
        source="workday_page",
    )
    with patch("docbuilder.ingest.ats_fallback._try_ats_for_url", return_value=page_ok):
        result = try_ats_fallbacks([url], timeout=5.0)
    assert result.ok
    assert result.source == "workday_page"
