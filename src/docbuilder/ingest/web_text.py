"""Fetch a URL and reduce HTML to plain text for JD extraction."""

from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Dict, Optional
from urllib.parse import urlparse

import httpx

from docbuilder.config import load_config

_GREENHOUSE_JOB_URL = re.compile(
    r"^https?://(?:job-boards\.greenhouse\.io|boards\.greenhouse\.io)/([^/]+)/jobs/(\d+)",
    re.IGNORECASE,
)
# Custom careers sites that mirror Greenhouse: /jobs/{slug}/{numeric_id}
_HOST_MAPPED_JOB_PATH = re.compile(r"^/jobs/[^/]+/(\d+)/?$", re.IGNORECASE)


class _HTMLToText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._chunks: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs) -> None:  # type: ignore[override]
        t = tag.lower()
        if t in ("script", "style", "noscript"):
            self._skip += 1
        elif t in ("br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4"):
            self._chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:  # type: ignore[override]
        t = tag.lower()
        if t in ("script", "style", "noscript") and self._skip > 0:
            self._skip -= 1
        elif t in ("p", "div", "li", "tr", "h1", "h2", "h3", "h4"):
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:  # type: ignore[override]
        if self._skip == 0 and data:
            self._chunks.append(data)

    def text(self) -> str:
        raw = "".join(self._chunks)
        raw = re.sub(r"[ \t\r\f\v]+", " ", raw)
        raw = re.sub(r"\n{3,}", "\n\n", raw)
        return raw.strip()


def _html_to_text(body: str) -> str:
    parser = _HTMLToText()
    parser.feed(body)
    parser.close()
    return parser.text()


def _normalize_host(hostname: Optional[str]) -> str:
    host = (hostname or "").lower()
    if host.startswith("www."):
        return host[4:]
    return host


def _parse_greenhouse_target(
    url: str,
    *,
    greenhouse_board_by_host: Optional[Dict[str, str]] = None,
) -> Optional[tuple[str, str]]:
    """
    Return (board_token, job_id) for Greenhouse-backed job URLs.

    Supports direct Greenhouse board links and custom careers hosts listed in
    ``docbuilder.json`` ``greenhouse_board_by_host``.
    """
    url = url.strip()
    m = _GREENHOUSE_JOB_URL.match(url)
    if m:
        return (m.group(1), m.group(2))

    board_map = greenhouse_board_by_host
    if board_map is None:
        board_map = load_config().greenhouse_board_by_host
    if not board_map:
        return None

    parsed = urlparse(url)
    host = _normalize_host(parsed.hostname)
    board_token = board_map.get(host)
    if not board_token:
        return None

    path_m = _HOST_MAPPED_JOB_PATH.match(parsed.path or "")
    if path_m:
        return (board_token, path_m.group(1))
    return None


def _fetch_greenhouse_job_text(board_token: str, job_id: str, *, timeout: float) -> str:
    api_url = f"https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs/{job_id}"
    with httpx.Client(follow_redirects=True, timeout=timeout) as client:
        r = client.get(api_url)
        r.raise_for_status()
        payload = r.json()
    title = (payload.get("title") or "").strip()
    content_html = payload.get("content") or ""
    body = _html_to_text(content_html) if content_html else ""
    if title:
        body = f"{title}\n\n{body}".strip() if body else title
    if not body.strip():
        raise ValueError(f"Greenhouse job {job_id} returned no content")
    return body.strip()[:50_000]


def _fetch_playwright_text(url: str, *, timeout: float) -> str:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise RuntimeError(
            'Playwright not installed. Run: pip install -e ".[apply]" && playwright install chromium'
        ) from e

    timeout_ms = int(timeout * 1000)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            # ``networkidle`` often never fires on modern careers sites (analytics, websockets).
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            try:
                page.wait_for_load_state("load", timeout=min(8000, timeout_ms))
            except Exception:  # noqa: BLE001
                pass
            html = page.content()
        finally:
            browser.close()
    return _html_to_text(html)


def _default_fetch_headers() -> dict[str, str]:
    return {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }


def fetch_url_text(url: str, *, timeout: float = 30.0) -> str:
    """Fetch job posting plain text (listing page → apply links → API fallback)."""

    from docbuilder.ingest.listing_fetch import fetch_listing_job_text

    result = fetch_listing_job_text(url, timeout=timeout)
    if not result.ok or not result.text.strip():
        raise RuntimeError(result.reason or "Could not fetch job posting text")
    return result.text
