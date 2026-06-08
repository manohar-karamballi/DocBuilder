"""Human-readable labels and finding summaries for gauntlet progress logging."""

from __future__ import annotations

import logging
import time
from typing import Callable, List, Optional, Tuple

from docbuilder.evaluation.schemas import Finding, LaneId

LANE_DISPLAY: dict[LaneId, str] = {
    "ats": "ATS",
    "recruiter": "Recruiter screen",
    "hiring_manager": "Hiring manager",
    "level_calibrator": "Level calibration",
    "formatter": "Formatting",
}


def make_timed_emit(
    *,
    log_progress: bool,
    module_logger: logging.Logger,
    progress: Optional[Callable[[str], None]] = None,
) -> Tuple[Callable[[str], None], float]:
    """
    Wrap progress messages with ``[+Xs this step | Ys total]`` (wall clock, ``perf_counter``).

    Returns ``(emit, t0)`` — use ``time.perf_counter() - t0`` for an exact footer total.
    """

    t0 = time.perf_counter()
    last_ts = [t0]

    def emit(msg: str) -> None:
        now = time.perf_counter()
        step_s = now - last_ts[0]
        total_s = now - t0
        last_ts[0] = now
        line = f"[+{step_s:5.1f}s this step | {total_s:6.1f}s total] {msg}"
        if log_progress:
            module_logger.info(line)
        if progress is not None:
            progress(line)

    return emit, t0


def make_timed_list_emit(
    log_lines: List[str],
    progress: Optional[Callable[[str], None]] = None,
) -> Tuple[Callable[[str], None], float]:
    """Like :func:`make_timed_emit` but only appends to ``log_lines`` (no module logger)."""

    t0 = time.perf_counter()
    last_ts = [t0]

    def emit(msg: str) -> None:
        now = time.perf_counter()
        step_s = now - last_ts[0]
        total_s = now - t0
        last_ts[0] = now
        line = f"[+{step_s:5.1f}s this step | {total_s:6.1f}s total] {msg}"
        log_lines.append(line)
        if progress is not None:
            progress(line)

    return emit, t0


def format_review_feedback_markdown(
    lane_label: str,
    attempt: int,
    attempt_cap: int,
    findings: List[Finding],
    *,
    headline: str = "Reviewer feedback",
    max_items: int = 30,
    max_msg_len: int = 600,
) -> str:
    """
    Single markdown block for live UI: lane, attempt, and enumerated findings (for one screen slot).
    """

    if not findings:
        return f"**{lane_label}** · attempt {attempt} of {attempt_cap}\n\n_No findings._"

    lines: List[str] = [
        f"**{lane_label}** · attempt **{attempt}** of **{attempt_cap}**",
        "",
        f"**{headline}** ({len(findings)} item(s))",
        "",
    ]
    shown = findings[:max_items]
    for i, f in enumerate(shown, 1):
        msg = f.message.replace("\n", " ").strip()
        if len(msg) > max_msg_len:
            msg = msg[: max_msg_len - 3] + "..."
        lines.append(f"{i}. **[{f.severity.value}]** `{f.code}` — {msg}")
    extra = len(findings) - len(shown)
    if extra > 0:
        lines.append("")
        lines.append(f"_…and {extra} more (see full pipeline log below)._")
    return "\n".join(lines)


def summarize_findings(findings: List[Finding], *, limit: int = 4, max_msg_len: int = 140) -> str:
    """Compact text for logs (severity, code, truncated message)."""

    if not findings:
        return ""
    parts: List[str] = []
    for f in findings[:limit]:
        msg = f.message.replace("\n", " ").strip()
        if len(msg) > max_msg_len:
            msg = msg[: max_msg_len - 3] + "..."
        parts.append(f"{f.severity.value} {f.code}: {msg}")
    extra = len(findings) - limit
    if extra > 0:
        parts.append(f"(+{extra} more)")
    return " · ".join(parts)
