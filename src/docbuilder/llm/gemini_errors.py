"""User-facing and log formatting for Gemini API failures."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Tuple

from docbuilder.llm.rate_limit import DailyQuotaExceededError, is_rate_limit_error, parse_retry_after_s

__all__ = [
    "DailyQuotaExceededError",
    "GoogleQuotaInfo",
    "enrich_interrupt_message",
    "extract_google_api_detail",
    "format_gauntlet_interrupt_log_lines",
    "gemini_failure_guidance",
    "parse_google_quota_error",
    "split_interrupt_detail",
    "summarize_google_api_error",
]


@dataclass(frozen=True)
class GoogleQuotaInfo:
    limit: int | None = None
    used: int | None = None
    model: str | None = None
    retry_after_s: float | None = None
    free_tier: bool = False
    metric: str | None = None
    provider: str | None = None  # groq | gemini | None


def _parse_groq_quota(blob: str) -> GoogleQuotaInfo | None:
    if "groq.com" not in blob.lower() and "tokens per day" not in blob.lower():
        if not re.search(r"organization `org_", blob):
            return None
    limit: int | None = None
    used: int | None = None
    model: str | None = None
    metric: str | None = None
    m = re.search(
        r"tokens per day \(TPD\):\s*Limit\s*(\d+),\s*Used\s*(\d+)",
        blob,
        re.IGNORECASE,
    )
    if m:
        limit = int(m.group(1))
        used = int(m.group(2))
        metric = "tokens per day (TPD)"
    m = re.search(r"for model `([^`]+)`", blob)
    if m:
        model = m.group(1).strip()
    retry_after_s = parse_retry_after_s(blob)
    if limit is None and model is None and retry_after_s is None:
        return None
    return GoogleQuotaInfo(
        limit=limit,
        used=used,
        model=model,
        retry_after_s=retry_after_s,
        metric=metric,
        provider="groq",
    )


def parse_google_quota_error(text: str) -> GoogleQuotaInfo:
    """Best-effort parse of Google or Groq 429 quota error payloads."""

    blob = (text or "").replace("\n", " ")
    groq = _parse_groq_quota(blob)
    if groq is not None:
        return groq

    limit: int | None = None
    model: str | None = None
    retry_after_s = parse_retry_after_s(blob)
    metric: str | None = None
    free_tier = "free_tier" in blob.lower() or "free tier" in blob.lower()

    m = re.search(r"limit:\s*(\d+)", blob, re.IGNORECASE)
    if m:
        limit = int(m.group(1))
    m = re.search(r"model:\s*([\w./-]+)", blob, re.IGNORECASE)
    if m:
        model = m.group(1)
    m = re.search(r"metric:\s*([^,\n]+)", blob, re.IGNORECASE)
    if m:
        metric = m.group(1).strip()

    return GoogleQuotaInfo(
        limit=limit,
        model=model,
        retry_after_s=retry_after_s,
        free_tier=free_tier,
        metric=metric,
        provider="gemini",
    )


def _format_wait_hint(retry_after_s: float) -> str:
    total = int(retry_after_s + 0.5)
    if total >= 60:
        mins, secs = divmod(total, 60)
        return f"**{mins}m {secs}s**"
    return f"**{total}s**"


def summarize_google_api_error(exc: Exception | None) -> str:
    """Short human-readable summary (avoid dumping full JSON into UI/logs)."""

    if exc is None:
        return ""
    raw = str(exc).strip().replace("\n", " ")
    info = parse_google_quota_error(raw)
    parts: List[str] = []
    code = getattr(exc, "code", None)
    if code is not None:
        parts.append(f"HTTP {code}")
    if info.provider == "groq":
        parts.append("Groq")
    if info.metric:
        parts.append(info.metric)
    if info.used is not None and info.limit is not None:
        parts.append(f"used {info.used:,}/{info.limit:,}")
    elif info.limit is not None:
        parts.append(f"quota limit {info.limit:,}")
    if info.model:
        parts.append(f"model {info.model}")
    if info.retry_after_s is not None:
        parts.append(f"retry in {_format_wait_hint(info.retry_after_s).strip('*')}")
    msg_match = re.search(r'"message"\s*:\s*"((?:\\"|[^"])*)"', raw)
    if not msg_match:
        msg_match = re.search(r"'message':\s*'((?:\\'|[^'])*)'", raw)
    if msg_match:
        msg = msg_match.group(1).replace("\\n", " ").strip()
        if len(msg) > 160:
            msg = msg[:157] + "..."
        parts.append(msg)
    elif "RESOURCE_EXHAUSTED" in raw.upper():
        parts.append("RESOURCE_EXHAUSTED (quota exceeded)")
    return " — ".join(parts)[:800]


def extract_google_api_detail(exc: Exception | None) -> str:
    return summarize_google_api_error(exc)


def _combined_error_text(exc: Exception) -> str:
    chunks: List[str] = [str(exc)]
    if hasattr(exc, "google_detail"):
        chunks.append(str(getattr(exc, "google_detail") or ""))
    if hasattr(exc, "cause_exc") and getattr(exc, "cause_exc") is not None:
        chunks.append(str(getattr(exc, "cause_exc")))
    probe = getattr(exc, "__cause__", None)
    if probe is not None and probe is not exc:
        chunks.append(str(probe))
        if hasattr(probe, "google_detail"):
            chunks.append(str(getattr(probe, "google_detail") or ""))
        if hasattr(probe, "cause_exc") and getattr(probe, "cause_exc") is not None:
            chunks.append(str(getattr(probe, "cause_exc")))
    return " ".join(chunks)


def _fast_quality_note(*, fast_quality_mode: bool) -> str:
    if fast_quality_mode:
        return (
            " **Fast quality mode is already on.** Each resume still uses several API calls — "
            "do not click **Resume batch** repeatedly."
        )
    return " Turn on **Fast quality mode** in Control pane to reduce calls per listing."


def gemini_failure_guidance(
    exc: Exception,
    *,
    fast_quality_mode: bool = False,
    exhausted_retries: bool = False,
) -> str:
    """Actionable resume/wait hint based on failure type and parsed Google quota info."""

    if isinstance(exc, DailyQuotaExceededError):
        return (
            "Daily Gemini quota reached (free tier). Quota resets at midnight Pacific time. "
            "Waiting an hour will not help until the reset. Enable billing or set "
            "`GEMINI_RATE_LIMIT=paid`."
        )

    combined = _combined_error_text(exc)
    info = parse_google_quota_error(combined)
    fq = _fast_quality_note(fast_quality_mode=fast_quality_mode)

    if info.provider == "groq" and info.retry_after_s is not None:
        wait = _format_wait_hint(info.retry_after_s + 5.0)
        tpd = ""
        if info.used is not None and info.limit is not None:
            tpd = f" (**{info.used:,}/{info.limit:,}** daily tokens used)"
        if exhausted_retries:
            return (
                f"Groq rate limit{tpd}. The API asked to wait {wait} before retrying. "
                f"Wait at least {wait}, then click **Resume batch** once — do not click repeatedly.{fq}"
            )
        return (
            f"Groq rate limit{tpd}. Waiting {wait} as requested by the API, then retrying automatically…"
        )

    if exhausted_retries and info.free_tier and info.limit is not None and info.limit <= 30:
        return (
            f"Google free-tier quota for **{info.model or 'gemini-2.5-flash'}** looks **exhausted** "
            f"(reported cap: **{info.limit}** — on many accounts this is a **daily** limit, not per minute).{fq} "
            "Check https://ai.dev/rate-limit for your project. "
            "Quota usually resets at **midnight Pacific**, or enable billing. "
            "**Waiting 1 hour will not help** if today's cap is already used up."
        )

    if (
        info.retry_after_s is not None
        and info.retry_after_s < 120
        and info.limit is not None
        and info.limit >= 10
        and not exhausted_retries
    ):
        wait_s = max(60, int(info.retry_after_s) + 10)
        return (
            f"Per-minute quota (~{info.limit} requests/min for {info.model or 'this model'}). "
            f"Wait **{wait_s} seconds**, then click **Resume batch** once.{fq}"
        )

    if is_rate_limit_error(exc) or any(
        n in combined.lower()
        for n in (
            "resource exhausted",
            "resource_exhausted",
            "quota exceeded",
            "rate limit",
            "after 8 retries",
            "after 3 retries",
        )
    ):
        return (
            "Gemini quota/rate limit hit."
            + fq
            + " If you already waited a long time, you may have hit a **daily** free-tier cap — "
            "check https://ai.dev/rate-limit before resuming."
        )

    if any(n in combined.lower() for n in ("503", "overloaded", "temporarily unavailable")):
        return (
            f"Gemini was briefly unavailable. Wait **2–5 minutes**, then click **Resume batch** once.{fq}"
        )
    return f"Wait a few minutes, then click **Resume batch** once.{fq}"


def split_interrupt_detail(text: str) -> Tuple[str, str, str]:
    """Split stored/log interrupt text into headline, google summary, and guidance."""

    headline = ""
    google = ""
    guidance = ""
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("Google API detail:"):
            google = stripped.split(":", 1)[1].strip()
        elif stripped.startswith("Suggested action:"):
            guidance = stripped.split(":", 1)[1].strip()
        elif not headline:
            headline = stripped
    if not headline:
        headline = text.strip().split("\n", 1)[0].strip()
    return headline, google, guidance


def format_gauntlet_interrupt_log_lines(
    exc: Exception,
    *,
    fast_quality_mode: bool = False,
) -> List[str]:
    """Progress-log lines for a gauntlet interrupt, including underlying Google error text."""

    lines = [str(exc)]
    root = getattr(exc, "__cause__", None)
    if root is None:
        lines.append(
            "Suggested action: "
            + gemini_failure_guidance(exc, fast_quality_mode=fast_quality_mode, exhausted_retries=True)
        )
        return lines

    detail = ""
    if hasattr(root, "google_detail"):
        detail = str(getattr(root, "google_detail") or "").strip()
    elif isinstance(root, Exception):
        detail = summarize_google_api_error(root)
    label = "Groq API detail" if "Groq" in detail else "Google API detail"
    if detail:
        lines.append(f"{label}: {detail}")

    lines.append(
        "Suggested action: "
        + gemini_failure_guidance(
            root,
            fast_quality_mode=fast_quality_mode,
            exhausted_retries=True,
        )
    )
    return lines


def enrich_interrupt_message(message: str, log_text: str) -> str:
    """Append Google detail / guidance from a gauntlet progress log to a short UI message."""

    if not log_text.strip():
        return message
    _, google, guidance = split_interrupt_detail(log_text)
    headline, _, _ = split_interrupt_detail(message)
    base = headline or message.strip().split("\n", 1)[0].strip()
    extras: List[str] = []
    if google:
        extras.append(f"Google API detail: {google}")
    if guidance:
        extras.append(f"Suggested action: {guidance}")
    if not extras:
        return message
    return base + "\n\n" + "\n".join(extras)
