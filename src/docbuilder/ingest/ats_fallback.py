"""Last-resort job posting fetchers for known ATS platforms (API or portal page)."""

from __future__ import annotations

import re
from typing import List, Optional, Sequence, Tuple
from urllib.parse import urlparse

import httpx

from docbuilder.apply.portals import PortalKind, detect_portal
from docbuilder.config import load_config
from docbuilder.ingest.web_text import (
    _default_fetch_headers,
    _fetch_greenhouse_job_text,
    _fetch_playwright_text,
    _html_to_text,
    _parse_greenhouse_target,
)

_LEVER_JOB_URL = re.compile(
    r"^https?://(?:jobs\.(?:eu\.)?lever\.co)/([^/]+)/([0-9a-f-]{36}|[^/?#]+)",
    re.IGNORECASE,
)
_ASHBY_JOB_URL = re.compile(
    r"^https?://jobs\.ashbyhq\.com/([^/]+)/([0-9a-f-]{36}|[^/?#]+)",
    re.IGNORECASE,
)
_SMARTRECRUITERS_JOB_URL = re.compile(
    r"^https?://(?:jobs\.smartrecruiters\.com|careers\.smartrecruiters\.com)/([^/]+)/([^/?#]+)",
    re.IGNORECASE,
)
_WORKABLE_JOB_URL = re.compile(
    r"^https?://apply\.workable\.com/([^/]+)/j/([^/?#]+)",
    re.IGNORECASE,
)

_ATS_HOST_BOOSTS: Tuple[Tuple[str, int], ...] = (
    ("greenhouse.io", 10),
    ("grnhse.com", 10),
    ("myworkdayjobs.com", 10),
    ("myworkday.com", 8),
    ("lever.co", 9),
    ("ashbyhq.com", 9),
    ("smartrecruiters.com", 8),
    ("workable.com", 8),
)


def ats_link_priority_score(url: str, label: str = "") -> int:
    """Higher score = prefer this URL when discovering apply links on a careers page."""

    host = (urlparse(url).hostname or "").lower()
    score = 0
    for needle, pts in _ATS_HOST_BOOSTS:
        if needle in host:
            score = max(score, pts)
    if detect_portal(url) != "generic":
        score = max(score, 6)
    path = (urlparse(url).path or "").lower()
    if "/jobs/" in path or "/job/" in path or "/j/" in path:
        score += 2
    if label and re.search(r"\bapply\b", label, re.I):
        score += 3
    return score


def _fetch_page_text(url: str, *, timeout: float, prefer_browser: bool = False) -> Tuple[Optional[str], str, str]:
    """Return (plain_text, final_url, error_one_liner)."""

    url = url.strip()
    if prefer_browser:
        try:
            html = _fetch_playwright_text(url, timeout=timeout)
            return _html_to_text(html).strip()[:50_000], url, ""
        except Exception as exc:  # noqa: BLE001
            return None, url, f"Browser fetch failed: {exc}"

    try:
        with httpx.Client(follow_redirects=True, timeout=timeout) as client:
            r = client.get(url, headers=_default_fetch_headers())
            if r.status_code == 403:
                try:
                    html = _fetch_playwright_text(url, timeout=timeout)
                    return _html_to_text(html).strip()[:50_000], url, ""
                except Exception as exc:  # noqa: BLE001
                    return None, url, f"Blocked (403) and browser fetch failed: {exc}"
            r.raise_for_status()
            ctype = (r.headers.get("content-type") or "").lower()
            body = r.text
            final = str(r.url)
    except httpx.HTTPStatusError as exc:
        return None, url, f"HTTP {exc.response.status_code}"
    except Exception as exc:  # noqa: BLE001
        return None, url, f"Could not reach URL: {exc}"

    if "html" not in ctype and not body.lstrip().lower().startswith("<!doctype html"):
        return body.strip()[:50_000], final, ""
    return _html_to_text(body).strip()[:50_000], final, ""


def _listing_result_type():
    from docbuilder.ingest.listing_fetch import ListingFetchResult

    return ListingFetchResult


def _looks_like_jd(text: str) -> bool:
    from docbuilder.ingest.listing_fetch import looks_like_job_description

    return looks_like_job_description(text)


def _ok_result(text: str, fetched_url: str, source: str):
    ListingFetchResult = _listing_result_type()
    return ListingFetchResult(ok=True, text=text.strip()[:50_000], fetched_url=fetched_url, source=source)


def _fail_result(*, fetched_url: str, source: str, reason: str):
    ListingFetchResult = _listing_result_type()
    return ListingFetchResult(ok=False, fetched_url=fetched_url, source=source, reason=reason)


def _try_greenhouse(url: str, *, timeout: float):
    gh = _parse_greenhouse_target(url, greenhouse_board_by_host=load_config().greenhouse_board_by_host)
    if gh is None:
        return None
    board_token, job_id = gh
    try:
        text = _fetch_greenhouse_job_text(board_token, job_id, timeout=timeout)
        return _ok_result(text, url, "greenhouse_api")
    except httpx.HTTPStatusError as exc:
        return _fail_result(
            fetched_url=url,
            source="greenhouse_api",
            reason=f"Greenhouse API HTTP {exc.response.status_code} ({board_token}/{job_id})",
        )
    except Exception as exc:  # noqa: BLE001
        return _fail_result(fetched_url=url, source="greenhouse_api", reason=str(exc))


def _lever_posting_text(payload: dict) -> str:
    title = (payload.get("text") or payload.get("title") or "").strip()
    parts: List[str] = []
    if title:
        parts.append(title)
    desc = payload.get("description") or payload.get("descriptionPlain") or ""
    if isinstance(desc, str) and desc.strip():
        parts.append(_html_to_text(desc) if "<" in desc else desc.strip())
    lists = payload.get("lists") or []
    if isinstance(lists, list):
        for block in lists:
            if not isinstance(block, dict):
                continue
            header = (block.get("text") or "").strip()
            content = block.get("content") or ""
            if header:
                parts.append(header)
            if isinstance(content, str) and content.strip():
                parts.append(_html_to_text(content) if "<" in content else content.strip())
    additional = payload.get("additional") or ""
    if isinstance(additional, str) and additional.strip():
        parts.append(_html_to_text(additional) if "<" in additional else additional.strip())
    return "\n\n".join(p for p in parts if p).strip()


def _try_lever(url: str, *, timeout: float):
    m = _LEVER_JOB_URL.match(url.strip())
    if not m:
        return None
    site, posting_id = m.group(1), m.group(2)
    api_hosts = ("https://api.lever.co", "https://api.eu.lever.co") if "eu.lever" in url.lower() else ("https://api.lever.co",)
    last_reason = "Lever API unavailable"
    for api_base in api_hosts:
        api_url = f"{api_base}/v0/postings/{site}/{posting_id}?mode=json"
        try:
            with httpx.Client(follow_redirects=True, timeout=timeout) as client:
                r = client.get(api_url, headers=_default_fetch_headers())
                r.raise_for_status()
                payload = r.json()
            text = _lever_posting_text(payload if isinstance(payload, dict) else {})
            if text and _looks_like_jd(text):
                return _ok_result(text, url, "lever_api")
            last_reason = "Lever API returned no usable description"
        except httpx.HTTPStatusError as exc:
            last_reason = f"Lever API HTTP {exc.response.status_code}"
        except Exception as exc:  # noqa: BLE001
            last_reason = f"Lever API failed: {exc}"
    text, final, err = _fetch_page_text(url, timeout=timeout, prefer_browser=False)
    if text and _looks_like_jd(text):
        return _ok_result(text, final, "lever_page")
    return _fail_result(fetched_url=url, source="lever_api", reason=last_reason if not err else err)


def _ashby_job_from_board(board: str, job_id: str, *, timeout: float) -> Optional[dict]:
    api_url = f"https://api.ashbyhq.com/posting-api/job-board/{board}"
    with httpx.Client(follow_redirects=True, timeout=timeout) as client:
        r = client.get(api_url, headers=_default_fetch_headers())
        r.raise_for_status()
        data = r.json()
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list):
        return None
    job_id_l = job_id.lower()
    for job in jobs:
        if not isinstance(job, dict):
            continue
        for key in ("id", "jobId"):
            if str(job.get(key) or "").lower() == job_id_l:
                return job
        job_url = str(job.get("jobUrl") or job.get("applyUrl") or "")
        if job_id_l in job_url.lower():
            return job
    return None


def _try_ashby(url: str, *, timeout: float):
    m = _ASHBY_JOB_URL.match(url.strip())
    if not m:
        return None
    board, job_id = m.group(1), m.group(2)
    try:
        job = _ashby_job_from_board(board, job_id, timeout=timeout)
        if job:
            title = (job.get("title") or "").strip()
            desc = job.get("description") or job.get("descriptionHtml") or ""
            if isinstance(desc, str) and "<" in desc:
                desc = _html_to_text(desc)
            body = "\n\n".join(p for p in (title, str(desc).strip()) if p).strip()
            if body and _looks_like_jd(body):
                return _ok_result(body, url, "ashby_api")
    except httpx.HTTPStatusError as exc:
        reason = f"Ashby API HTTP {exc.response.status_code}"
    except Exception as exc:  # noqa: BLE001
        reason = f"Ashby API failed: {exc}"
    else:
        reason = "Ashby job not found on board API"
    text, final, err = _fetch_page_text(url, timeout=timeout, prefer_browser=True)
    if text and _looks_like_jd(text):
        return _ok_result(text, final, "ashby_page")
    return _fail_result(fetched_url=url, source="ashby_api", reason=err or reason)


def _try_smartrecruiters(url: str, *, timeout: float):
    m = _SMARTRECRUITERS_JOB_URL.match(url.strip())
    if not m:
        return None
    company, posting_id = m.group(1), m.group(2)
    api_url = f"https://api.smartrecruiters.com/v1/companies/{company}/postings/{posting_id}"
    try:
        with httpx.Client(follow_redirects=True, timeout=timeout) as client:
            r = client.get(api_url, headers={**_default_fetch_headers(), "Accept": "application/json"})
            r.raise_for_status()
            payload = r.json()
        job = payload.get("jobAd") if isinstance(payload, dict) else {}
        if not isinstance(job, dict):
            job = payload if isinstance(payload, dict) else {}
        title = (job.get("title") or payload.get("name") or "").strip() if isinstance(payload, dict) else ""
        sections = job.get("sections") if isinstance(job, dict) else {}
        parts: List[str] = []
        if title:
            parts.append(title)
        if isinstance(sections, dict):
            for key in ("jobDescription", "qualifications", "additionalInformation", "companyDescription"):
                block = sections.get(key)
                if isinstance(block, dict):
                    t = (block.get("title") or key).strip()
                    txt = (block.get("text") or "").strip()
                    if txt:
                        parts.append(f"{t}\n{txt}")
        body = "\n\n".join(parts).strip()
        if body and _looks_like_jd(body):
            return _ok_result(body, url, "smartrecruiters_api")
        return _fail_result(fetched_url=url, source="smartrecruiters_api", reason="No description in API response")
    except httpx.HTTPStatusError as exc:
        reason = f"SmartRecruiters API HTTP {exc.response.status_code}"
    except Exception as exc:  # noqa: BLE001
        reason = f"SmartRecruiters API failed: {exc}"
    text, final, err = _fetch_page_text(url, timeout=timeout, prefer_browser=False)
    if text and _looks_like_jd(text):
        return _ok_result(text, final, "smartrecruiters_page")
    return _fail_result(fetched_url=url, source="smartrecruiters_api", reason=err or reason)


def _try_workable(url: str, *, timeout: float):
    m = _WORKABLE_JOB_URL.match(url.strip())
    if not m:
        return None
    account, shortcode = m.group(1), m.group(2)
    api_url = f"https://apply.workable.com/api/v1/widget/accounts/{account}/jobs/{shortcode}"
    try:
        with httpx.Client(follow_redirects=True, timeout=timeout) as client:
            r = client.get(api_url, headers={**_default_fetch_headers(), "Accept": "application/json"})
            r.raise_for_status()
            payload = r.json()
        if isinstance(payload, dict):
            title = (payload.get("title") or "").strip()
            desc = (payload.get("description") or payload.get("full_description") or "").strip()
            if isinstance(desc, str) and "<" in desc:
                desc = _html_to_text(desc)
            body = "\n\n".join(p for p in (title, desc) if p).strip()
            if body and _looks_like_jd(body):
                return _ok_result(body, url, "workable_api")
    except Exception:  # noqa: BLE001
        pass
    text, final, err = _fetch_page_text(url, timeout=timeout, prefer_browser=True)
    if text and _looks_like_jd(text):
        return _ok_result(text, final, "workable_page")
    return _fail_result(fetched_url=url, source="workable_api", reason=err or "Workable job page could not be loaded")


def _try_portal_page(url: str, portal: PortalKind, *, timeout: float):
    if portal not in ("workday", "vantana"):
        return None
    prefer_browser = portal in ("workday", "vantana")
    text, final, err = _fetch_page_text(url, timeout=timeout, prefer_browser=prefer_browser)
    if text and _looks_like_jd(text):
        return _ok_result(text, final, f"{portal}_page")
    if err:
        return _fail_result(fetched_url=url, source=f"{portal}_page", reason=err)
    return _fail_result(fetched_url=url, source=f"{portal}_page", reason="Page loaded but no job description detected")


def _try_ats_for_url(url: str, *, timeout: float):
    portal = detect_portal(url)
    handlers = {
        "greenhouse": _try_greenhouse,
        "lever": _try_lever,
        "ashby": _try_ashby,
        "smartrecruiters": _try_smartrecruiters,
        "workable": _try_workable,
        "workday": lambda u, timeout=timeout: _try_portal_page(u, "workday", timeout=timeout),
        "vantana": lambda u, timeout=timeout: _try_portal_page(u, "vantana", timeout=timeout),
    }
    fn = handlers.get(portal)
    if fn is not None:
        return fn(url, timeout=timeout)
    return None


def try_ats_fallbacks(urls: Sequence[str], *, timeout: float = 30.0):
    """
    Try ATS-specific fallbacks for each URL (API when available, else portal page).

    URLs are tried in order; first success wins.
    """

    seen: set[str] = set()
    reasons: List[str] = []
    for raw in urls:
        u = (raw or "").strip()
        if not u or u in seen:
            continue
        seen.add(u)
        attempt = _try_ats_for_url(u, timeout=timeout)
        if attempt is None:
            portal = detect_portal(u)
            if portal == "generic":
                continue
            reasons.append(f"{portal}: no handler for URL")
            continue
        if attempt.ok:
            return attempt
        if attempt.reason:
            reasons.append(f"{attempt.source or detect_portal(u)}: {attempt.reason}")

    # Greenhouse host-map may apply even when URL is a custom careers path
    for raw in urls:
        u = (raw or "").strip()
        if not u:
            continue
        gh = _try_greenhouse(u, timeout=timeout)
        if gh is not None:
            if gh.ok:
                return gh
            if gh.reason:
                reasons.append(gh.reason)

    summary = "; ".join(reasons[:4]) if reasons else "No ATS fallback matched these URLs"
    ListingFetchResult = _listing_result_type()
    return ListingFetchResult(ok=False, reason=summary)
