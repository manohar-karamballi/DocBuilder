"""Compact live generation status with optional full trace (Streamlit)."""

from __future__ import annotations

import html
import logging
import re
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Mapping, Optional

from docbuilder.llm.model_catalog import ModelSpec
from docbuilder.llm.usage_tracker import (
    get_llm_usage_session,
    token_reduction_warning,
    usage_summary_line,
)

logger = logging.getLogger(__name__)

_STEP_RE = re.compile(r"^\[[^\]]+\]\s*(.*)", re.DOTALL)


def compact_step_label(line: str) -> str:
    """Strip gauntlet timing prefix for a short live status line."""

    m = _STEP_RE.match(line.strip())
    return m.group(1).strip() if m else line.strip()


def format_wall_clock(when: datetime | None = None) -> str:
    """Local time as ``HH:MM:SS`` for live status lines."""

    return (when or datetime.now()).strftime("%H:%M:%S")


def timestamp_step(step: str, *, at: datetime | None = None) -> str:
    """Prefix a status line with a wall-clock timestamp."""

    return f"[{format_wall_clock(at)}] {step}"


def format_rate_limit_wait_step(
    *,
    label: str,
    delay_s: float,
    started_at: datetime | None = None,
) -> str:
    """Human-readable rate-limit wait line with start and expected retry times."""

    started = started_at or datetime.now()
    retry_at = started + timedelta(seconds=max(0.0, delay_s))
    mins, secs = divmod(int(delay_s + 0.5), 60)
    when = f"{mins}m {secs}s" if mins else f"{secs}s"
    return (
        f"[{format_wall_clock(started)}] {label} rate limit — waiting {when} as requested "
        f"(retry ~{format_wall_clock(retry_at)}), then retrying…"
    )


def format_model_banner(spec: ModelSpec) -> str:
    provider = "Groq" if spec.provider == "groq" else "Gemini"
    return f"**Model:** {spec.label} ({provider} · `{spec.model_id}`)"


def format_batch_job_banner(*, job_index: int, total: int, company: str, role: str) -> str:
    return (
        f"**Batch:** job **{job_index + 1}** of **{total}** — "
        f"**{company}** — _{role}_"
    )


def format_usage_counters() -> str:
    sess = get_llm_usage_session()
    return (
        f"**Prompts:** {sess.api_calls} · "
        f"**Tokens out:** ~{sess.tokens_sent:,} · "
        f"**Tokens in:** ~{sess.tokens_received:,}"
    )


def format_status_markdown(
    *,
    header: str = "",
    current_step: str = "",
    trace: Optional[List[str]] = None,
) -> str:
    """Build markdown for the live generation status panel."""

    parts: List[str] = []
    if header:
        parts.append(header)
    if current_step:
        parts.append(f"**Now:** {current_step}")
    parts.append(format_usage_counters())
    warn = token_reduction_warning()
    if warn:
        parts.append(warn)
    if trace and len(trace) > 1:
        shown = trace[-8:]
        trace_block = "\n".join(f"- {html.escape(ln)}" for ln in shown)
        omitted = len(trace) - len(shown)
        trace_header = "**Recent steps**"
        if omitted:
            trace_header += f" _(latest 8 of {len(trace)} — full log saved to disk)_"
        parts.append(f"{trace_header}\n\n{trace_block}")
    return "\n\n".join(parts)


def idle_status_from_counters(counters: Mapping[str, Any]) -> str:
    """Rebuild status markdown from persisted session counters (between runs)."""

    return format_status_markdown(
        current_step=str(counters.get("current_step") or "Idle"),
        trace=None,
    ).replace(
        format_usage_counters(),
        (
            f"**Prompts:** {int(counters.get('api_calls') or 0)} · "
            f"**Tokens out:** ~{int(counters.get('tokens_sent') or 0):,} · "
            f"**Tokens in:** ~{int(counters.get('tokens_received') or 0):,}"
        ),
    )


def make_batch_jd_load_reporter(
    *,
    job_index: int,
    total: int,
    live_placeholder: Any = None,
) -> Callable[[str], None]:
    """Live status lines while fetching/extracting a batch job posting."""

    def report(detail: str) -> None:
        header = f"**Loading batch job {job_index + 1} of {total}**"
        text = f"{header}\n\n{detail}"
        if live_placeholder is not None:
            try:
                live_placeholder.markdown(text)
            except Exception:  # noqa: BLE001
                pass

    return report


def compact_status_label(current_step: str, *, max_len: int = 120) -> str:
    sess = get_llm_usage_session()
    label = (
        f"{current_step} · {sess.api_calls} prompt(s) · "
        f"~{sess.tokens_sent:,} out / ~{sess.tokens_received:,} in"
    )
    if len(label) <= max_len:
        return label
    return label[: max_len - 1] + "…"


class GenerationProgressUI:
    """Show current step + live counters; full trace below the main status line."""

    def __init__(
        self,
        live_placeholder: Any,
        *,
        status_box: Any = None,
        header: str = "",
        status_label: str = "",
    ) -> None:
        self.live_placeholder = live_placeholder
        self.status_box = status_box
        self.header = header
        self.status_label_base = status_label or "Building draft…"
        self.trace: List[str] = []
        self.current_step = "Preparing…"
        self.persist_log: Optional[List[str]] = None

    def attach_persist_log(self, log: List[str]) -> None:
        """Mirror trace lines into a list written to ``gauntlet_progress.log``."""

        self.persist_log = log

    def _record(self, line: str) -> None:
        self.trace.append(line)
        if self.persist_log is not None:
            self.persist_log.append(line)

    def _sync_session_counters(self) -> None:
        try:
            import streamlit as st

            sess = get_llm_usage_session()
            st.session_state["_gen_usage_counters"] = {
                "api_calls": sess.api_calls,
                "tokens_sent": sess.tokens_sent,
                "tokens_received": sess.tokens_received,
                "current_step": self.current_step,
            }
        except Exception:  # noqa: BLE001
            pass

    def set_header(self, header: str) -> None:
        self.header = header
        self.render()

    def set_step(self, step: str, *, trace: bool = False) -> None:
        self.current_step = step
        if trace:
            self._record(step)
        self.render()

    def log(self, line: str) -> None:
        self.current_step = compact_step_label(line)
        self._record(line)
        self.render()

    def llm_usage_listener(self, info: Dict[str, Any]) -> None:
        event = str(info.get("event") or "")
        call_n = int(info.get("call") or 0)
        ctx_label = str(info.get("context_label") or "").strip()

        if event == "before":
            sent = int(info.get("sent") or 0)
            if ctx_label:
                line = f"{ctx_label} — sending ~{sent:,} tokens"
                self.current_step = f"{ctx_label} (~{sent:,} out)…"
            else:
                line = f"Prompt #{call_n}: sending ~{sent:,} tokens"
                self.current_step = f"Prompt #{call_n} (~{sent:,} tokens out)…"
        elif event == "after":
            recv = int(info.get("received") or 0)
            sent = int(info.get("sent") or 0)
            total_sent = int(info.get("total_sent") or 0)
            total_recv = int(info.get("total_received") or 0)
            if ctx_label:
                line = (
                    f"{ctx_label} — ~{sent:,} out / ~{recv:,} in "
                    f"(session ~{total_sent:,} sent / ~{total_recv:,} received)"
                )
                self.current_step = f"{ctx_label} — ~{sent:,} out / ~{recv:,} in"
            else:
                line = (
                    f"Prompt #{call_n}: received ~{recv:,} tokens "
                    f"(session ~{total_sent:,} sent / ~{total_recv:,} received)"
                )
        else:
            return
        self._record(line)
        self.render()

    def finish_draft(self) -> str:
        summary = usage_summary_line()
        self.current_step = summary
        self._record(summary)
        self.render()
        return summary

    def error(self, msg: str) -> None:
        self.current_step = f"Error: {msg}"
        self._record(f"**Error:** {msg}")
        self.render()

    def make_progress_callback(self) -> Callable[[str], None]:
        return self.log

    def render(self) -> None:
        body = format_status_markdown(
            header=self.header,
            current_step=self.current_step,
            trace=self.trace,
        )
        try:
            if self.live_placeholder is not None:
                self.live_placeholder.markdown(body)
            elif self.status_box is not None:
                self.status_box.markdown(body)
            if self.status_box is not None:
                self.status_box.update(label=compact_status_label(self.current_step))
            self._sync_session_counters()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Generation progress UI render failed: %s", exc)
            try:
                if self.status_box is not None:
                    self.status_box.markdown(body)
            except Exception:  # noqa: BLE001
                pass
