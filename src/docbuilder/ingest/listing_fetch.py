"""Fetch job posting text from listing URLs (page first, apply links, API last)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import List, Optional, Sequence, Tuple
from urllib.parse import urljoin, urlparse

import httpx

from docbuilder.ingest.ats_fallback import ats_link_priority_score, try_ats_fallbacks
from docbuilder.ingest.web_text import (
    _default_fetch_headers,
    _fetch_playwright_text,
    _html_to_text,
    _parse_greenhouse_target,
)
from docbuilder.config import load_config
from docbuilder.apply.portals import detect_portal

_APPLY_LINK_LABEL = re.compile(
    r"\b("
    r"apply(?:\s+now)?|"
    r"go\s+to\s+job|"
    r"view\s+(?:this\s+)?job|"
    r"see\s+(?:this\s+)?job|"
    r"apply\s+for\s+(?:this\s+)?(?:job|role|position)|"
    r"submit\s+application|"
    r"view\s+posting|"
    r"job\s+details"
    r")\b",
    re.IGNORECASE,
)

_JD_SIGNALS = (
    "responsibilit",
    "requirement",
    "qualification",
    "about the role",
    "about the job",
    "about the team",
    "what you",
    "what you'll",
    "we're looking",
    "we are looking",
    "you will",
    "you'll",
    "minimum qualification",
    "preferred qualification",
    "job description",
)

_MAX_APPLY_LINKS = 8


@dataclass(frozen=True)
class ListingFetchResult:
    ok: bool
    text: str = ""
    fetched_url: str = ""
    source: str = ""  # listing_page | apply_link | greenhouse_api | workday_page | lever_api | ...
    reason: str = ""


class _LinkCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._in_anchor = False
        self._href = ""
        self._parts: List[str] = []
        self.links: List[Tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs) -> None:  # type: ignore[override]
        if tag.lower() != "a":
            return
        href = ""
        for k, v in attrs:
            if k.lower() == "href" and v:
                href = v.strip()
                break
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            return
        self._in_anchor = True
        self._href = href
        self._parts = []

    def handle_endtag(self, tag: str) -> None:  # type: ignore[override]
        if tag.lower() == "a" and self._in_anchor:
            label = " ".join(self._parts).strip()
            self.links.append((self._href, label))
            self._in_anchor = False
            self._href = ""
            self._parts = []

    def handle_data(self, data: str) -> None:  # type: ignore[override]
        if self._in_anchor and data:
            self._parts.append(data.strip())


def looks_like_job_description(text: str) -> bool:
    """Heuristic: posting body vs navigation-only / apply shell."""

    body = (text or "").strip()
    if len(body) < 200:
        return False
    lower = body.lower()
    hits = sum(1 for s in _JD_SIGNALS if s in lower)
    return hits >= 2


def _discover_action_links(html: str, base_url: str) -> List[str]:
    collector = _LinkCollector()
    try:
        collector.feed(html)
        collector.close()
    except Exception:  # noqa: BLE001
        return []

    seen: set[str] = set()
    ranked: List[Tuple[int, str]] = []
    for href, label in collector.links:
        absolute = urljoin(base_url, href)
        if absolute in seen:
            continue
        seen.add(absolute)
        score = ats_link_priority_score(absolute, label)
        if _APPLY_LINK_LABEL.search(label or ""):
            score += 5
        if score > 0:
            ranked.append((score, absolute))

    ranked.sort(key=lambda x: (-x[0], x[1]))
    return [u for _, u in ranked[:_MAX_APPLY_LINKS]]


def _fetch_html(url: str, *, timeout: float) -> Tuple[Optional[str], str, Optional[str]]:
    """
    Return (html, final_url, error_one_liner).
    Tries httpx then Playwright on 403.
    """

    url = url.strip()
    try:
        with httpx.Client(follow_redirects=True, timeout=timeout) as client:
            r = client.get(url, headers=_default_fetch_headers())
            if r.status_code == 403:
                try:
                    text = _fetch_playwright_text(url, timeout=timeout)
                    return text, url, None
                except Exception as exc:  # noqa: BLE001
                    return None, url, f"Blocked (403) and browser fetch failed: {exc}"
            r.raise_for_status()
            return r.text, str(r.url), None
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        return None, url, f"HTTP {code} for listing URL"
    except Exception as exc:  # noqa: BLE001
        return None, url, f"Could not reach URL: {exc}"


def _text_from_html(html: str) -> str:
    return _html_to_text(html).strip()[:50_000]


def _try_quick_ats_api(url: str, *, timeout: float) -> Optional[ListingFetchResult]:
    """Fast path: Greenhouse/Lever/Workday APIs before slow page crawling."""

    listing = url.strip()
    if not listing:
        return None
    if detect_portal(listing) != "generic":
        api = try_ats_fallbacks([listing], timeout=timeout)
        if api.ok:
            return api
    gh = _parse_greenhouse_target(listing, greenhouse_board_by_host=load_config().greenhouse_board_by_host)
    if gh is not None:
        api = try_ats_fallbacks([listing], timeout=timeout)
        if api.ok:
            return api
    return None


def fetch_listing_job_text(
    url: str,
    *,
    timeout: float = 30.0,
    max_apply_links: int = _MAX_APPLY_LINKS,
) -> ListingFetchResult:
    """
    Load JD text using only the listing URL and links found on that page.

    Order: listing page → apply/action links on that page → ATS fallbacks (API or portal page).
    """

    listing = url.strip()
    if not listing:
        return ListingFetchResult(ok=False, reason="Empty job URL")

    quick = _try_quick_ats_api(listing, timeout=timeout)
    if quick is not None:
        return quick

    html, final_url, fetch_err = _fetch_html(listing, timeout=timeout)
    if html is None:
        api = try_ats_fallbacks([listing], timeout=timeout)
        if api.ok:
            return api
        return ListingFetchResult(
            ok=False,
            fetched_url=listing,
            reason=fetch_err or api.reason or "Could not fetch listing URL",
        )

    text = _text_from_html(html)
    if looks_like_job_description(text):
        return ListingFetchResult(
            ok=True,
            text=text,
            fetched_url=final_url,
            source="listing_page",
        )

    apply_links = _discover_action_links(html, final_url)
    link_cap = max(0, min(int(max_apply_links), _MAX_APPLY_LINKS))
    for link in apply_links[:link_cap]:
        link_html, link_final, link_err = _fetch_html(link, timeout=timeout)
        if link_html is None:
            continue
        link_text = _text_from_html(link_html)
        if looks_like_job_description(link_text):
            return ListingFetchResult(
                ok=True,
                text=link_text,
                fetched_url=link_final,
                source="apply_link",
            )

    api_urls = [listing, final_url, *apply_links]
    api = try_ats_fallbacks(api_urls, timeout=timeout)
    if api.ok:
        return api

    if apply_links:
        return ListingFetchResult(
            ok=False,
            fetched_url=listing,
            reason=api.reason or "Apply links found but no job description text could be loaded",
        )
    if fetch_err:
        return ListingFetchResult(ok=False, fetched_url=listing, reason=fetch_err)
    return ListingFetchResult(
        ok=False,
        fetched_url=listing,
        reason=api.reason or "Page loaded but no job description or apply link found",
    )


def fetch_url_text(url: str, *, timeout: float = 30.0) -> str:
    """Backward-compatible helper; raises on failure."""

    result = fetch_listing_job_text(url, timeout=timeout)
    if not result.ok or not result.text.strip():
        raise RuntimeError(result.reason or "Could not fetch job posting text")
    return result.text
