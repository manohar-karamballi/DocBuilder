"""
DocBuilder — friendly web UI (Streamlit).

Run via: ``docbuilder-ui`` (recommended) or ``pip install -e ".[ui]"`` then streamlit.

If you run ``streamlit run .../streamlit_app.py`` directly, Python only adds the ``ui``
folder to ``sys.path``, so ``import docbuilder`` may pick an **older** install from
site-packages (missing new APIs). Prepend the ``src`` root so the repo package wins.
"""

from __future__ import annotations

import sys
from pathlib import Path

_src_root = Path(__file__).resolve().parents[2]
if str(_src_root) not in sys.path:
    sys.path.insert(0, str(_src_root))

import inspect
import json
import shutil
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import streamlit as st
import streamlit.components.v1 as components

from docbuilder.config import (
    default_cover_letter_export_stem,
    default_resume_export_stem,
    resolve_default_batch_docx_template,
    load_config,
    load_env_dotfiles,
    resolve_inputs_dir,
    resolve_outputs_base,
    resolve_path_relative_to_config,
)
from docbuilder.evaluation.rubric import (
    max_formatter_review_iterations,
    max_review_iterations,
)
from docbuilder.evaluation.schemas import (
    ExperienceEntry,
    JDSchema,
    JobRow,
    ResumeBullet,
    ResumeContent,
)
from docbuilder.ingest import fetch_listing_job_text, fetch_url_text, load_job_rows
from docbuilder.ingest.kb_read import (
    KB_SUPPORTED_EXTENSIONS,
    list_kb_text_files,
    read_kb_file_as_text,
    read_kb_plaintext_files,
)
from docbuilder.apply.documents import resolve_apply_document_paths
from docbuilder.apply.runner import run_job_application
from docbuilder.export.resume_docx import resume_content_to_docx_bytes
from docbuilder.storage import resume_paths as _resume_paths

write_final_resume_files = _resume_paths.write_final_resume_files
from docbuilder.storage.cover_letter_paths import (
    default_cover_letter_stem,
    write_final_cover_letter_files,
)
from docbuilder.cover_letter.context import (
    gather_profile_text_for_cover_letter,
    jd_text_for_cover_letter,
)
from docbuilder.export.cover_letter_docx import cover_letter_text_to_docx_bytes


def _safe_sanitize_output_stem(name: str) -> Optional[str]:
    """Match ``resume_paths.sanitize_output_stem``; tolerate stale packages missing that symbol."""

    fn = getattr(_resume_paths, "sanitize_output_stem", None)
    if callable(fn):
        return fn(name)
    import re

    s = (name or "").strip()
    low = s.lower()
    for ext in (".docx", ".json", ".md", ".txt"):
        if low.endswith(ext):
            s = s[: -len(ext)].strip()
            low = s.lower()
            break
    s = re.sub(r'[<>:"/\\|?\x00-\x1f]', "", s)
    s = re.sub(r"\s+", "_", s).strip(" ._")
    if not s:
        return None
    return s[:120]


from docbuilder.llm.gemini_errors import (
    enrich_interrupt_message,
    format_gauntlet_interrupt_log_lines,
    gemini_failure_guidance,
    split_interrupt_detail,
)
from docbuilder.llm.llm_factory import (
    create_llm_adapter,
    resolve_api_key_for_model,
)
from docbuilder.llm.model_catalog import FREE_MODELS, get_model_spec_or_default
from docbuilder.llm.rate_limit import (
    apply_model_rate_limits,
    format_rate_limit_usage_line,
    get_rate_limiter,
    set_rate_limit_wait_listener,
)
from docbuilder.llm.usage_tracker import reset_llm_usage_session, set_llm_usage_listener
from docbuilder.pipeline.doc_beautifier import (
    persist_doc_beautifier_result,
    run_doc_beautifier_phase,
    run_doc_beautifier_phase_template,
)
from docbuilder.pipeline.generation_recovery import (
    clear_generation_resume_files,
    load_pending_doc_beautifier_snapshot,
    persist_gauntlet_draft_and_audit,
    run_pending_doc_beautifier,
    write_gauntlet_failure_note,
    write_pending_doc_beautifier_resume,
)
from docbuilder.pipeline.orchestrator import (
    AuditEntry,
    GauntletCheckpoint,
    GauntletInterruptedError,
    run_gauntlet_with_hooks,
    run_template_gauntlet_with_hooks,
)
from docbuilder.pipeline.fast_quality import (
    run_fast_quality_with_hooks,
    run_template_fast_quality_with_hooks,
)
from docbuilder.pipeline.revision_log import (
    RevisionSection,
    load_revision_log_json,
    revision_log_to_markdown,
    revision_sections_from_json,
)
from docbuilder.template.docx_regions import (
    DocxTemplateRegion,
    apply_region_text_to_docx,
    extract_regions_from_docx,
    regions_to_text_map,
)
from docbuilder.storage.run_workspace import RunWorkspace, ensure_run_workspace, new_run_id
from docbuilder.ui.ui_preferences import (
    default_llm_model_id,
    preferences_path,
    read_ui_preferences,
    save_llm_model_id,
    saved_llm_model_id,
)
from docbuilder.ui.generation_progress import (
    GenerationProgressUI,
    format_batch_job_banner,
    format_model_banner,
    format_rate_limit_wait_step,
    idle_status_from_counters,
    make_batch_jd_load_reporter,
)
from docbuilder.ui.run_recovery import (
    cover_is_finalized,
    find_latest_matching_run,
    first_review_job_index,
    jd_path_for_job,
    persist_jd_json,
    read_run_meta,
    resume_is_finalized,
    spreadsheet_matches_run,
    summarize_run_status,
    write_run_meta,
)

_NUM_ROLE_BLOCKS = 3
_BATCH_JD_FETCH_TIMEOUT_S = 20.0
_BATCH_JD_MAX_APPLY_LINKS = 3


def _configured_resume_save_stem() -> str:
    return default_resume_export_stem() or "Manohar_Karamballi_Engineering_Leader"


def _configured_cover_save_stem() -> str:
    return default_cover_letter_export_stem() or "Manohar_Karamballi_Cover_Letter"


def _ensure_export_stem_defaults_in_session() -> None:
    """Pre-fill finalize stems from docbuilder.json ``export_defaults``."""

    if "final_resume_save_stem" not in st.session_state:
        st.session_state.final_resume_save_stem = _configured_resume_save_stem()
    if "final_cover_letter_save_stem" not in st.session_state:
        st.session_state.final_cover_letter_save_stem = _configured_cover_save_stem()


def _jobs_spreadsheet_path_str() -> Optional[str]:
    raw = st.session_state.get("jobs_spreadsheet_path")
    return str(raw) if raw else None


def _touch_run_meta(
    root: Path,
    jobs: List[JobRow],
    *,
    workflow_mode: Optional[str] = None,
    generation_in_progress: Optional[bool] = None,
    generation_paused_by_user: Optional[bool] = None,
) -> None:
    if not jobs:
        return
    write_run_meta(
        root,
        jobs=jobs,
        spreadsheet_path=_jobs_spreadsheet_path_str(),
        workflow_mode=workflow_mode or st.session_state.get("workflow_mode"),
        generation_in_progress=generation_in_progress,
        generation_paused_by_user=generation_paused_by_user,
    )


def _review_finish_has_draft() -> bool:
    if st.session_state.get("draft") is not None:
        return True
    exp = st.session_state.get("draft_export_document")
    return isinstance(exp, dict) and bool(exp.get("regions"))


def _hydrate_jd_from_disk(root: Path, job_idx: int, jobs: List[JobRow]) -> None:
    if st.session_state.get("jd") is not None:
        return
    batch_mode = _is_batch_finalize_context(root, jobs)
    jd_path = jd_path_for_job(root, job_idx, batch_mode=batch_mode)
    if not jd_path.is_file():
        return
    try:
        st.session_state.jd = JDSchema.model_validate(json.loads(jd_path.read_text(encoding="utf-8")))
    except Exception:  # noqa: BLE001
        st.session_state.pop("jd", None)


def _is_batch_context_for_jobs(root: Path, jobs: List[JobRow]) -> bool:
    return len(jobs) > 1 and (
        _batch_mode_selected(jobs)
        or bool(st.session_state.get("_batch_gen_queue"))
        or _batch_has_any_artifacts(root)
    )

# Main layout (three columns) background — same palette as the React developer UI.
# Use a non-empty token for "cream" so ``st.selectbox`` state stays reliable.
_PANEL_BG_STREAMLIT_DEFAULT = "__cream__"
_PANEL_BG_STREAMLIT_OPTIONS: Tuple[str, ...] = (
    _PANEL_BG_STREAMLIT_DEFAULT,
    "#4ADEED",
    "#F2CC80",
    "#928E11",
    "#690C19",
)
_PANEL_BG_STREAMLIT_LABELS: Dict[str, str] = {
    _PANEL_BG_STREAMLIT_DEFAULT: "Cream (default)",
    "#4ADEED": "Cyan (#4ADEED)",
    "#F2CC80": "Warm sand (#F2CC80)",
    "#928E11": "Olive (#928E11)",
    "#690C19": "Burgundy (#690C19)",
}


def _normalize_panel_bg_sel_for_style(raw: Any) -> str:
    if raw is None or raw == "" or raw == _PANEL_BG_STREAMLIT_DEFAULT:
        return ""
    s = str(raw)
    return s if s in _PANEL_BG_STREAMLIT_OPTIONS else ""


def _streamlit_panel_bg_hex(raw: Any) -> str:
    sel = _normalize_panel_bg_sel_for_style(raw)
    return "#faf9f7" if sel == "" else sel


_PANEL_ANCHOR_HTML = '<span class="docbuilder-panel-anchor" aria-hidden="true"></span>'


def _streamlit_panel_style_block(hex_color: str) -> str:
    """CSS for the three main columns (Streamlit 1.5x flex layout + legacy column testids)."""

    return f"""
<style>
/* Anchors are injected at the top of each main column (see col_job / col_you / col_kb). */
[data-testid="column"]:has(.docbuilder-panel-anchor),
[data-testid="stColumn"]:has(.docbuilder-panel-anchor),
div[data-testid="stVerticalBlockBorderWrapper"]:has(.docbuilder-panel-anchor) {{
    background-color: {hex_color} !important;
    border-radius: 10px;
}}
[data-testid="column"]:has(.docbuilder-panel-anchor) [data-testid="stVerticalBlockBorderWrapper"],
[data-testid="column"]:has(.docbuilder-panel-anchor) [data-testid="stVerticalBlock"],
[data-testid="stColumn"]:has(.docbuilder-panel-anchor) [data-testid="stVerticalBlock"] {{
    background-color: {hex_color} !important;
}}
[data-testid="column"]:has(.docbuilder-panel-anchor) > div,
[data-testid="stColumn"]:has(.docbuilder-panel-anchor) > div {{
    padding-left: 0.35rem;
    padding-right: 0.35rem;
}}
</style>
"""


def _apply_streamlit_panel_colors(hex_color: str) -> None:
    """Apply panel background via global CSS and a small JS pass (Streamlit DOM varies by version)."""

    block = _streamlit_panel_style_block(hex_color)
    _html = getattr(st, "html", None)
    if callable(_html):
        _html(block)
    else:
        st.markdown(block, unsafe_allow_html=True)

    safe = hex_color.replace("\\", "").replace("'", "")
    components.html(
        f"""
        <script>
        (function () {{
            const doc = window.parent.document;
            doc.querySelectorAll(".docbuilder-panel-anchor").forEach(function (anchor) {{
                let el = anchor;
                for (let n = 0; n < 14; n++) {{
                    if (!el) break;
                    const tid = el.getAttribute && el.getAttribute("data-testid");
                    if (tid === "column" || tid === "stColumn") {{
                        el.style.setProperty("background-color", "{safe}", "important");
                        el.style.borderRadius = "10px";
                        el.querySelectorAll(
                            '[data-testid="stVerticalBlockBorderWrapper"], [data-testid="stVerticalBlock"]'
                        ).forEach(function (inner) {{
                            inner.style.setProperty("background-color", "{safe}", "important");
                        }});
                        break;
                    }}
                    el = el.parentElement;
                }}
            }});
        }})();
        </script>
        """,
        height=0,
        width=0,
    )


def _format_batch_wall_duration(seconds: float, job_count: int) -> str:
    if seconds <= 0:
        return ""
    if seconds < 60:
        return f"**{seconds:.1f}s** for **{job_count}** job(s)"
    return f"**{seconds / 60:.1f} min** ({seconds:.0f}s) for **{job_count}** job(s)"


def _start_batch_wall_clock(root: Path) -> float:
    t = time.time()
    st.session_state.batch_wall_start_epoch = t
    return t


def _finalize_batch_wall_clock(root: Path) -> float:
    start = st.session_state.get("batch_wall_start_epoch")
    if start is None:
        bmf = _read_batch_manifest(root)
        if bmf and bmf.get("batch_wall_start_epoch") is not None:
            start = float(bmf["batch_wall_start_epoch"])
    if start is None:
        return 0.0
    elapsed = max(0.0, time.time() - float(start))
    st.session_state.batch_wall_seconds = elapsed
    return elapsed


def _batch_wall_seconds_for_display(root: Path) -> Optional[float]:
    raw = st.session_state.get("batch_wall_seconds")
    if raw is not None:
        return float(raw)
    bmf = _read_batch_manifest(root)
    if bmf and bmf.get("batch_wall_seconds") is not None:
        return float(bmf["batch_wall_seconds"])
    return None


def _append_generate_end_timing(progress_log: List[str], pipeline_t0: float, *, interrupted: bool) -> None:
    tw = time.perf_counter() - pipeline_t0
    label = "Elapsed before interrupt" if interrupted else "End-to-end wall time (this Generate click)"
    progress_log.append(f"**{label}:** **{tw:.1f}s**")


def _invoke_gauntlet(
    jd: JDSchema,
    resume: ResumeContent,
    reviewer: Callable[..., object],
    builder: Callable[..., object],
    *,
    progress: Optional[Callable[[str], None]] = None,
    log_progress: bool = True,
    resume_from: Optional[GauntletCheckpoint] = None,
):
    """Call installed ``run_gauntlet_with_hooks`` with only kwargs it supports (stale pip installs)."""

    sig = inspect.signature(run_gauntlet_with_hooks)
    kw = {}
    if "progress" in sig.parameters:
        kw["progress"] = progress
    if "log_progress" in sig.parameters:
        kw["log_progress"] = log_progress
    if "resume_from" in sig.parameters:
        kw["resume_from"] = resume_from
    return run_gauntlet_with_hooks(jd, resume, reviewer, builder, **kw)


def _invoke_template_gauntlet(
    jd: JDSchema,
    initial_region_texts: Dict[str, str],
    manifest: List[DocxTemplateRegion],
    reviewer: Callable[..., object],
    builder: Callable[..., object],
    *,
    progress: Optional[Callable[[str], None]] = None,
    log_progress: bool = True,
    resume_from: Optional[GauntletCheckpoint] = None,
    template_source_path: Optional[str] = None,
):
    sig = inspect.signature(run_template_gauntlet_with_hooks)
    kw: Dict[str, Any] = {}
    if "progress" in sig.parameters:
        kw["progress"] = progress
    if "log_progress" in sig.parameters:
        kw["log_progress"] = log_progress
    if "resume_from" in sig.parameters:
        kw["resume_from"] = resume_from
    if "template_source_path" in sig.parameters:
        kw["template_source_path"] = template_source_path
    return run_template_gauntlet_with_hooks(
        jd,
        initial_region_texts,
        manifest,
        reviewer,
        builder,
        **kw,
    )


def _checkpoint_matches_docx_template(cp: Optional[GauntletCheckpoint], *, docx_template_mode: bool) -> bool:
    if cp is None:
        return False
    has_tm = cp.template_manifest is not None
    return has_tm == docx_template_mode


def _docx_template_export_dict(
    resume: ResumeContent,
    regions: Dict[str, str],
    *,
    manifest: Optional[List[DocxTemplateRegion]] = None,
    template_path: Optional[str] = None,
) -> dict:
    d: Dict[str, Any] = {
        "mode": "docx_template",
        "resume_placeholder": resume.model_dump(mode="json"),
        "regions": regions,
        "template_source_path": template_path,
    }
    if manifest:
        d["manifest"] = [r.model_dump(mode="json") for r in manifest]
    return d


def _checkpoint_to_json(cp: GauntletCheckpoint) -> dict:
    d = {
        "lane_index": cp.lane_index,
        "attempt_number": cp.attempt_number,
        "phase": cp.phase,
        "resume": cp.resume.model_dump(mode="json"),
        "audit_trail": [
            {
                "lane": a.lane,
                "attempt_number": a.attempt_number,
                "review": a.review.model_dump(mode="json"),
                "lane_passed_rubric": a.lane_passed_rubric,
            }
            for a in cp.audit_trail
        ],
        "pending_review": cp.pending_review.model_dump(mode="json") if cp.pending_review else None,
    }
    if cp.template_region_texts is not None:
        d["template_region_texts"] = cp.template_region_texts
    if cp.template_manifest is not None:
        d["template_manifest"] = [r.model_dump(mode="json") for r in cp.template_manifest]
    if cp.template_source_path is not None:
        d["template_source_path"] = cp.template_source_path
    return d


def _checkpoint_from_json(data: dict) -> GauntletCheckpoint:
    from docbuilder.evaluation.schemas import LaneReviewResult

    tm = None
    if data.get("template_manifest"):
        tm = [DocxTemplateRegion.model_validate(x) for x in data["template_manifest"]]
    return GauntletCheckpoint(
        lane_index=int(data["lane_index"]),
        attempt_number=int(data["attempt_number"]),
        phase=data["phase"],
        resume=ResumeContent.model_validate(data["resume"]),
        audit_trail=[
            AuditEntry(
                lane=item["lane"],
                attempt_number=int(item["attempt_number"]),
                review=LaneReviewResult.model_validate(item["review"]),
                lane_passed_rubric=bool(item["lane_passed_rubric"]),
            )
            for item in data.get("audit_trail", [])
        ],
        pending_review=(
            LaneReviewResult.model_validate(data["pending_review"])
            if data.get("pending_review") is not None
            else None
        ),
        template_region_texts=data.get("template_region_texts"),
        template_manifest=tm,
        template_source_path=data.get("template_source_path"),
    )


def _resolve_docx_path_input(raw: str, *, workspace_root: Path) -> Optional[Path]:
    s = raw.strip().strip('"').strip("'")
    if not s:
        return None
    p = Path(s).expanduser()
    if not p.is_absolute():
        p = (workspace_root / p).resolve()
    else:
        p = p.resolve()
    return p if p.is_file() else None


def _install_docx_template_from_path(src: Path, *, root: Path) -> Tuple[bool, str]:
    if src.suffix.lower() != ".docx":
        return False, "Path must end with **.docx**."
    try:
        head = src.open("rb").read(4)
    except OSError as e:
        return False, f"Cannot read file: {e}"
    if len(head) < 2 or head[:2] != b"PK":
        return False, "Not a valid **.docx** (ZIP-based Office document)."
    dest_dir = root / "uploads" / "template"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / "source.docx"
    shutil.copyfile(src, dest)
    return True, str(dest.resolve())


def _kb_dir(ws_root: Path) -> Path:
    """Per-run fallback when ``inputs_dir`` is not configured."""

    d = ws_root / "uploads" / "kb"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _knowledge_dir(workspace_root: Path) -> Tuple[Path, bool]:
    """
    Directory for knowledge files and whether to scan recursively.

    If ``inputs_dir`` (or ``DOCBUILDER_INPUTS_DIR``) is set, files live there permanently.
    Otherwise use this session's ``uploads/kb`` (non-recursive).
    """

    inp = resolve_inputs_dir()
    if inp is not None:
        inp.mkdir(parents=True, exist_ok=True)
        return inp, True
    return _kb_dir(workspace_root), False


def _audit_to_rows(audit) -> List[dict]:  # type: ignore[no-untyped-def]
    rows = []
    for e in audit:
        rows.append(
            {
                "lane": e.lane,
                "attempt": e.attempt_number,
                "passed": e.lane_passed_rubric,
                "findings_count": len(e.review.findings),
            }
        )
    return rows


def _audit_rows_from_saved_json(path: Path) -> List[dict]:
    """Rebuild gauntlet audit table rows from ``audit.json`` after DocBeautifier-only resume."""

    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    rows: List[dict] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        rev = item.get("review") if isinstance(item.get("review"), dict) else {}
        findings = rev.get("findings") if isinstance(rev.get("findings"), list) else []
        rows.append(
            {
                "lane": item.get("lane"),
                "attempt": item.get("attempt_number"),
                "passed": item.get("lane_passed_rubric"),
                "findings_count": len(findings),
            }
        )
    return rows


def _audit_findings_from_saved_json(path: Path) -> List[dict]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    rows: List[dict] = []
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict):
            continue
        lane = item.get("lane")
        attempt = item.get("attempt_number")
        rev = item.get("review") if isinstance(item.get("review"), dict) else {}
        findings = rev.get("findings") if isinstance(rev.get("findings"), list) else []
        if not findings:
            rows.append(
                {
                    "lane": lane,
                    "attempt": attempt,
                    "severity": "PASS",
                    "code": "NO_FINDINGS",
                    "message": "No findings reported for this review.",
                }
            )
            continue
        for f in findings:
            if not isinstance(f, dict):
                continue
            rows.append(
                {
                    "lane": lane,
                    "attempt": attempt,
                    "severity": f.get("severity"),
                    "code": f.get("code"),
                    "message": f.get("message"),
                    "section": f.get("section"),
                    "bullet_index": f.get("bullet_index"),
                }
            )
    return rows


def _revision_log_sections_for_ui(root: Path) -> List[RevisionSection]:
    raw = st.session_state.get("revision_log")
    if raw:
        return revision_sections_from_json(raw)
    return load_revision_log_json(_generation_output_dir_for_ui(root) / "revision_log.json")


def _set_revision_log_from_outcome(outcome: Any) -> None:
    st.session_state.revision_log = getattr(outcome, "revision_log", None) or []


def _render_revision_log_sections(root: Path) -> None:
    sections = _revision_log_sections_for_ui(root)
    if not sections:
        st.caption("No per-step revision log was recorded for this draft.")
        return
    for sec in sections:
        with st.expander(sec.title, expanded=False):
            for note in sec.notes:
                st.caption(note)
            if sec.findings:
                st.markdown("**Reviewer findings**")
                for row in sec.findings:
                    sev = row.get("severity") or "?"
                    code = row.get("code") or "finding"
                    msg = row.get("message") or ""
                    lane = row.get("lane") or ""
                    attempt = row.get("attempt")
                    line = f"**[{sev}]** `{code}` — {msg}"
                    meta = f"{lane}" + (f" · attempt {attempt}" if attempt is not None else "")
                    st.markdown(f"- {line}  \n  _{meta}_")
            if sec.changes:
                st.markdown("**Content changes**")
                for ch in sec.changes:
                    with st.expander(f"Region `{ch.region_id}`", expanded=False):
                        st.markdown("**Before**")
                        st.text(ch.before or "(empty)")
                        st.markdown("**After**")
                        st.text(ch.after or "(empty)")
            if not sec.findings and not sec.changes and not sec.notes:
                st.caption("No findings or text changes for this step.")


def _resume_change_log_markdown(
    root: Path,
    jobs: List[JobRow],
    job_idx: int,
    *,
    final_json: Optional[str] = None,
    final_docx: Optional[str] = None,
) -> str:
    row = jobs[job_idx] if jobs and 0 <= job_idx < len(jobs) else None
    out_dir = _generation_output_dir_for_ui(root)
    lines: List[str] = ["# Resume Change Log", ""]
    if row:
        lines.extend([f"- Company: {row.company_name}", f"- Role: {row.role_name}", f"- Job URL: {row.job_url}"])
    lines.append(f"- Draft folder: `{out_dir}`")
    if final_json:
        lines.append(f"- Final JSON: `{final_json}`")
    if final_docx:
        lines.append(f"- Final Word: `{final_docx}`")
    lines.append("")

    if st.session_state.get("draft_export_document"):
        lines.extend(["## Mode", "- DOCX template mode", ""])
    else:
        lines.extend(["## Mode", "- Classic resume mode", ""])

    jd_now = st.session_state.get("jd")
    if jd_now is not None:
        try:
            must = list(getattr(jd_now, "must_have", []) or [])
            nice = list(getattr(jd_now, "nice_to_have", []) or [])
        except Exception:  # noqa: BLE001
            must = []
            nice = []
        lines.append("## JD Targeting Inputs")
        if must:
            lines.append("Must-have requirements considered:")
            lines.extend(f"- {x}" for x in must[:12])
        if nice:
            lines.append("Nice-to-have requirements considered:")
            lines.extend(f"- {x}" for x in nice[:8])
        if not must and not nice:
            lines.append("- No structured JD requirements were available in session.")
        lines.append("")

    audit_path = out_dir / "audit.json"
    audit_findings = _audit_findings_from_saved_json(audit_path)
    lines.append("## Reviewer Findings And Actions")
    if audit_findings:
        for row_f in audit_findings:
            lane = row_f.get("lane") or "lane"
            severity = row_f.get("severity") or "?"
            code = row_f.get("code") or "finding"
            msg = row_f.get("message") or ""
            attempt = row_f.get("attempt")
            prefix = f"- [{severity}] {lane}"
            if attempt is not None:
                prefix += f" attempt {attempt}"
            prefix += f" - {code}: {msg}"
            lines.append(prefix)
    else:
        lines.append("- No audit findings file was available for this draft.")
    lines.append("")

    bf = st.session_state.get("doc_beautifier_summary") or {}
    lines.append("## Formatter / Beautifier Changes")
    if isinstance(bf, dict):
        if bf.get("skipped_reason"):
            lines.append(f"- Skipped: {bf.get('skipped_reason')}")
        planned = bf.get("planned_changes") or []
        if isinstance(planned, list) and planned:
            for ch in planned:
                if not isinstance(ch, dict):
                    continue
                item = str(ch.get("checklist_item") or "").strip()
                summary = str(ch.get("summary") or "").strip()
                detail = str(ch.get("detail") or "").strip()
                if summary:
                    prefix = f"- Checklist {item}: " if item else "- "
                    lines.append(prefix + summary + (f" ({detail})" if detail else ""))
        elif not bf.get("skipped_reason"):
            lines.append("- No formatter/beautifier changes were reported.")
    else:
        lines.append("- No formatter/beautifier summary available.")
    lines.append("")

    feedback_history = st.session_state.get("template_feedback_history") or []
    lines.append("## User Feedback Applied")
    if feedback_history:
        lines.extend(f"- {str(x).strip()}" for x in feedback_history if str(x).strip())
    else:
        lines.append("- No template feedback history recorded.")
    lines.append("")

    rev_sections = _revision_log_sections_for_ui(root)
    if rev_sections:
        lines.append(revision_log_to_markdown(rev_sections).strip())
        lines.append("")

    glog = st.session_state.get("gauntlet_progress_log") or []
    lines.append("## Pipeline Log")
    if glog:
        lines.extend(f"- {line}" for line in glog)
    else:
        lines.append("- No pipeline log available.")
    lines.append("")
    return "\n".join(lines)


def _write_resume_change_log(
    root: Path,
    jobs: List[JobRow],
    job_idx: int,
    *,
    final_json: Optional[str] = None,
    final_docx: Optional[str] = None,
    extra_destinations: Optional[List[Path]] = None,
) -> Path:
    out_dir = _generation_output_dir_for_ui(root)
    out_dir.mkdir(parents=True, exist_ok=True)
    body = _resume_change_log_markdown(root, jobs, job_idx, final_json=final_json, final_docx=final_docx)
    path = out_dir / "change_log.md"
    path.write_text(body, encoding="utf-8")
    for dest in extra_destinations or []:
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(body, encoding="utf-8")
        except OSError:
            pass
    return path


def _file_uri(path: Path) -> str:
    try:
        return path.resolve().as_uri()
    except Exception:  # noqa: BLE001
        return str(path)


def _docx_preview_markdown(path: Path, *, max_paragraphs: int = 120) -> str:
    if not path.is_file():
        return "_Word preview is not available yet._"
    try:
        from docx import Document
    except ImportError:
        return "_Install python-docx to preview Word files._"
    try:
        doc = Document(str(path))
    except Exception as e:  # noqa: BLE001
        return f"_Could not read Word preview: {e}_"
    lines: List[str] = []
    count = 0
    for p in doc.paragraphs:
        text = (p.text or "").strip()
        if not text:
            continue
        style = ""
        try:
            style = p.style.name if p.style is not None else ""
        except (AttributeError, ValueError):
            style = ""
        if style.startswith("Heading"):
            hashes = "###" if "1" in style else "####"
            lines.append(f"{hashes} {text}")
        elif "List" in style or "Bullet" in style:
            lines.append(f"- {text}")
        else:
            lines.append(text)
        count += 1
        if count >= max_paragraphs:
            lines.append("\n_[Preview truncated]_")
            break
    for table in doc.tables[:5]:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                lines.append(" | ".join(cells))
    return "\n\n".join(lines or ["_Word file is empty or has no readable text._"])


def _ensure_current_draft_docx(root: Path, draft: ResumeContent) -> Optional[Path]:
    out = _generation_output_dir_for_ui(root)
    out.mkdir(parents=True, exist_ok=True)
    p = out / "draft_resume.docx"
    if p.is_file():
        return p
    tpl = st.session_state.get("template_docx_path")
    regions = st.session_state.get("template_region_texts")
    manifest_raw = (st.session_state.get("draft_export_document") or {}).get("manifest") or []
    if tpl and Path(str(tpl)).is_file() and regions:
        try:
            manifest = [DocxTemplateRegion.model_validate(x) for x in manifest_raw]
            apply_region_text_to_docx(
                Path(str(tpl)),
                regions,
                p,
                bullet_region_ids={r.id for r in manifest if r.bullet_region},
            )
            return p
        except Exception:  # noqa: BLE001
            return None
    try:
        p.write_bytes(resume_content_to_docx_bytes(draft))
        return p
    except Exception:  # noqa: BLE001
        return None


def _resolve_draft_docx_for_preview(root: Path) -> Optional[Path]:
    """Return draft resume DOCX on disk, building from template regions when needed."""
    out = _generation_output_dir_for_ui(root)
    out.mkdir(parents=True, exist_ok=True)
    p = out / "draft_resume.docx"
    if p.is_file():
        return p
    draft = st.session_state.get("draft")
    if draft is not None:
        return _ensure_current_draft_docx(root, draft)
    tpl = st.session_state.get("template_docx_path")
    regions = st.session_state.get("template_region_texts")
    manifest_raw = (st.session_state.get("draft_export_document") or {}).get("manifest") or []
    if tpl and Path(str(tpl)).is_file() and regions:
        try:
            manifest = [DocxTemplateRegion.model_validate(x) for x in manifest_raw]
            apply_region_text_to_docx(
                Path(str(tpl)),
                regions,
                p,
                bullet_region_ids={r.id for r in manifest if r.bullet_region},
            )
            return p
        except Exception:  # noqa: BLE001
            return None
    return None


def _resolve_cover_docx_for_preview(root: Path, cover_text: Optional[str]) -> Optional[Path]:
    preview_docx = _generation_output_dir_for_ui(root) / "draft_cover_letter.docx"
    if preview_docx.is_file():
        return preview_docx
    if cover_text:
        _persist_cover_draft(root, cover_text)
        if preview_docx.is_file():
            return preview_docx
    return None


def _review_preview_state_key(kind: str, job_idx: int, jobs: List[JobRow]) -> str:
    rid = str(st.session_state.run_id)[:8]
    if len(jobs) > 1:
        return f"review_show_{kind}_word_{job_idx}_{rid}"
    return f"review_show_{kind}_word_{rid}"


def _render_review_word_preview_button(
    root: Path,
    jobs: List[JobRow],
    job_idx: int,
    *,
    kind: str,
    button_key_suffix: str,
) -> None:
    """Toggle Word preview visibility for resume or cover letter in Review & finalize."""
    state_key = _review_preview_state_key(kind, job_idx, jobs)
    btn_key = f"btn_preview_{kind}_{job_idx}_{button_key_suffix}_{str(st.session_state.run_id)[:8]}"
    label = "Preview resume (Word)" if kind == "resume" else "Preview cover letter (Word)"
    if st.button(label, use_container_width=True, key=btn_key):
        st.session_state[state_key] = not st.session_state.get(state_key, False)
        st.rerun()


def _render_review_word_preview_panels_if_open(
    root: Path,
    jobs: List[JobRow],
    job_idx: int,
) -> None:
    show_resume = st.session_state.get(_review_preview_state_key("resume", job_idx, jobs))
    show_cover = st.session_state.get(_review_preview_state_key("cover", job_idx, jobs))
    if not show_resume and not show_cover:
        return
    st.divider()
    st.caption("Word previews")
    if show_resume:
        _render_review_word_preview_panel(root, jobs, job_idx, kind="resume")
    if show_cover:
        _render_review_word_preview_panel(root, jobs, job_idx, kind="cover")


def _render_review_word_preview_panel(
    root: Path,
    jobs: List[JobRow],
    job_idx: int,
    *,
    kind: str,
) -> None:
    if kind == "resume":
        docx = _resolve_draft_docx_for_preview(root)
        max_paragraphs = 120
        download_label = "Download current draft Word file"
        file_name = f"draft-resume-{st.session_state.run_id[:8]}-{job_idx}.docx"
    else:
        docx = _resolve_cover_docx_for_preview(root, st.session_state.get("cover_letter_text"))
        max_paragraphs = 40
        download_label = "Download current draft cover letter"
        file_name = f"draft-cover-{st.session_state.run_id[:8]}-{job_idx}.docx"
    if docx and docx.is_file():
        st.caption(f"Previewing `{docx.name}`")
        st.markdown(_docx_preview_markdown(docx, max_paragraphs=max_paragraphs))
        st.download_button(
            label=download_label,
            data=docx.read_bytes(),
            file_name=file_name,
            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            use_container_width=True,
            key=f"dl_preview_{kind}_{job_idx}_{str(st.session_state.run_id)[:8]}",
        )
    else:
        st.caption("Word preview is not available yet. Generate or edit the document first.")


def _system_feedback_lines() -> List[str]:
    """
    Build compact, auto-updated guidance from prior agent outputs.

    This is injected into subsequent Generate runs so users don't need to
    manually copy audit/beautifier notes.
    """

    lines: List[str] = []
    audit_rows = st.session_state.get("audit_summary") or []
    if isinstance(audit_rows, list) and audit_rows:
        weak = [r for r in audit_rows if isinstance(r, dict) and not bool(r.get("passed"))]
        if weak:
            for row in weak[:6]:
                lane = str(row.get("lane") or "lane")
                fc = int(row.get("findings_count") or 0)
                lines.append(f"Gauntlet: improve {lane} concerns (recent findings: {fc}).")

    bf = st.session_state.get("doc_beautifier_summary") or {}
    if isinstance(bf, dict):
        planned = bf.get("planned_changes") or []
        if isinstance(planned, list) and planned:
            for ch in planned[:8]:
                if not isinstance(ch, dict):
                    continue
                ci = str(ch.get("checklist_item") or "").strip()
                sm = str(ch.get("summary") or "").strip()
                if sm:
                    prefix = f"Checklist {ci}: " if ci else ""
                    lines.append(prefix + sm)
    # Keep it bounded and deterministic.
    deduped: List[str] = []
    seen = set()
    for ln in lines:
        key = ln.strip()
        if key and key not in seen:
            seen.add(key)
            deduped.append(key)
    return deduped[:10]


def _jd_markdown(jd: JDSchema) -> str:
    parts = []
    title = jd.title_guess or "This role"
    parts.append(f"### {title}")
    if jd.seniority_guess or jd.emphasis:
        meta = " · ".join(x for x in [jd.seniority_guess, jd.emphasis] if x)
        if meta:
            parts.append(f"*{meta}*")
    if jd.must_have:
        parts.append("**Must have**")
        parts.extend(f"- {x}" for x in jd.must_have)
    if jd.nice_to_have:
        parts.append("**Nice to have**")
        parts.extend(f"- {x}" for x in jd.nice_to_have)
    return "\n\n".join(parts)


def _resume_markdown(r: ResumeContent) -> str:
    parts = []
    if r.summary:
        parts.append("### Summary")
        parts.append(r.summary)
    if r.skills:
        parts.append("### Skills")
        parts.append(", ".join(r.skills))
    if r.experience:
        parts.append("### Experience")
        for ex in r.experience:
            parts.append(f"**{ex.title}** — *{ex.company}*")
            for b in ex.bullets:
                parts.append(f"- {b.text}")
            parts.append("")
    return "\n\n".join(parts).strip()


def _gather_roles_from_session() -> Optional[List[ExperienceEntry]]:
    entries: List[ExperienceEntry] = []
    for i in range(_NUM_ROLE_BLOCKS):
        t = st.session_state.get(f"exp_{i}_title", "").strip()
        c = st.session_state.get(f"exp_{i}_company", "").strip()
        btxt = st.session_state.get(f"exp_{i}_bullets", "").strip()
        if not t and not c and not btxt:
            continue
        if not t or not c:
            return None
        lines = [ln.strip() for ln in btxt.splitlines() if ln.strip()]
        if not lines:
            lines = ["Add a concrete achievement or responsibility."]
        entries.append(
            ExperienceEntry(
                title=t,
                company=c,
                bullets=[ResumeBullet(text=x, metrics=[]) for x in lines],
            )
        )
    if not entries:
        return None
    return entries


def _selected_model_spec():
    valid_ids = {m.id for m in FREE_MODELS}
    model_id = str(st.session_state.get("llm_model_select") or default_llm_model_id())
    if model_id not in valid_ids:
        model_id = default_llm_model_id()
    return get_model_spec_or_default(model_id)


def _sync_llm_model_from_prefs() -> None:
    """Load saved model from disk; skip overwrite on the rerun right after a dropdown change."""

    saved = default_llm_model_id()
    if st.session_state.pop("_llm_user_picked", False):
        apply_model_rate_limits(get_model_spec_or_default(saved))
        return
    st.session_state.llm_model_select = saved
    apply_model_rate_limits(get_model_spec_or_default(saved))


def _persist_llm_model_selection() -> None:
    model_id = str(st.session_state.get("llm_model_select") or default_llm_model_id())
    spec = get_model_spec_or_default(model_id)
    save_llm_model_id(spec.id)
    apply_model_rate_limits(spec)
    st.session_state.llm_model_select = spec.id


def _on_llm_model_select_changed() -> None:
    st.session_state._llm_user_picked = True
    _persist_llm_model_selection()


def _active_llm_status_line() -> str:
    spec = _selected_model_spec()
    provider = "Groq" if spec.provider == "groq" else "Gemini"
    return f"**{spec.label}** ({provider} · {spec.model_id}) · {spec.limits_summary()}"


def _rate_limit_usage_snapshot_for_active_model() -> dict[str, int | str | bool | float]:
    spec = _selected_model_spec()
    apply_model_rate_limits(spec)
    return get_rate_limiter().usage_snapshot()


def _rate_limit_preflight_markdown() -> str:
    """RPM / RPD / TPM consumed for the selected model (shown before batch start or resume)."""

    spec = _selected_model_spec()
    snap = _rate_limit_usage_snapshot_for_active_model()
    provider = "Groq" if spec.provider == "groq" else "Gemini"
    return (
        f"**Before batch — {spec.label}** ({provider}) · "
        f"{format_rate_limit_usage_line(snap)}"
    )


def _render_rate_limit_preflight(*, prominent: bool = False) -> None:
    md = _rate_limit_preflight_markdown()
    if prominent:
        st.info(md)
    else:
        st.caption(md)


def _provider_api_label() -> str:
    return "Groq API" if _selected_model_spec().provider == "groq" else "Google API"


def _api_error_detail_line(cause: Exception | None) -> str:
    detail = ""
    if cause is not None:
        detail = str(getattr(cause, "google_detail", "") or "").strip() or str(cause).strip()
    if not detail:
        return ""
    return f"\n\n**{_provider_api_label()}:** {detail}"


def _resolve_key() -> Optional[str]:
    spec = _selected_model_spec()
    return resolve_api_key_for_model(
        spec,
        gemini_key=str(st.session_state.get("gemini_key_input") or ""),
        groq_key=str(st.session_state.get("groq_key_input") or ""),
    )


def _create_llm_adapter(api_key: str):
    spec = _selected_model_spec()
    return create_llm_adapter(spec=spec, api_key=api_key)


def _generation_output_dir_for_ui(root: Path) -> Path:
    """Default ``root/output``; during batch generation/review, per-job dir under ``batch_jobs/<index>/output``."""

    raw = st.session_state.get("_generation_output_dir")
    if raw is None:
        return root.joinpath("output")
    return Path(raw) if not isinstance(raw, Path) else raw


def _batch_manifest_path(root: Path) -> Path:
    return root / "batch_jobs" / "manifest.json"


def _write_batch_manifest(
    root: Path,
    *,
    total: int,
    completed_through: int,
    failed_at: Optional[int],
    last_error: Optional[str],
    pending_indices: Optional[List[int]] = None,
    batch_wall_start_epoch: Optional[float] = None,
    batch_wall_seconds: Optional[float] = None,
    jd_fetch_failures: Optional[List[dict]] = None,
) -> None:
    d = root / "batch_jobs"
    d.mkdir(parents=True, exist_ok=True)
    existing = _read_batch_manifest(root) or {}
    payload: Dict[str, Any] = {
        "version": 1,
        "total_jobs": total,
        "completed_through": completed_through,
        "failed_at": failed_at,
        "last_error": last_error,
        "template_docx_path": st.session_state.get("template_docx_path"),
    }
    if pending_indices is not None:
        payload["pending_indices"] = pending_indices
    if jd_fetch_failures is not None:
        payload["jd_fetch_failures"] = jd_fetch_failures
    elif isinstance(existing.get("jd_fetch_failures"), list):
        payload["jd_fetch_failures"] = existing["jd_fetch_failures"]
    start_epoch = batch_wall_start_epoch
    if start_epoch is None and existing.get("batch_wall_start_epoch") is not None:
        start_epoch = float(existing["batch_wall_start_epoch"])
    if start_epoch is not None:
        payload["batch_wall_start_epoch"] = start_epoch
    if batch_wall_seconds is not None:
        payload["batch_wall_seconds"] = batch_wall_seconds
    elif existing.get("batch_wall_seconds") is not None:
        payload["batch_wall_seconds"] = existing["batch_wall_seconds"]
    _batch_manifest_path(root).write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _read_batch_manifest(root: Path) -> Optional[dict]:
    p = _batch_manifest_path(root)
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _manifest_jd_fetch_failures(root: Path) -> List[dict]:
    bmf = _read_batch_manifest(root)
    if not bmf:
        return []
    raw = bmf.get("jd_fetch_failures")
    if not isinstance(raw, list):
        return []
    return [x for x in raw if isinstance(x, dict)]


def _append_manifest_jd_fetch_failure(
    root: Path,
    job_index: int,
    jobs: List[JobRow],
    reason: str,
) -> None:
    row = jobs[job_index]
    entry = {
        "index": job_index,
        "company_name": row.company_name,
        "role_name": row.role_name,
        "job_url": row.job_url,
        "reason": reason,
    }
    failures = [f for f in _manifest_jd_fetch_failures(root) if int(f.get("index", -1)) != job_index]
    failures.append(entry)
    bmf = _read_batch_manifest(root) or {}
    _write_batch_manifest(
        root,
        total=int(bmf.get("total_jobs") or len(jobs)),
        completed_through=int(bmf.get("completed_through", job_index - 1)),
        failed_at=bmf.get("failed_at"),
        last_error=bmf.get("last_error"),
        pending_indices=bmf.get("pending_indices") if isinstance(bmf.get("pending_indices"), list) else None,
        jd_fetch_failures=failures,
    )


def _render_batch_jd_fetch_failure_banner(root: Path, jobs: List[JobRow]) -> None:
    failures = _manifest_jd_fetch_failures(root)
    if not failures:
        return
    lines = []
    for f in failures:
        idx = int(f.get("index", -1))
        label = f"{f.get('company_name', jobs[idx].company_name if 0 <= idx < len(jobs) else '?')} — {f.get('role_name', '')}"
        lines.append(f"- **{label.strip()}**: {f.get('reason', 'Unknown error')}")
    st.warning(
        f"**{len(failures)} listing(s) could not load job descriptions** (skipped during batch):\n"
        + "\n".join(lines)
    )


def _mark_batch_job_jd_skipped(root: Path, job_index: int, reason: str) -> None:
    base = root / "batch_jobs" / str(job_index)
    base.mkdir(parents=True, exist_ok=True)
    if (base / "jd.json").is_file():
        return
    (base / "jd_fetch_failure.json").write_text(
        json.dumps({"reason": reason}, indent=2),
        encoding="utf-8",
    )


def _batch_job_jd_marked_skipped(root: Path, job_index: int) -> bool:
    """True only when a skip marker exists and there is no saved ``jd.json``."""

    base = root / "batch_jobs" / str(job_index)
    if not (base / "jd_fetch_failure.json").is_file():
        return False
    return not (base / "jd.json").is_file()


def _clear_batch_job_jd_skip_marker(root: Path, job_index: int) -> None:
    skip = root / "batch_jobs" / str(job_index) / "jd_fetch_failure.json"
    if skip.is_file():
        skip.unlink()


def _enter_batch_review_phase(root: Path, jobs: List[JobRow]) -> None:
    batch_elapsed = _finalize_batch_wall_clock(root)
    bmf = _read_batch_manifest(root) or {}
    _write_batch_manifest(
        root,
        total=len(jobs),
        completed_through=len(jobs) - 1,
        failed_at=None,
        last_error=None,
        pending_indices=[],
        batch_wall_seconds=batch_elapsed if batch_elapsed and batch_elapsed > 0 else None,
        jd_fetch_failures=_manifest_jd_fetch_failures(root),
    )
    st.session_state._batch_gen_queue = None
    st.session_state.pop("_trigger_batch_single_generate", None)
    _clear_batch_review_export_banners()


def _try_prime_batch_job(
    root: Path,
    job_index: int,
    jobs: List[JobRow],
    key: str,
    *,
    on_progress: Optional[Callable[[str], None]] = None,
    fetch_timeout: float = _BATCH_JD_FETCH_TIMEOUT_S,
    max_apply_links: int = _BATCH_JD_MAX_APPLY_LINKS,
) -> Optional[str]:
    """Load JD for one batch job. Returns a one-line reason on failure, None on success."""

    def _progress(msg: str) -> None:
        if on_progress is not None:
            on_progress(msg)

    row = jobs[job_index]
    base = root / "batch_jobs" / str(job_index)
    base.mkdir(parents=True, exist_ok=True)
    out_dir = base / "output"
    out_dir.mkdir(parents=True, exist_ok=True)
    st.session_state._generation_output_dir = str(out_dir.resolve())
    st.session_state.job_idx = job_index
    jd_path = base / "jd.json"
    if jd_path.is_file():
        _progress(f"Using saved requirements for **{row.company_name}** — _{row.role_name}_")
        st.session_state.jd = JDSchema.model_validate(json.loads(jd_path.read_text(encoding="utf-8")))
        return None
    _progress(
        f"Fetching posting for **{row.company_name}** — _{row.role_name}_ "
        f"(up to {int(fetch_timeout)}s)…"
    )
    fetch = fetch_listing_job_text(
        row.job_url,
        timeout=fetch_timeout,
        max_apply_links=max_apply_links,
    )
    if not fetch.ok or not fetch.text.strip():
        reason = fetch.reason or "Could not load job posting from listing URL"
        _mark_batch_job_jd_skipped(root, job_index, reason)
        return reason
    _progress("Extracting job requirements with LLM…")
    adapter = _create_llm_adapter(key)
    try:
        jd = adapter.extract_jd_from_text(fetch.text)
    except Exception as exc:  # noqa: BLE001
        reason = f"Could not extract requirements from posting: {exc}"
        _mark_batch_job_jd_skipped(root, job_index, reason)
        return reason
    jd_path.write_text(jd.model_dump_json(indent=2), encoding="utf-8")
    _clear_batch_job_jd_skip_marker(root, job_index)
    st.session_state.jd = jd
    return None


def _prime_batch_from_queue_head(
    root: Path,
    jobs: List[JobRow],
    key: str,
    *,
    on_progress: Optional[Callable[[str], None]] = None,
    fetch_timeout: float = _BATCH_JD_FETCH_TIMEOUT_S,
    max_apply_links: int = _BATCH_JD_MAX_APPLY_LINKS,
) -> bool:
    """
    Prime the first batch queue job that can load a JD; skip failures and continue.

    Returns True if the queue head is ready to generate, False if the queue is empty
    (batch review should start).
    """

    q = [int(x) for x in (st.session_state.get("_batch_gen_queue") or [])]
    while q:
        head = q[0]
        st.session_state._batch_gen_queue = q
        err = _try_prime_batch_job(
            root,
            head,
            jobs,
            key,
            on_progress=on_progress,
            fetch_timeout=fetch_timeout,
            max_apply_links=max_apply_links,
        )
        if err is None:
            return True
        if on_progress is not None:
            on_progress(f"Could not load job **{head + 1}** ({err}) — trying next listing…")
        _append_manifest_jd_fetch_failure(root, head, jobs, err)
        q = q[1:]
    _enter_batch_review_phase(root, jobs)
    return False


def _batch_resume_pending_list(manifest: Optional[dict], total: int) -> List[int]:
    if not manifest or total <= 0:
        return []
    raw = manifest.get("pending_indices")
    if isinstance(raw, list) and raw:
        return [int(x) for x in raw]
    fa = manifest.get("failed_at")
    if fa is not None:
        return list(range(int(fa), total))
    ct = manifest.get("completed_through")
    if ct is not None and int(ct) + 1 < total:
        return list(range(int(ct) + 1, total))
    return []


def _handle_batch_prime_failure(root: Path, jobs: List[JobRow], *, last_error: str) -> None:
    """Record batch failure and surface it without crashing the Streamlit app."""

    _batch_fail_inflight(root, jobs, last_error=last_error)
    st.session_state.pop("_trigger_batch_single_generate", None)
    st.error(last_error)


def _batch_queue_head_index() -> Optional[int]:
    q = st.session_state.get("_batch_gen_queue")
    if not q:
        return None
    return int(q[0])


def _on_batch_job_generation_complete(
    root: Path,
    jobs: List[JobRow],
    key: str,
    completed_index: int,
    *,
    on_progress: Optional[Callable[[str], None]] = None,
) -> None:
    q = st.session_state.get("_batch_gen_queue")
    if not q:
        return
    q_ints = [int(x) for x in q]
    ci = int(completed_index)
    if ci in q_ints:
        rest = q_ints[q_ints.index(ci) + 1 :]
    else:
        # Stale duplicate callback — queue already advanced; re-arm auto-continue if needed.
        if not q_ints:
            return
        if st.session_state.get("_trigger_batch_single_generate"):
            return
        if _prime_batch_from_queue_head(root, jobs, key, on_progress=on_progress):
            st.session_state["_trigger_batch_single_generate"] = True
        return
    total = len(jobs)
    batch_elapsed: Optional[float] = None
    if not rest:
        batch_elapsed = _finalize_batch_wall_clock(root)
    _write_batch_manifest(
        root,
        total=total,
        completed_through=completed_index,
        failed_at=None,
        last_error=None,
        pending_indices=rest if rest else [],
        batch_wall_seconds=batch_elapsed if batch_elapsed and batch_elapsed > 0 else None,
    )
    if not rest:
        st.session_state._batch_gen_queue = None
        st.session_state.pop("_trigger_batch_single_generate", None)
        st.session_state.pop("_batch_pending_on_disk", None)
        _clear_batch_review_export_banners()
        _touch_run_meta(root, jobs, generation_in_progress=False, generation_paused_by_user=False)
    else:
        st.session_state._batch_gen_queue = rest
        if _prime_batch_from_queue_head(root, jobs, key, on_progress=on_progress):
            st.session_state["_trigger_batch_single_generate"] = True


def _sync_batch_generation_job(root: Path, jobs: List[JobRow], key: str) -> None:
    """
    During batch auto-generation, keep ``job_idx``, ``jd``, and output dir aligned with the
    queue head. The job picker widget can retain a stale index and clear ``jd`` otherwise.
    """

    q = st.session_state.get("_batch_gen_queue")
    if not q:
        return
    head = int(q[0])
    if st.session_state.job_idx != head:
        _prime_batch_from_queue_head(root, jobs, key)
        return
    if st.session_state.get("jd") is None:
        _prime_batch_from_queue_head(root, jobs, key)


def _recover_stuck_batch_generation(root: Path, jobs: List[JobRow], key: str) -> None:
    """
    Reconcile batch queue vs disk and re-arm ``_trigger_batch_single_generate`` when needed.

    Does not call ``st.rerun()`` — the caller runs generation on the same script pass.
    """

    q = st.session_state.get("_batch_gen_queue")
    if not q or st.session_state.get("_trigger_batch_single_generate"):
        return

    q_ints = [int(x) for x in q]
    head = q_ints[0]

    # Queue head already has a final draft — advance to the next job.
    if (root / "batch_jobs" / str(head) / "output" / "draft_resume.json").is_file():
        _on_batch_job_generation_complete(root, jobs, key, head)
        return

    bmf = _read_batch_manifest(root) or {}
    try:
        completed_through = int(bmf.get("completed_through", -1))
    except (TypeError, ValueError):
        completed_through = -1

    # Manifest says job N is done; queue head is N+1 but generation never started.
    if completed_through >= 0 and head == completed_through + 1:
        if (root / "batch_jobs" / str(completed_through) / "output" / "draft_resume.json").is_file():
            if _prime_batch_from_queue_head(root, jobs, key):
                st.session_state["_trigger_batch_single_generate"] = True
            return

    # Queue is active but the auto-generate trigger was dropped (e.g. interrupted rerun).
    if _batch_job_jd_marked_skipped(root, head):
        st.session_state["_trigger_batch_single_generate"] = True
        return
    if st.session_state.get("jd") is not None:
        st.session_state["_trigger_batch_single_generate"] = True
        return
    if _prime_batch_from_queue_head(root, jobs, key):
        st.session_state["_trigger_batch_single_generate"] = True


def _batch_queue_head_needs_generation(root: Path) -> bool:
    q = st.session_state.get("_batch_gen_queue")
    if not q:
        return False
    head = int(q[0])
    return not (root / "batch_jobs" / str(head) / "output" / "draft_resume.json").is_file()


def _render_batch_stalled_warning_if_needed(root: Path) -> None:
    """Show batch stall hint only after generation had a chance to arm triggers (avoids false alarms)."""

    bq_job = st.session_state.get("_batch_gen_queue")
    if not bq_job:
        return
    if _generation_triggers_armed():
        return
    if not _batch_queue_head_needs_generation(root):
        return
    bmf = _read_batch_manifest(root) or {}
    err = bmf.get("last_error")
    st.warning(
        "Batch is queued but generation did not start on the last pass. "
        "Open **Batch actions** → **Resume batch**, or fix the issue below and retry."
        + (f"\n\nLast recorded error: `{err}`" if err else "")
    )


def _arm_batch_auto_trigger_if_needed(root: Path) -> None:
    """Ensure the batch queue head has a pending generate trigger."""

    if st.session_state.get("_trigger_batch_single_generate"):
        return
    if _batch_queue_head_needs_generation(root):
        st.session_state["_trigger_batch_single_generate"] = True


def _maybe_start_batch_on_workflow_switch(root: Path, jobs: List[JobRow], key: str) -> None:
    """Handle transition to batch workflow before the draft UI renders."""

    if len(jobs) <= 1:
        return
    prev = st.session_state.get("_prev_workflow_mode", "one_by_one")
    current = st.session_state.get("workflow_mode", "one_by_one")
    if prev == "batch" and current == "batch":
        return
    if current == "batch":
        st.session_state._prev_workflow_mode = "batch"
        _on_batch_workflow_selected(root, jobs, key)
    else:
        st.session_state._prev_workflow_mode = current


def _halt_batch_generation(root: Path, jobs: List[JobRow], *, last_error: str) -> None:
    """Stop the in-flight batch queue and record why (user must fix and use Resume batch)."""

    _batch_fail_inflight(root, jobs, last_error=last_error)
    st.session_state._batch_gen_queue = None
    st.session_state.pop("_trigger_batch_single_generate", None)


def _arm_batch_generation_from_manifest(
    root: Path,
    jobs: List[JobRow],
    key: str,
    *,
    gen_live: Any = None,
) -> bool:
    """Restore queue + trigger from manifest when switching to batch with partial progress."""

    if not key or st.session_state.get("_trigger_batch_single_generate"):
        return False
    bmf = _read_batch_manifest(root)
    pending = _batch_resume_pending_list(bmf, len(jobs))
    if not pending:
        return False
    if not _install_batch_template_from_ui(root, show_success=False):
        return False
    _render_rate_limit_preflight(prominent=True)
    st.session_state._batch_gen_queue = pending
    if bmf:
        _write_batch_manifest(
            root,
            total=len(jobs),
            completed_through=int(bmf.get("completed_through", -1)),
            failed_at=None,
            last_error=None,
            pending_indices=pending,
            batch_wall_start_epoch=bmf.get("batch_wall_start_epoch"),
            jd_fetch_failures=_manifest_jd_fetch_failures(root),
        )
    reporter = (
        make_batch_jd_load_reporter(
            job_index=int(pending[0]),
            total=len(jobs),
            live_placeholder=gen_live,
        )
        if pending
        else None
    )
    if _prime_batch_from_queue_head(root, jobs, key, on_progress=reporter):
        st.session_state["_trigger_batch_single_generate"] = True
        return True
    return False


def _batch_skip_failed_job_and_continue(
    root: Path,
    jobs: List[JobRow],
    key: str,
    job_index: int,
    *,
    last_error: str,
) -> None:
    """Log a generation failure for one listing and advance the batch queue."""

    _append_manifest_jd_fetch_failure(root, job_index, jobs, last_error)
    _on_batch_job_generation_complete(root, jobs, key, job_index)


def _ensure_batch_queue_from_manifest(root: Path, jobs: List[JobRow], key: str) -> None:
    """Surface pending batch work on disk; generation resumes only when the user clicks Resume."""

    if not key or st.session_state.get("_batch_gen_queue"):
        return
    if not _batch_mode_selected(jobs) and not _batch_has_any_artifacts(root):
        return
    bmf = _read_batch_manifest(root)
    pending = _batch_resume_pending_list(bmf, len(jobs))
    if not pending:
        st.session_state.pop("_batch_pending_on_disk", None)
        return
    st.session_state._batch_pending_on_disk = pending


def _pause_batch_generation(root: Path, jobs: List[JobRow]) -> None:
    st.session_state.pop("_batch_gen_queue", None)
    st.session_state.pop("_trigger_batch_single_generate", None)
    st.session_state.pop("_batch_pending_on_disk", None)
    _touch_run_meta(
        root,
        jobs,
        generation_in_progress=False,
        generation_paused_by_user=True,
    )


def _resume_batch_generation_from_disk(root: Path, jobs: List[JobRow], key: str) -> bool:
    if not _install_batch_template_from_ui(root, show_success=False):
        return False
    _touch_run_meta(
        root,
        jobs,
        generation_in_progress=True,
        generation_paused_by_user=False,
    )
    return _arm_batch_generation_from_manifest(root, jobs, key)


def _render_run_recovery_status(root: Path, jobs: List[JobRow], key: str) -> None:
    if not jobs:
        return
    batch_mode = _is_batch_context_for_jobs(root, jobs)
    summary = summarize_run_status(root, jobs, batch_mode=batch_mode)
    if st.session_state.get("_run_recovered"):
        st.info(f"Resumed run `{st.session_state.run_id[:8]}…` from saved files on disk.")

    parts: List[str] = []
    if summary.draft_ready:
        parts.append(f"**{summary.draft_ready}** draft(s) ready")
    if summary.pending_finalize:
        parts.append(f"**{summary.pending_finalize}** awaiting finalize")
    if summary.finalized:
        parts.append(f"**{summary.finalized}** finalized")
    if summary.generation_partial:
        parts.append(f"**{summary.generation_partial}** partial generation")
    if summary.not_started:
        parts.append(f"**{summary.not_started}** not started")
    if summary.jd_failed:
        parts.append(f"**{summary.jd_failed}** JD fetch failed")
    if parts:
        st.caption("Saved progress: " + " · ".join(parts) + ".")

    pending = st.session_state.get("_batch_pending_on_disk")
    meta = read_run_meta(root) or {}
    if pending and not st.session_state.get("_batch_gen_queue"):
        paused = bool(meta.get("generation_paused_by_user"))
        msg = (
            f"Batch has **{len(pending)}** pending listing(s)"
            + (" (paused)." if paused else " from a previous session.")
        )
        st.warning(msg)
        rc1, rc2 = st.columns(2)
        with rc1:
            if st.button(
                "Resume batch generation",
                type="primary",
                use_container_width=True,
                key="btn_resume_batch_from_disk",
            ):
                if not key:
                    st.error("Add your Gemini API key in **Control pane** first.")
                elif _resume_batch_generation_from_disk(root, jobs, key):
                    st.rerun()
                else:
                    st.error("Could not resume batch. Check the batch DOCX template in **Control pane**.")
        with rc2:
            if st.button(
                "Stop batch generation",
                use_container_width=True,
                key="btn_pause_batch_from_disk",
            ):
                _pause_batch_generation(root, jobs)
                st.success("Batch generation paused. Existing drafts remain available in **Review & finalize**.")
                st.rerun()

    if summary.pending_finalize and st.session_state.get("app_screen") != "review":
        if st.button(
            "Open Review & finalize",
            use_container_width=True,
            key="btn_open_review_from_recovery",
        ):
            st.session_state.app_screen = "review"
            idx = first_review_job_index(root, jobs, batch_mode=batch_mode)
            if idx is not None:
                st.session_state.review_job_idx = idx
            st.rerun()


def _render_idle_generation_status(live_placeholder: Any) -> None:
    """Show last-known step and counters when generation is not running."""

    usage = st.session_state.get("_gen_usage_counters")
    if not usage:
        return
    live_placeholder.markdown(idle_status_from_counters(usage))


def _execute_pending_generation(
    root: Path,
    jobs: List[JobRow],
    key: str,
    *,
    gen_live: Any = None,
) -> None:
    """Prepare batch state, then run one generation step if a trigger is armed."""

    if not key:
        return
    if st.session_state.get("app_screen") != "controls":
        _maybe_start_batch_on_workflow_switch(root, jobs, key)
        _ensure_batch_queue_from_manifest(root, jobs, key)
    _recover_stuck_batch_generation(root, jobs, key)
    _arm_batch_auto_trigger_if_needed(root)
    if not _generation_triggers_armed():
        return
    label = _generation_spinner_label(root, jobs)
    with st.status(label, expanded=True) as status_box:
        if _run_pending_generation(
            root,
            jobs,
            key,
            live_placeholder=gen_live,
            status_box=status_box,
            status_label=label,
        ):
            st.rerun()


def _generation_spinner_label(root: Path, jobs: List[JobRow]) -> str:
    q = st.session_state.get("_batch_gen_queue")
    if q and jobs:
        i = min(int(q[0]), len(jobs) - 1)
        row = jobs[i]
        return (
            f"Batch job {i + 1} of {len(jobs)}: {row.company_name} — {row.role_name}…"
        )
    return "Building tailored draft…"


def _gauntlet_interrupt_last_error(
    exc: GauntletInterruptedError,
    *,
    fast_quality_mode: bool = False,
) -> str:
    return "\n".join(
        format_gauntlet_interrupt_log_lines(exc, fast_quality_mode=fast_quality_mode)
    )[:2000]


def _batch_interrupt_inline_message(
    cur_i: int,
    jobs: List[JobRow],
    exc: GauntletInterruptedError,
    *,
    fast_quality_mode: bool = False,
) -> str:
    jcur = jobs[cur_i]
    guidance = gemini_failure_guidance(
        exc,
        fast_quality_mode=fast_quality_mode,
        exhausted_retries=True,
    )
    api_line = _api_error_detail_line(exc.__cause__)
    return (
        f"**Batch paused:** model interrupted on "
        f"**{cur_i + 1} of {len(jobs)}** — **{jcur.company_name}** — _{jcur.role_name}_."
        f"{api_line}\n\n"
        f"**What to do:** {guidance}\n\n"
        "Checkpoint saved under that job’s `batch_jobs/<index>/output/`. "
        "Open **Batch actions** → **Resume batch** to continue."
    )


def _batch_fail_inflight(root: Path, jobs: List[JobRow], *, last_error: str) -> None:
    q = st.session_state.get("_batch_gen_queue")
    if not q:
        return
    cur = int(q[0])
    total = len(jobs)
    prev_done = cur - 1
    pending_tail = list(range(cur, total))
    _write_batch_manifest(
        root,
        total=total,
        completed_through=prev_done,
        failed_at=cur,
        last_error=last_error,
        pending_indices=pending_tail,
    )
    st.session_state._batch_gen_queue = None


def _batch_interrupt_job_index(bmf: Optional[dict]) -> Optional[int]:
    if not bmf:
        return None
    fa = bmf.get("failed_at")
    if fa is not None:
        try:
            return int(fa)
        except (TypeError, ValueError):
            return None
    pending = bmf.get("pending_indices")
    if isinstance(pending, list) and pending:
        try:
            return int(pending[0])
        except (TypeError, ValueError):
            return None
    return None


def _batch_gauntlet_interrupt_detail(root: Path, bmf: Optional[dict]) -> Optional[str]:
    """Human-readable cause from manifest or the interrupted job's progress log."""

    if not bmf:
        return None
    last_err = str(bmf.get("last_error") or "").strip()
    job_i = _batch_interrupt_job_index(bmf)
    log_text = ""
    if job_i is not None:
        log_path = root / "batch_jobs" / str(job_i) / "output" / "gauntlet_progress.log"
        if log_path.is_file():
            try:
                log_text = log_path.read_text(encoding="utf-8")
            except Exception:  # noqa: BLE001
                log_text = ""

    if last_err and last_err != "gauntlet_interrupted":
        if log_text and "Suggested action:" not in last_err:
            headline = last_err.split("\n", 1)[0].strip()
            return enrich_interrupt_message(headline, log_text)
        return last_err

    if job_i is None:
        return last_err or None
    if not log_text:
        return last_err or None
    lines = [ln.strip() for ln in log_text.splitlines() if ln.strip()]
    detail_line: Optional[str] = None
    for line in reversed(lines):
        if line.startswith("[+") or line.startswith("**Elapsed"):
            continue
        if " stopped:" in line or line.startswith("**"):
            detail_line = line
            break
    if not detail_line:
        return last_err or None
    return enrich_interrupt_message(detail_line, log_text)


def _configured_default_batch_template_display() -> Optional[str]:
    p = resolve_default_batch_docx_template()
    if p is None:
        return None
    return str(p)


def _batch_template_path_for_install(root: Path) -> Optional[Path]:
    """Resolve template path from the batch UI field, else ``default_batch_docx_template`` in config."""

    raw = str(st.session_state.get("batch_docx_template_disk_path") or "").strip()
    if not raw:
        return resolve_default_batch_docx_template()
    return _resolve_docx_path_input(raw, workspace_root=root)


def _install_batch_template_from_ui(root: Path, *, show_success: bool = True) -> bool:
    """Install batch DOCX template from UI path or configured default."""

    resolved = _batch_template_path_for_install(root)
    if resolved is None:
        st.error(
            "Batch template file not found. Set a valid `.docx` path below or "
            "`default_batch_docx_template` in docbuilder.json."
        )
        return False
    ok, msg = _install_docx_template_from_path(resolved, root=root)
    if not ok:
        st.error(msg)
        return False
    st.session_state.template_docx_path = msg
    st.session_state.template_region_texts = None
    st.session_state.draft_export_document = None
    st.session_state.gauntlet_checkpoint = None
    st.session_state.batch_template_applied_source = str(resolved.resolve())
    if show_success:
        st.success(f"Batch template installed: `{msg}`")
    return True


def _reset_batch_run_state(root: Path) -> None:
    """Clear in-progress batch generation so a new template can restart from job 1."""

    batch_root = root / "batch_jobs"
    if batch_root.is_dir():
        shutil.rmtree(batch_root)
    for key in (
        "_batch_gen_queue",
        "_trigger_batch_single_generate",
        "review_job_idx",
        "batch_wall_seconds",
        "batch_wall_start_epoch",
        "_generation_output_dir",
        "_batch_review_active_idx",
    ):
        st.session_state.pop(key, None)
    st.session_state.jd = None
    st.session_state.draft = None
    st.session_state.draft_export_document = None
    st.session_state.template_region_texts = None
    st.session_state.audit_summary = None
    st.session_state.gauntlet_checkpoint = None
    st.session_state.confirmed = False
    st.session_state.cover_letter_text = None
    st.session_state.cover_letter_confirmed = False


def _should_auto_start_batch_on_mode_select(root: Path, jobs: List[JobRow]) -> bool:
    if len(jobs) <= 1:
        return False
    if _batch_workflow_busy():
        return False
    if _batch_all_resume_drafts_on_disk(root, jobs):
        return False
    bmf = _read_batch_manifest(root)
    if bmf is not None:
        pending = _batch_resume_pending_list(bmf, len(jobs))
        if pending or int(bmf.get("completed_through", -1)) >= 0:
            return False
    return True


def _start_batch_generation(root: Path, jobs: List[JobRow], key: str, *, restart: bool) -> bool:
    """Prime queue and arm auto-generation for every listing in the spreadsheet."""

    if not key:
        st.warning("Add your Gemini API key in **Control pane** (or set GEMINI_API_KEY) to start batch generation.")
        return False
    _render_rate_limit_preflight(prominent=True)
    if not _install_batch_template_from_ui(root, show_success=not restart):
        return False
    if restart:
        _reset_batch_run_state(root)
    st.session_state.pop("_batch_pending_on_disk", None)
    st.session_state.pop("_confirm_regenerate_all_batch", None)
    st.session_state.pop("batch_confirmed_by_job", None)
    st.session_state.pop("batch_cover_confirmed_by_job", None)
    st.session_state.pop("review_job_idx", None)
    st.session_state.pop("_generation_output_dir", None)
    st.session_state.pop("batch_wall_seconds", None)
    wall_start = _start_batch_wall_clock(root)
    q0 = list(range(len(jobs)))
    st.session_state._batch_gen_queue = q0
    _write_batch_manifest(
        root,
        total=len(jobs),
        completed_through=-1,
        failed_at=None,
        last_error=None,
        pending_indices=q0,
        batch_wall_start_epoch=wall_start,
        jd_fetch_failures=[],
    )
    _touch_run_meta(
        root,
        jobs,
        workflow_mode="batch",
        generation_in_progress=True,
        generation_paused_by_user=False,
    )
    with st.spinner(f"Loading job posting for batch (job 1 of {len(jobs)})…"):
        primed = _prime_batch_from_queue_head(root, jobs, key)
    if primed:
        st.session_state.gauntlet_checkpoint = None
        st.session_state["_trigger_batch_single_generate"] = True
        st.caption(f"Using {format_model_banner(_selected_model_spec())}")
        return True
    st.error(
        "Batch could not start — no listing could load a job description. "
        "Fix URLs that failed ATS fetch, then try **Regenerate all drafts** again."
    )
    return False


def _on_batch_workflow_selected(root: Path, jobs: List[JobRow], key: str) -> None:
    """When user picks batch mode: install default template and start generating drafts."""

    default_display = _configured_default_batch_template_display()
    if default_display and not str(st.session_state.get("batch_docx_template_disk_path") or "").strip():
        st.session_state.batch_docx_template_disk_path = default_display
    if not _should_auto_start_batch_on_mode_select(root, jobs):
        if default_display:
            _install_batch_template_from_ui(root, show_success=False)
        bmf = _read_batch_manifest(root)
        pending = _batch_resume_pending_list(bmf, len(jobs))
        if pending:
            _ensure_batch_queue_from_manifest(root, jobs, key)
            st.info(
                "Batch mode: saved progress found. Use **Resume batch generation** below "
                "or open **Review & finalize** for ready drafts."
            )
        elif _batch_all_resume_drafts_on_disk(root, jobs):
            st.info("All batch drafts are already on disk. Open **Review & finalize** to continue.")
        return
    if _start_batch_generation(root, jobs, key, restart=True):
        st.info("Batch mode: installing default template and generating drafts for all listings…")
        return
    st.warning(
        "Batch could not start automatically. Check your **Gemini API key** and batch **DOCX template** "
        "path in **Control pane**, then click **Regenerate all drafts** in **Batch actions**."
    )


def _restart_batch_with_new_template(root: Path, jobs: List[JobRow], key: str) -> None:
    """Apply a new template path and rerun batch draft creation from the first job."""

    if _start_batch_generation(root, jobs, key, restart=True):
        st.info("Restarting batch with the new template — all listings will be regenerated.")
        st.rerun()


def _review_feedback_key(base: str, job_idx: int, jobs: List[JobRow]) -> str:
    """Per-job widget keys during batch review so switching listings does not reuse prior feedback."""

    if len(jobs) > 1 and st.session_state.get("app_screen") == "review":
        return f"{base}_job_{job_idx}"
    return base


def _cover_feedback_key(job_idx: int, jobs: List[JobRow]) -> str:
    return _review_feedback_key("cover_feedback_area", job_idx, jobs)


def _unified_feedback_key(job_idx: int, jobs: List[JobRow]) -> str:
    return _review_feedback_key("unified_feedback_area", job_idx, jobs)


def _persist_cover_draft(root: Path, text: str) -> None:
    out = _generation_output_dir_for_ui(root)
    out.mkdir(parents=True, exist_ok=True)
    (out / "draft_cover_letter.txt").write_text(text, encoding="utf-8")
    (out / "draft_cover_letter.docx").write_bytes(cover_letter_text_to_docx_bytes(text))


def _load_cover_draft_from_disk(root: Path) -> Optional[str]:
    p = _generation_output_dir_for_ui(root) / "draft_cover_letter.txt"
    if p.is_file():
        return p.read_text(encoding="utf-8")
    return None


def _job_context(jobs: List[JobRow], job_idx: int) -> Tuple[str, str, Optional[str]]:
    row = jobs[job_idx] if jobs and job_idx < len(jobs) else None
    company = row.company_name if row else "unknown-company"
    role = row.role_name if row else "role"
    job_id = getattr(row, "job_id", None) if row else None
    return company, role, job_id


def _generate_cover_letter_core(root: Path, jobs: List[JobRow], job_idx: int, api_key: str) -> Optional[str]:
    """Generate cover letter draft; return error message or None on success."""

    jd = st.session_state.get("jd")
    if jd is None:
        return "Job requirements are missing."
    company, role, _ = _job_context(jobs, job_idx)
    kb_root, kb_recursive = _knowledge_dir(root)
    profile = gather_profile_text_for_cover_letter(
        kb_root=kb_root,
        resume=st.session_state.get("draft") or st.session_state.get("seed_resume"),
        template_regions=st.session_state.get("template_region_texts"),
        kb_recursive=kb_recursive,
    )
    if not profile.strip():
        return "Add knowledge files or generate a resume draft before creating a cover letter."
    try:
        adapter = _create_llm_adapter(api_key)
        text = adapter.generate_cover_letter(
            jd_text_for_cover_letter(jd),
            profile,
            company,
            role,
        )
    except Exception as exc:  # noqa: BLE001
        return str(exc)
    st.session_state.cover_letter_text = text
    st.session_state.cover_letter_confirmed = False
    _persist_cover_draft(root, text)
    if _is_batch_finalize_context(root, jobs):
        _set_batch_cover_confirmed(job_idx, False)
    return None


def _after_draft_ready(
    root: Path,
    jobs: List[JobRow],
    api_key: str,
    job_idx: int,
    *,
    success_message: str,
    on_batch_advance: Optional[Callable[[str], None]] = None,
) -> None:
    """Post-resume generation: optional cover letter (1-on-1 only), batch bookkeeping, rerun."""

    batch_q = st.session_state.get("_batch_gen_queue")
    batch_active = bool(batch_q)
    completed_idx = int(batch_q[0]) if batch_active else int(job_idx)

    also_cover = st.session_state.pop("_also_generate_cover_letter", False)
    if also_cover:
        with st.spinner("Generating tailored cover letter…"):
            cover_err = _generate_cover_letter_core(root, jobs, completed_idx, api_key)
        if cover_err:
            st.warning(f"{success_message} Cover letter could not be generated: {cover_err}")
        else:
            st.success(f"{success_message} Cover letter draft is ready too.")
    elif not batch_active:
        st.success(success_message)

    _on_batch_job_generation_complete(
        root, jobs, api_key, completed_idx, on_progress=on_batch_advance
    )
    if batch_active:
        if not st.session_state.get("_trigger_batch_single_generate"):
            return
    if not batch_active and st.session_state.get("app_screen") == "draft":
        st.session_state.app_screen = "review"
        if "review_job_idx" not in st.session_state:
            st.session_state.review_job_idx = completed_idx
    st.rerun()


def _apply_resume_feedback(root: Path, job_idx: int, api_key: str, feedback: str) -> Optional[str]:
    draft = st.session_state.get("draft")
    jd = st.session_state.get("jd")
    if draft is None or jd is None:
        return "Resume draft or job requirements are missing."
    try:
        adapter = _create_llm_adapter(api_key)
        if st.session_state.get("template_docx_path"):
            regions_now = st.session_state.get("template_region_texts") or {}
            exp_doc_now = st.session_state.get("draft_export_document") or {}
            manifest_now = [
                DocxTemplateRegion.model_validate(x) for x in (exp_doc_now.get("manifest") or [])
            ]
            if not regions_now or not manifest_now:
                return "Template draft state is missing."
            updates = adapter.revise_template_regions_from_user_feedback(
                regions_now,
                manifest_now,
                jd,
                feedback,
            )
            merged_regions = dict(regions_now)
            merged_regions.update(updates)
            st.session_state.template_region_texts = merged_regions
            st.session_state.draft_export_document = _docx_template_export_dict(
                draft,
                merged_regions,
                manifest=manifest_now,
                template_path=exp_doc_now.get("template_source_path")
                or st.session_state.get("template_docx_path"),
            )
            out_now = _generation_output_dir_for_ui(root)
            out_now.mkdir(parents=True, exist_ok=True)
            (out_now / "draft_resume.json").write_text(
                json.dumps(st.session_state.draft_export_document, indent=2),
                encoding="utf-8",
            )
            tpl_now = st.session_state.get("template_docx_path")
            if tpl_now and Path(str(tpl_now)).is_file():
                apply_region_text_to_docx(
                    Path(str(tpl_now)),
                    merged_regions,
                    out_now / "draft_resume.docx",
                )
        else:
            updated = adapter.revise_from_user_feedback(draft, jd, feedback)
            st.session_state.draft = updated
            (_generation_output_dir_for_ui(root) / "draft_resume.json").write_text(
                updated.model_dump_json(indent=2),
                encoding="utf-8",
            )
        st.session_state.gauntlet_checkpoint = None
        st.session_state.pop("doc_beautifier_summary", None)
        cp_file = _generation_output_dir_for_ui(root) / "gauntlet_checkpoint.json"
        if cp_file.exists():
            cp_file.unlink()
    except Exception as exc:  # noqa: BLE001
        return str(exc)
    return None


def _apply_cover_feedback(root: Path, jobs: List[JobRow], job_idx: int, api_key: str, feedback: str) -> Optional[str]:
    cover_text = str(st.session_state.get("cover_letter_text") or "").strip()
    jd = st.session_state.get("jd")
    if not cover_text or jd is None:
        return "Cover letter draft or job requirements are missing."
    company, role, _ = _job_context(jobs, job_idx)
    try:
        adapter = _create_llm_adapter(api_key)
        updated = adapter.revise_cover_letter_from_feedback(
            cover_text,
            jd_text_for_cover_letter(jd),
            company,
            role,
            feedback,
        )
    except Exception as exc:  # noqa: BLE001
        return str(exc)
    st.session_state.cover_letter_text = updated
    _persist_cover_draft(root, updated)
    return None


def _apply_unified_feedback(
    root: Path,
    jobs: List[JobRow],
    job_idx: int,
    api_key: str,
    feedback: str,
) -> Optional[str]:
    fb = (feedback or "").strip()
    if not fb:
        return "Write what you’d like changed in the resume and/or cover letter, then try again."
    if not st.session_state.get("draft") and not st.session_state.get("cover_letter_text"):
        return "Generate a resume and cover letter first."
    errors: List[str] = []
    if st.session_state.get("draft"):
        resume_err = _apply_resume_feedback(root, job_idx, api_key, fb)
        if resume_err:
            errors.append(f"Resume: {resume_err}")
    if st.session_state.get("cover_letter_text"):
        cover_err = _apply_cover_feedback(root, jobs, job_idx, api_key, fb)
        if cover_err:
            errors.append(f"Cover letter: {cover_err}")
    if errors:
        return " · ".join(errors)
    updated: List[str] = []
    if st.session_state.get("draft"):
        updated.append("resume")
    if st.session_state.get("cover_letter_text"):
        updated.append("cover letter")
    if len(updated) == 2:
        doc_label = "resume and cover letter"
    elif updated:
        doc_label = updated[0]
    else:
        doc_label = "documents"
    st.session_state["_feedback_applied_confirmation"] = (
        f"Your feedback has been applied. The {doc_label} "
        f"{'have' if len(updated) != 1 else 'has'} been updated — review the previews below, "
        "then finalize when ready."
    )
    st.session_state.confirmed = False
    st.session_state.cover_letter_confirmed = False
    if _is_batch_finalize_context(root, jobs):
        _set_batch_confirmed(job_idx, False)
        _set_batch_cover_confirmed(job_idx, False)
    st.session_state["_clear_unified_feedback_area"] = True
    return None


def _finalize_resume_core(root: Path, jobs: List[JobRow], job_idx: int) -> Optional[str]:
    final = st.session_state.get("draft")
    if final is None:
        return "Resume draft is missing."
    company, role_nm, job_id = _job_context(jobs, job_idx)
    stem_raw = str(st.session_state.get("final_resume_save_stem") or "").strip()
    out_stem = stem_raw if stem_raw else None
    tpl_p = st.session_state.get("template_docx_path")
    regions = st.session_state.get("template_region_texts")
    exp_doc_final = st.session_state.get("draft_export_document") or {}
    manifest_final = exp_doc_final.get("manifest") or None
    tpl_path = Path(tpl_p) if tpl_p else None
    if tpl_path is not None and tpl_path.is_file() and regions:
        loc = write_final_resume_files(
            final,
            company=company,
            role_name=role_nm,
            job_id=job_id,
            run_output_dir=_generation_output_dir_for_ui(root),
            template_docx_source=tpl_path,
            template_region_texts=regions,
            template_manifest=manifest_final,
            output_file_stem=out_stem,
        )
    else:
        loc = write_final_resume_files(
            final,
            company=company,
            role_name=role_nm,
            job_id=job_id,
            run_output_dir=_generation_output_dir_for_ui(root),
            output_file_stem=out_stem,
        )
    comp_json = getattr(loc, "company_output", None)
    comp_docx = getattr(loc, "company_output_docx", None)
    st.session_state.last_final_path = str(comp_json) if comp_json else None
    st.session_state.last_final_docx_path = str(comp_docx) if comp_docx else None
    st.session_state.last_final_export_stem = (
        comp_docx.stem if comp_docx else (comp_json.stem if comp_json else loc.run_workspace_docx.stem)
    )
    extra_logs: List[Path] = []
    if comp_json:
        extra_logs.append(comp_json.with_suffix(".change_log.md"))
    change_log_path = _write_resume_change_log(
        root,
        jobs,
        job_idx,
        final_json=str(comp_json) if comp_json else str(loc.run_workspace_copy),
        final_docx=str(comp_docx) if comp_docx else str(loc.run_workspace_docx),
        extra_destinations=extra_logs,
    )
    st.session_state.last_change_log_path = str(change_log_path)
    st.session_state.confirmed = True
    st.session_state.gauntlet_checkpoint = None
    if _is_batch_finalize_context(root, jobs):
        _set_batch_confirmed(job_idx, True)
    _touch_run_meta(root, jobs)
    return None


def _finalize_cover_letter_core(root: Path, jobs: List[JobRow], job_idx: int) -> Optional[str]:
    final_text = str(st.session_state.get("cover_letter_text") or "").strip()
    if not final_text:
        return "Cover letter is empty."
    company, role, job_id = _job_context(jobs, job_idx)
    stem_raw = str(st.session_state.get("final_cover_letter_save_stem") or "").strip()
    out_stem = _safe_sanitize_output_stem(stem_raw) if stem_raw else None
    if not out_stem:
        out_stem = default_cover_letter_stem(company)
    loc = write_final_cover_letter_files(
        final_text,
        company=company,
        role_name=role,
        job_id=job_id,
        run_output_dir=_generation_output_dir_for_ui(root),
        output_file_stem=out_stem,
    )
    comp_txt = getattr(loc, "company_output_txt", None)
    comp_docx = getattr(loc, "company_output_docx", None)
    st.session_state.last_final_cover_path = str(comp_txt) if comp_txt else None
    st.session_state.last_final_cover_docx_path = str(comp_docx) if comp_docx else None
    st.session_state.last_final_cover_export_stem = (
        comp_docx.stem if comp_docx else (comp_txt.stem if comp_txt else loc.run_workspace_docx.stem)
    )
    st.session_state.cover_letter_confirmed = True
    if _is_batch_finalize_context(root, jobs):
        _set_batch_cover_confirmed(job_idx, True)
    return None


def _finalize_all_documents(root: Path, jobs: List[JobRow], job_idx: int) -> Optional[str]:
    if not st.session_state.get("draft"):
        return "Generate a resume draft first."
    if not st.session_state.get("cover_letter_text"):
        return "Generate a cover letter first."
    resume_err = _finalize_resume_core(root, jobs, job_idx)
    if resume_err:
        return resume_err
    return _finalize_cover_letter_core(root, jobs, job_idx)


def _render_unified_review_finish_section(
    root: Path,
    jobs: List[JobRow],
    job_idx: int,
    api_key: str,
) -> None:
    """Combined cover letter review, unified feedback, finalize-all, and portal apply."""

    if st.session_state.get("jd") is None:
        _hydrate_jd_from_disk(root, job_idx, jobs)
    if st.session_state.get("jd") is None:
        st.warning(
            "Job requirements are not loaded. Return to **Draft workspace** and use "
            "**Load what the job asks for**, or pick another listing."
        )
        return
    if not _review_finish_has_draft():
        return

    st.divider()
    st.subheader("4. Review & finish")
    st.caption(
        "Edit the cover letter, give feedback on **both** documents in one place, then finalize resume and "
        "cover letter together. Exports follow your **outputs_dir** layout."
    )
    confirmation = st.session_state.pop("_feedback_applied_confirmation", None)
    if confirmation:
        st.success(confirmation)
    _cov_job = int(job_idx)
    prev_resume_col, prev_cover_col = st.columns(2)
    with prev_resume_col:
        _render_review_word_preview_button(
            root, jobs, _cov_job, kind="resume", button_key_suffix="finish"
        )
    with prev_cover_col:
        _render_review_word_preview_button(
            root, jobs, _cov_job, kind="cover", button_key_suffix="finish"
        )
    if st.session_state.pop("_clear_unified_feedback_area", False):
        st.session_state.pop(_unified_feedback_key(_cov_job, jobs), None)

    if st.session_state.get("cover_letter_text") is None:
        disk_cover = _load_cover_draft_from_disk(root)
        if disk_cover:
            st.session_state.cover_letter_text = disk_cover

    company_cov, role_cov, _ = _job_context(jobs, job_idx)

    if not st.session_state.get("cover_letter_text"):
        st.caption(
            "Cover letter is created automatically when you run **Generate resume & cover letter**. "
            "Use the button below only if you need to regenerate it."
        )
        if st.button("Regenerate cover letter", use_container_width=True, key=f"btn_gen_cover_{_cov_job}"):
            with st.spinner("Generating tailored cover letter…"):
                err = _generate_cover_letter_core(root, jobs, job_idx, api_key)
            if err:
                st.error(err)
            else:
                st.success("Cover letter draft ready.")
                st.rerun()
    else:
        cover_text = st.text_area(
            "Cover letter (editable)",
            value=st.session_state.cover_letter_text,
            height=240,
            key=f"cover_letter_edit_{_cov_job}",
        )
        st.session_state.cover_letter_text = cover_text

    both_final = st.session_state.get("confirmed") and st.session_state.get("cover_letter_confirmed")
    if both_final:
        st.success("Resume and cover letter are finalized.")
    elif st.session_state.get("confirmed"):
        st.info("Resume finalized — cover letter still a draft.")
    elif st.session_state.get("cover_letter_confirmed"):
        st.info("Cover letter finalized — resume still a draft.")

    st.text_area(
        "Feedback for resume and/or cover letter",
        height=100,
        placeholder=(
            "e.g. Shorten the resume summary, emphasize GenAI leadership in both documents, "
            "and tighten the cover letter opening."
        ),
        key=_unified_feedback_key(_cov_job, jobs),
    )
    if st.button("Apply feedback to resume & cover letter", use_container_width=True, key=f"btn_unified_fb_{_cov_job}"):
        fb = str(st.session_state.get(_unified_feedback_key(_cov_job, jobs), "") or "").strip()
        with st.spinner("Applying your feedback…"):
            err = _apply_unified_feedback(root, jobs, job_idx, api_key, fb)
        if err:
            st.error(err)
        else:
            st.rerun()

    st.caption(
        "Export file names: set in **Control pane** "
        f"(defaults: resume `{_configured_resume_save_stem()}`, "
        f"cover `{_configured_cover_save_stem()}`)."
    )

    if st.session_state.get("cover_letter_text") and not both_final:
        if st.button(
            "Finalize resume & cover letter",
            type="primary",
            use_container_width=True,
            key=f"btn_finalize_all_{_cov_job}",
        ):
            with st.spinner("Writing final resume and cover letter files…"):
                err = _finalize_all_documents(root, jobs, job_idx)
            if err:
                st.error(err)
            else:
                st.success("Resume and cover letter finalized.")
                st.rerun()
    elif not st.session_state.get("confirmed"):
        st.caption(
            "Generate a cover letter above to finalize both together, or finalize the resume now."
        )

    if not st.session_state.get("confirmed"):
        if st.button(
            "Finalize resume",
            type="primary" if not st.session_state.get("cover_letter_text") else "secondary",
            use_container_width=True,
            key=f"btn_finalize_resume_{_cov_job}",
        ):
            with st.spinner("Writing final resume files…"):
                err = _finalize_resume_core(root, jobs, job_idx)
            if err:
                st.error(err)
            else:
                st.success("Resume finalized.")
                st.rerun()

    if st.session_state.get("confirmed"):
        with st.expander("Changes by review step", expanded=False):
            _render_revision_log_sections(root)
        rev_sections = _revision_log_sections_for_ui(root)
        if rev_sections:
            st.download_button(
                label="Download revision log (Markdown)",
                data=revision_log_to_markdown(rev_sections),
                file_name=f"revision-log-{st.session_state.run_id[:8]}-{job_idx}.md",
                mime="text/markdown",
                use_container_width=True,
                key=f"dl_revision_log_{_cov_job}",
            )
        resume_draft = st.session_state.get("draft")
        if resume_draft is not None:
            if st.session_state.get("last_final_export_stem"):
                st.caption(f"Resume file stem: `{st.session_state.last_final_export_stem}`")
            draft_docx_path = _generation_output_dir_for_ui(root) / "final_resume.docx"
            word_bytes = (
                draft_docx_path.read_bytes()
                if draft_docx_path.is_file()
                else resume_content_to_docx_bytes(resume_draft)
            )
            export_stem = st.session_state.get("last_final_export_stem") or _safe_sanitize_output_stem(
                str(st.session_state.get("final_resume_save_stem") or "")
            )
            if not export_stem:
                export_stem = f"resume-{st.session_state.run_id[:8]}"
            st.download_button(
                label="Download resume (Word)",
                data=word_bytes,
                file_name=f"{export_stem}.docx",
                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                use_container_width=True,
                key=f"dl_resume_{_cov_job}",
            )
            exp_json = st.session_state.get("draft_export_document")
            json_payload = (
                json.dumps(exp_json, indent=2) if exp_json else resume_draft.model_dump_json(indent=2)
            )
            st.download_button(
                label="Download resume (JSON)",
                data=json_payload,
                file_name=f"{export_stem}.json",
                mime="application/json",
                use_container_width=True,
                key=f"dl_resume_json_{_cov_job}",
            )

    if st.session_state.get("cover_letter_confirmed"):
        if st.session_state.get("last_final_cover_export_stem"):
            st.caption(f"Cover letter file stem: `{st.session_state.last_final_cover_export_stem}`")
        final_cov_docx = _generation_output_dir_for_ui(root) / "final_cover_letter.docx"
        cov_bytes = (
            final_cov_docx.read_bytes()
            if final_cov_docx.is_file()
            else cover_letter_text_to_docx_bytes(str(st.session_state.get("cover_letter_text") or ""))
        )
        cov_stem = st.session_state.get("last_final_cover_export_stem") or default_cover_letter_stem(company_cov)
        st.download_button(
            label="Download cover letter (Word)",
            data=cov_bytes,
            file_name=f"{cov_stem}.docx",
            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            use_container_width=True,
            key=f"dl_cover_{_cov_job}",
        )

    _render_apply_to_portal_section(root, jobs, job_idx)


# Backward-compatible alias (older UI paths / cached runs may still reference this name).
_render_cover_letter_section = _render_unified_review_finish_section


def _render_apply_to_portal_section(root: Path, jobs: List[JobRow], job_idx: int) -> None:
    """Open Chromium, prefill ATS forms, leave browser open for manual review/submit."""

    if not st.session_state.get("confirmed") or not st.session_state.get("cover_letter_confirmed"):
        return
    row = jobs[job_idx] if jobs and job_idx < len(jobs) else None
    if row is None or not str(row.job_url).strip():
        return

    st.divider()
    st.subheader("5. Apply to job portal")
    st.caption(
        "Opens the posting in Chromium, maps **candidate_profile** from docbuilder.json to form fields "
        "(text, select, radio, checkbox, uploads), uses your **export file names** for resume/cover uploads, "
        "then asks you to review and submit (Greenhouse, Workday, Vantana)."
    )
    out_dir = _generation_output_dir_for_ui(root)
    resume_stem = (
        st.session_state.get("last_final_export_stem")
        or _safe_sanitize_output_stem(str(st.session_state.get("final_resume_save_stem") or ""))
        or None
    )
    cover_stem = (
        st.session_state.get("last_final_cover_export_stem")
        or _safe_sanitize_output_stem(str(st.session_state.get("final_cover_letter_save_stem") or ""))
        or None
    )
    company_resume = (
        Path(str(st.session_state.last_final_docx_path))
        if st.session_state.get("last_final_docx_path")
        else None
    )
    company_cover = (
        Path(str(st.session_state.last_final_cover_docx_path))
        if st.session_state.get("last_final_cover_docx_path")
        else None
    )
    docs = resolve_apply_document_paths(
        out_dir,
        resume_stem=resume_stem,
        cover_stem=cover_stem,
        company_resume_docx=company_resume,
        company_cover_docx=company_cover,
    )
    if docs.resume_path.is_file():
        st.caption(f"Resume upload: `{docs.resume_upload_name}` from `{docs.resume_path}`")
    if docs.cover_letter_path and docs.cover_letter_path.is_file():
        st.caption(f"Cover letter upload: `{docs.cover_upload_name}` from `{docs.cover_letter_path}`")

    status = st.session_state.get("apply_status")
    if isinstance(status, dict):
        if status.get("status") == "failed":
            st.error(status.get("error") or status.get("message") or "Application auto-fill failed.")
        elif status.get("message"):
            st.success(status.get("message"))
        unfilled = status.get("unfilled_summary") or []
        if unfilled:
            with st.expander("Fill report — what was filled / skipped / not found", expanded=True):
                for line in unfilled:
                    st.markdown(f"- {line}")
        if status.get("log_lines"):
            with st.expander("Apply log", expanded=False):
                for line in status.get("log_lines") or []:
                    st.write(f"- {line}")

    if st.button("Apply", use_container_width=True, key=f"btn_apply_portal_{job_idx}"):
        if not docs.resume_path.is_file():
            st.error("Confirm the resume first so the Word file exists.")
        else:
            with st.spinner("Opening browser and prefilling the application…"):
                result = run_job_application(
                    job_url=row.job_url,
                    resume_path=docs.resume_path,
                    cover_letter_path=docs.cover_letter_path,
                    cover_letter_text=str(st.session_state.get("cover_letter_text") or ""),
                    resume_upload_name=docs.resume_upload_name,
                    cover_upload_name=docs.cover_upload_name,
                    headless=False,
                )
            st.session_state.apply_status = {
                "status": result.status,
                "portal": result.portal,
                "message": result.message,
                "log_lines": result.log_lines,
                "unfilled_summary": result.unfilled_summary,
                "error": result.error,
            }
            if result.status == "failed":
                st.error(result.error or result.message)
            else:
                st.success(result.message)
            st.rerun()


def _clear_batch_review_export_banners() -> None:
    for k in (
        "last_final_path",
        "last_final_docx_path",
        "last_final_export_stem",
        "last_change_log_path",
        "last_final_cover_path",
        "last_final_cover_docx_path",
        "last_final_cover_export_stem",
    ):
        st.session_state.pop(k, None)


def _activate_batch_review_job(root: Path, job_index: int) -> None:
    """Load the selected batch job into session and reset UI state that must not carry over."""

    prev = st.session_state.get("_batch_review_active_idx")
    if prev is not None and int(prev) != int(job_index):
        _clear_batch_review_export_banners()

    out = root / "batch_jobs" / str(job_index) / "output"
    st.session_state._generation_output_dir = str(out.resolve())
    _load_batch_job_draft_into_session(root, job_index)
    st.session_state.job_idx = job_index
    st.session_state.review_job_idx = job_index
    st.session_state._batch_review_active_idx = job_index
    st.session_state.confirmed = resume_is_finalized(root, job_index, batch_mode=True)
    st.session_state.cover_letter_confirmed = cover_is_finalized(root, job_index, batch_mode=True)
    st.session_state.gauntlet_checkpoint = None
    _set_batch_confirmed(job_index, st.session_state.confirmed)
    _set_batch_cover_confirmed(job_index, st.session_state.cover_letter_confirmed)


def _load_batch_job_draft_into_session(root: Path, job_index: int) -> None:
    """Hydrate session draft / JD / template snapshot from a completed batch job folder."""

    out = root / "batch_jobs" / str(job_index) / "output"
    jd_path = root / "batch_jobs" / str(job_index) / "jd.json"
    st.session_state.gauntlet_checkpoint = None
    if jd_path.is_file():
        try:
            st.session_state.jd = JDSchema.model_validate(json.loads(jd_path.read_text(encoding="utf-8")))
        except Exception:  # noqa: BLE001
            st.session_state.pop("jd", None)
    else:
        st.session_state.pop("jd", None)
    draft_path = out / "draft_resume.json"
    if not draft_path.is_file():
        st.session_state.pop("draft", None)
        st.session_state.pop("draft_export_document", None)
        st.session_state.pop("template_region_texts", None)
        return
    try:
        raw = json.loads(draft_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        st.session_state.pop("draft", None)
        return
    if isinstance(raw, dict) and raw.get("mode") == "docx_template":
        st.session_state.draft_export_document = raw
        st.session_state.template_region_texts = raw.get("regions") or {}
        ph = raw.get("resume_placeholder")
        if ph:
            st.session_state.draft = ResumeContent.model_validate(ph)
        else:
            st.session_state.draft = None
    else:
        st.session_state.draft_export_document = None
        st.session_state.template_region_texts = None
        st.session_state.draft = ResumeContent.model_validate(raw)
    st.session_state.audit_summary = _audit_rows_from_saved_json(out / "audit.json")
    rev_path = out / "revision_log.json"
    if rev_path.is_file():
        try:
            st.session_state.revision_log = json.loads(rev_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            st.session_state.revision_log = []
    else:
        st.session_state.revision_log = []
    progress_path = out / "gauntlet_progress.log"
    if progress_path.is_file():
        try:
            st.session_state.gauntlet_progress_log = [
                line for line in progress_path.read_text(encoding="utf-8").splitlines() if line.strip()
            ]
        except Exception:  # noqa: BLE001
            st.session_state.pop("gauntlet_progress_log", None)
    else:
        st.session_state.pop("gauntlet_progress_log", None)
    bf_path = out / "doc_beautifier.json"
    if bf_path.is_file():
        try:
            st.session_state.doc_beautifier_summary = json.loads(bf_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            st.session_state.pop("doc_beautifier_summary", None)
    else:
        st.session_state.pop("doc_beautifier_summary", None)
    final_cover = out / "final_cover_letter.txt"
    draft_cover = final_cover if final_cover.is_file() else out / "draft_cover_letter.txt"
    if draft_cover.is_file():
        try:
            st.session_state.cover_letter_text = draft_cover.read_text(encoding="utf-8")
        except Exception:  # noqa: BLE001
            st.session_state.cover_letter_text = None
    else:
        st.session_state.cover_letter_text = None
    st.session_state.cover_letter_confirmed = final_cover.is_file()


def _batch_cover_confirmed_map() -> Dict[str, bool]:
    raw = st.session_state.get("batch_cover_confirmed_by_job")
    return dict(raw) if isinstance(raw, dict) else {}


def _set_batch_cover_confirmed(job_index: int, confirmed: bool) -> None:
    m = _batch_cover_confirmed_map()
    m[str(job_index)] = confirmed
    st.session_state.batch_cover_confirmed_by_job = m


def _batch_confirmed_map() -> Dict[str, bool]:
    raw = st.session_state.get("batch_confirmed_by_job")
    return dict(raw) if isinstance(raw, dict) else {}


def _set_batch_confirmed(job_index: int, confirmed: bool) -> None:
    m = _batch_confirmed_map()
    m[str(job_index)] = confirmed
    st.session_state.batch_confirmed_by_job = m


def _batch_all_resume_drafts_on_disk(root: Path, jobs: List[JobRow]) -> bool:
    if not jobs:
        return False
    for i in range(len(jobs)):
        if not (root / "batch_jobs" / str(i) / "output" / "draft_resume.json").is_file():
            return False
    return True


def _should_show_review_finish_section(jobs: List[JobRow]) -> bool:
    """Legacy helper; finalize UI lives on the Review pane only."""

    return True


def _batch_workflow_busy() -> bool:
    return bool(st.session_state.get("_batch_gen_queue"))


def _batch_generation_in_progress() -> bool:
    """True while batch is actively generating the next job."""

    return bool(st.session_state.get("_batch_gen_queue"))


def _reconcile_batch_session(root: Path, jobs: List[JobRow]) -> None:
    """
    Fix stale batch flags that leave the job picker disabled after review/apply.

    Streamlit session state can keep ``_batch_gen_queue`` set even though generation
    finished on disk — e.g. interrupted rerun or ``_on_batch_job_generation_complete``
    returning early when queue head != completed index.
    """

    if not jobs:
        st.session_state.pop("_batch_gen_queue", None)
        return
    if st.session_state.get("_batch_gen_queue") and _batch_all_resume_drafts_on_disk(root, jobs):
        st.session_state._batch_gen_queue = None
        st.session_state.pop("_trigger_batch_single_generate", None)
        return
    bmf = _read_batch_manifest(root)
    if not bmf:
        return
    pending = _batch_resume_pending_list(bmf, len(jobs))
    if pending:
        return
    if st.session_state.get("_batch_gen_queue"):
        # Manifest may lag; never enter review while the session queue still has jobs.
        return
    ct = bmf.get("completed_through")
    try:
        done_through = int(ct) if ct is not None else -1
    except (TypeError, ValueError):
        done_through = -1
    if done_through >= len(jobs) - 1 and st.session_state.get("_batch_gen_queue"):
        st.session_state._batch_gen_queue = None
        st.session_state.pop("_trigger_batch_single_generate", None)


def _batch_mode_selected(jobs: List[JobRow]) -> bool:
    """User chose batch workflow (multi-job spreadsheet only)."""

    return len(jobs) > 1 and st.session_state.get("workflow_mode") == "batch"


def _show_batch_multi_job_ui(root: Path, jobs: List[JobRow]) -> bool:
    """Batch controls when user chose batch mode, or whenever a batch run needs recovery/review."""
    if len(jobs) <= 1:
        return False
    if _batch_workflow_busy():
        return True
    if _batch_mode_selected(jobs):
        return True
    bmf = _read_batch_manifest(root)
    if bmf and _batch_resume_pending_list(bmf, len(jobs)):
        return True
    return False


def _show_one_by_one_generate_controls(jobs: List[JobRow]) -> bool:
    """Single-job generate UI (button, per-job template, checkpoint) — hidden in batch mode."""

    return not _batch_mode_selected(jobs)


def _batch_draft_ready_indices(root: Path, jobs: List[JobRow]) -> List[int]:
    """Job indices with a saved batch draft on disk."""

    ready: List[int] = []
    for i in range(len(jobs)):
        if (root / "batch_jobs" / str(i) / "output" / "draft_resume.json").is_file():
            ready.append(i)
    return ready


def _one_on_one_draft_ready(root: Path) -> bool:
    out = _generation_output_dir_for_ui(root)
    if (out / "draft_resume.json").is_file():
        return True
    return st.session_state.get("draft") is not None or bool(st.session_state.get("draft_export_document"))


def _batch_has_any_artifacts(root: Path) -> bool:
    batch_root = root / "batch_jobs"
    return batch_root.is_dir() and any(batch_root.iterdir())


def _review_pane_available(root: Path, jobs: List[JobRow]) -> bool:
    if len(jobs) > 1 and (
        _batch_mode_selected(jobs)
        or st.session_state.get("_batch_gen_queue")
        or _batch_has_any_artifacts(root)
    ):
        return len(_batch_draft_ready_indices(root, jobs)) > 0
    return _one_on_one_draft_ready(root)


def _review_sidebar_label(root: Path, jobs: List[JobRow]) -> str:
    if len(jobs) > 1 and (
        _batch_mode_selected(jobs)
        or st.session_state.get("_batch_gen_queue")
        or _batch_has_any_artifacts(root)
    ):
        n = len(_batch_draft_ready_indices(root, jobs))
        return f"Review & finalize ({n}/{len(jobs)} ready)"
    return "Review & finalize"


def _review_job_index() -> int:
    if "review_job_idx" in st.session_state:
        return int(st.session_state.review_job_idx)
    return int(st.session_state.get("job_idx", 0))


def _batch_job_status_label(root: Path, job_index: int, jobs: List[JobRow]) -> str:
    base = root / "batch_jobs" / str(job_index)
    out = base / "output"
    if _batch_job_jd_marked_skipped(root, job_index):
        return "jd skipped"
    if (out / "generation_failure.txt").is_file() and not (out / "draft_resume.json").is_file():
        return "failed"
    if (out / "draft_resume.json").is_file():
        confirmed = _batch_confirmed_map().get(str(job_index), False)
        return "finalized" if confirmed else "ready"
    q = st.session_state.get("_batch_gen_queue") or []
    if q and int(q[0]) == job_index:
        return "generating"
    bmf = _read_batch_manifest(root)
    pending = _batch_resume_pending_list(bmf, len(jobs))
    if pending and job_index in pending:
        return "pending"
    return "waiting"


def _activate_review_job(root: Path, job_index: int, jobs: List[JobRow]) -> None:
    """Load draft/JD for Review pane without disturbing the batch generation queue head."""

    st.session_state.review_job_idx = int(job_index)
    if _batch_mode_selected(jobs) or (root / "batch_jobs" / str(job_index)).is_dir():
        _activate_batch_review_job(root, job_index)
    else:
        st.session_state.job_idx = int(job_index)
        out = root / "output"
        out.mkdir(parents=True, exist_ok=True)
        st.session_state._generation_output_dir = str(out.resolve())
        _load_one_on_one_draft_into_session(root)


def _load_one_on_one_draft_into_session(root: Path) -> None:
    """Hydrate session from ``output/`` for 1-on-1 review."""

    out = _generation_output_dir_for_ui(root)
    st.session_state.gauntlet_checkpoint = None
    jd_path = out.parent / "jd.json"
    if not jd_path.is_file():
        jd_path = root / "jd.json"
    if jd_path.is_file():
        try:
            st.session_state.jd = JDSchema.model_validate(json.loads(jd_path.read_text(encoding="utf-8")))
        except Exception:  # noqa: BLE001
            st.session_state.pop("jd", None)
    draft_path = out / "draft_resume.json"
    if not draft_path.is_file():
        return
    try:
        raw = json.loads(draft_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return
    if isinstance(raw, dict) and raw.get("mode") == "docx_template":
        st.session_state.draft_export_document = raw
        st.session_state.template_region_texts = raw.get("regions") or {}
        ph = raw.get("resume_placeholder")
        st.session_state.draft = ResumeContent.model_validate(ph) if ph else None
    else:
        st.session_state.draft_export_document = None
        st.session_state.template_region_texts = None
        st.session_state.draft = ResumeContent.model_validate(raw)
    st.session_state.audit_summary = _audit_rows_from_saved_json(out / "audit.json")
    rev_path = out / "revision_log.json"
    if rev_path.is_file():
        try:
            st.session_state.revision_log = json.loads(rev_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            st.session_state.revision_log = []
    final_cover = out / "final_cover_letter.txt"
    draft_cover = final_cover if final_cover.is_file() else out / "draft_cover_letter.txt"
    if draft_cover.is_file():
        try:
            st.session_state.cover_letter_text = draft_cover.read_text(encoding="utf-8")
        except Exception:  # noqa: BLE001
            st.session_state.cover_letter_text = None
    st.session_state.confirmed = (out / "final_resume.json").is_file()
    st.session_state.cover_letter_confirmed = final_cover.is_file()


def _is_batch_finalize_context(root: Path, jobs: List[JobRow]) -> bool:
    return _batch_mode_selected(jobs) or _batch_has_any_artifacts(root)


def _config_path_display(attr: str) -> Optional[str]:
    cfg = load_config()
    return resolve_path_relative_to_config(getattr(cfg, attr, None))


def _render_config_paths_summary() -> None:
    """Read-only docbuilder.json paths for the control pane."""

    rows = [
        ("jobs_spreadsheet", _config_path_display("jobs_spreadsheet")),
        ("inputs_dir", str(resolve_inputs_dir()) if resolve_inputs_dir() else None),
        ("outputs_dir", str(resolve_outputs_base()) if resolve_outputs_base() else None),
        ("default_batch_docx_template", _configured_default_batch_template_display()),
    ]
    for label, path in rows:
        if path:
            st.markdown(f"- **{label}:** `{path}`")
        else:
            st.markdown(f"- **{label}:** _(not set)_")


def _render_batch_docx_template_settings(root: Path, jobs: List[JobRow]) -> None:
    """Batch DOCX template path and apply/restart actions (control pane)."""

    st.markdown("**Batch DOCX template**")
    cfg_tpl = _configured_default_batch_template_display()
    if cfg_tpl:
        st.caption(f"Default in `docbuilder.json`: `{cfg_tpl}`")
    active_batch_tpl = st.session_state.get("template_docx_path")
    if active_batch_tpl:
        st.caption(f"Active in this run: `{active_batch_tpl}`")
    st.text_input(
        "Template path",
        key="batch_docx_template_disk_path",
        placeholder=cfg_tpl or str(root / "my_template.docx"),
        help="Absolute path or path relative to this run folder. Empty uses the configured default.",
        disabled=_batch_generation_in_progress(),
    )
    pending_tpl = _batch_template_path_for_install(root)
    pending_str = str(pending_tpl.resolve()) if pending_tpl else ""
    applied_src = str(st.session_state.get("batch_template_applied_source") or "")
    template_changed = bool(pending_str and applied_src and pending_str != applied_src)
    if template_changed and not _batch_generation_in_progress():
        st.warning(
            "Template path differs from the last applied template. "
            "Use **Apply template & restart batch** to regenerate all drafts."
        )
    tpl_a, tpl_b, tpl_c = st.columns(3)
    with tpl_a:
        if st.button(
            "Apply template & restart batch",
            key="ctrl_btn_batch_apply_restart_template",
            disabled=_batch_generation_in_progress(),
        ):
            batch_key = _resolve_key()
            if not batch_key:
                st.warning("Add your Gemini API key above before restarting batch.")
            else:
                _restart_batch_with_new_template(root, jobs, batch_key)
    with tpl_b:
        if st.button(
            "Restart batch (same template)",
            key="ctrl_btn_batch_restart_same_template",
            disabled=_batch_generation_in_progress(),
        ):
            key = _resolve_key()
            if key and _start_batch_generation(root, jobs, key, restart=True):
                st.rerun()
    with tpl_c:
        if st.button("Clear template (classic batch)", key="ctrl_btn_batch_clear_template"):
            st.session_state.template_docx_path = None
            st.session_state.template_region_texts = None
            st.session_state.draft_export_document = None
            st.session_state.gauntlet_checkpoint = None
            st.session_state.pop("batch_template_applied_source", None)
            st.success("Batch template cleared. Next batch run uses classic resume generation.")


def _render_one_by_one_docx_template_settings(root: Path) -> None:
    """1-on-1 DOCX template path (control pane)."""

    st.markdown("**1-on-1 DOCX template**")
    st.caption(
        "Used when workflow is **1-on-1**. Copies your `.docx` into this run as "
        "`uploads/template/source.docx`."
    )
    st.text_input(
        "Template path",
        key="docx_template_disk_path",
        placeholder=str(root / "my_template.docx"),
    )
    if st.button("Install template from path", key="ctrl_btn_docx_tpl_disk"):
        raw_path = str(st.session_state.get("docx_template_disk_path") or "").strip()
        resolved = _resolve_docx_path_input(raw_path, workspace_root=root)
        if resolved is None:
            st.error("File not found. Check the path (try absolute path).")
        else:
            ok, msg = _install_docx_template_from_path(resolved, root=root)
            if ok:
                st.session_state.template_docx_path = msg
                st.session_state.gauntlet_checkpoint = None
                cp_path = _generation_output_dir_for_ui(root) / "gauntlet_checkpoint.json"
                if cp_path.exists():
                    cp_path.unlink()
                st.success("Template installed. Return to **Draft workspace** to generate.")
                st.rerun()
            else:
                st.error(msg)
    tpl_str = st.session_state.get("template_docx_path")
    if tpl_str:
        st.caption(f"Active template: `{tpl_str}`")
        if st.button("Clear 1-on-1 template", key="ctrl_btn_clear_docx_tpl"):
            st.session_state.template_docx_path = None
            st.session_state.template_region_texts = None
            st.session_state.draft_export_document = None
            st.session_state.gauntlet_checkpoint = None
            p = root / "uploads" / "template" / "source.docx"
            if p.is_file():
                p.unlink()
            st.rerun()


def _render_generation_inputs_section() -> None:
    """Background notes and structured profile (Control pane)."""

    st.markdown("### Generation inputs")
    st.caption("Used for the next **Generate** or batch job. Set these before starting a run.")
    st.text_area(
        "Anything else about you? (optional)",
        height=88,
        placeholder="e.g. 10 years in fintech, led a team of 5, open to hybrid roles in Austin…",
        key="optional_background_notes",
    )
    st.text_area(
        "Optional extra feedback for next Generate (optional)",
        height=72,
        placeholder="e.g. Prioritize leadership scope, trim repetitive bullets, and keep summary concise.",
        key="optional_extra_feedback",
    )
    with st.expander("Structured details (optional — helps accuracy)", expanded=False):
        st.text_area(
            "Professional summary",
            height=100,
            placeholder="Optional. Leave blank if your documents already describe you.",
            key="summary_input",
        )
        st.text_input(
            "Skills (comma-separated)",
            placeholder="e.g. Python, SQL, stakeholder management",
            key="skills_input",
        )
        st.markdown("**Work history** — optional; one bullet per line.")
        for i in range(_NUM_ROLE_BLOCKS):
            label = "Most recent job" if i == 0 else f"Earlier role {i}"
            with st.expander(label, expanded=False):
                st.text_input("Job title", key=f"exp_{i}_title")
                st.text_input("Company", key=f"exp_{i}_company")
                st.text_area("Bullets (one per line)", key=f"exp_{i}_bullets", height=90)


def _render_knowledge_upload_section(root: Path) -> None:
    st.markdown("### Your documents")
    kb_root, kb_recursive = _knowledge_dir(root)
    if resolve_inputs_dir() is not None:
        st.caption(
            f"Knowledge lives in **`inputs_dir`** on disk (currently `{kb_root}`). "
            "Include past resumes as **`.pdf`**, **`.docx`**, or plain **`.txt` / `.md` / `.csv`**."
        )
    else:
        st.caption(
            "No **`inputs_dir`** in config — files are stored under `runs/.../uploads/kb` for this session."
        )
    uploaded = st.file_uploader(
        "Upload files",
        accept_multiple_files=True,
        help="You can select several files at once.",
    )
    if uploaded:
        for up in uploaded:
            dest = kb_root / Path(up.name).name
            dest.write_bytes(up.getvalue())
        st.success(f"Saved {len(uploaded)} file(s).")
    listed = list_kb_text_files(kb_root, recursive=kb_recursive, max_files=40)
    if listed:
        for p in listed:
            rel = str(p.relative_to(kb_root)) if p.parent != kb_root else p.name
            st.markdown(f"- **{rel}** — *used when generating*")
    elif not listed:
        st.caption("No readable knowledge files yet.")


def _render_draft_resume_body(root: Path, jobs: List[JobRow], review_idx: int) -> None:
    """Section 3: draft preview, logs, audit (Review pane)."""

    st.subheader("3. Your draft resume")
    draft: Optional[ResumeContent] = st.session_state.get("draft")
    if draft is None and not st.session_state.get("draft_export_document"):
        ready = _batch_draft_ready_indices(root, jobs) if _is_batch_finalize_context(root, jobs) else []
        if ready:
            st.info("Select a listing with status **ready** above to load its draft.")
        else:
            st.caption("No draft loaded yet. Generate from **Draft workspace** first.")
        return

    if _batch_generation_in_progress():
        bq = st.session_state.get("_batch_gen_queue") or []
        st.info(
            f"Batch still generating job **{int(bq[0]) + 1 if bq else '?'} of {len(jobs)}**. "
            "You can review and finalize other listings that are already **ready**."
        )

    if draft:
        exp_doc = st.session_state.get("draft_export_document")
        if exp_doc:
            with st.expander("DOCX template snapshot (regions JSON)", expanded=False):
                st.json(exp_doc)
        st.markdown(_resume_markdown(draft))

    glog: Optional[List[str]] = st.session_state.get("gauntlet_progress_log")
    if glog:
        with st.expander(
            "Full review pipeline log (ATS → recruiter → hiring manager → level → formatting)",
            expanded=False,
        ):
            for line in glog:
                st.markdown(f"- {line}")

    bf_sum = st.session_state.get("doc_beautifier_summary")
    if bf_sum:
        with st.expander("Document beautifier (post-review)", expanded=False):
            for line in bf_sum.get("log_lines") or []:
                st.markdown(f"- {line}")

    with st.expander("Changes by review step", expanded=False):
        _render_revision_log_sections(root)

    if st.session_state.audit_summary:
        with st.expander("Quality checks (gauntlet lanes)", expanded=False):
            st.dataframe(st.session_state.audit_summary, hide_index=True, use_container_width=True)


def _render_review_pane(root: Path, jobs: List[JobRow], key: str) -> None:
    st.subheader("Review & finalize")
    if not _review_pane_available(root, jobs):
        st.info("No drafts yet. Use **Draft workspace** to generate a resume, then return here.")
        return

    if "review_job_idx" not in st.session_state:
        ready0 = _batch_draft_ready_indices(root, jobs)
        st.session_state.review_job_idx = ready0[0] if ready0 else int(st.session_state.get("job_idx", 0))

    if _is_batch_finalize_context(root, jobs):
        _render_batch_jd_fetch_failure_banner(root, jobs)
        ready = _batch_draft_ready_indices(root, jobs)
        n_confirmed = sum(1 for i in ready if _batch_confirmed_map().get(str(i)))
        if ready:
            st.caption(f"**{len(ready)}** draft(s) ready · **{n_confirmed}** finalized")
        if _batch_generation_in_progress():
            bq = st.session_state.get("_batch_gen_queue") or []
            st.info(
                f"Batch still running — generating job **{int(bq[0]) + 1} of {len(jobs)}**. "
                "Finalize listings that are already **ready** while others finish."
            )

    labels = [f"{j.company_name} — {j.role_name}" for j in jobs] if jobs else ["Job"]
    if len(jobs) > 1 and _is_batch_finalize_context(root, jobs):
        def _fmt_review_job(i: int) -> str:
            return f"{labels[i]} · {_batch_job_status_label(root, i, jobs)}"

        ready_set = set(_batch_draft_ready_indices(root, jobs))
        pick_options = list(range(len(jobs)))
        default_idx = int(st.session_state.get("review_job_idx", ready[0] if ready else 0))
        picked = st.selectbox(
            "Listing to review",
            pick_options,
            index=min(default_idx, len(jobs) - 1),
            format_func=_fmt_review_job,
            key=f"review_job_picker_{st.session_state.run_id}",
        )
        if picked not in ready_set:
            st.warning("This listing does not have a draft yet. Pick one marked **ready**.")
            review_idx = int(st.session_state.get("review_job_idx", picked))
        else:
            _activate_review_job(root, picked, jobs)
            review_idx = picked
    else:
        review_idx = int(st.session_state.get("job_idx", 0))
        if jobs:
            st.caption(f"**{labels[review_idx]}**")
        _activate_review_job(root, review_idx, jobs)

    if st.session_state.get("jd"):
        with st.expander("What we understood from the posting", expanded=False):
            st.markdown(_jd_markdown(st.session_state.jd))

    if st.session_state.get("draft") is not None or st.session_state.get("draft_export_document"):
        prev_resume_col, prev_cover_col = st.columns(2)
        with prev_resume_col:
            _render_review_word_preview_button(
                root, jobs, review_idx, kind="resume", button_key_suffix="pane"
            )
        with prev_cover_col:
            _render_review_word_preview_button(
                root, jobs, review_idx, kind="cover", button_key_suffix="pane"
            )

    _render_draft_resume_body(root, jobs, review_idx)
    _render_review_word_preview_panels_if_open(root, jobs, review_idx)
    _render_unified_review_finish_section(root, jobs, review_idx, key)


def _render_draft_workspace(
    root: Path,
    jobs: List[JobRow],
    key: str,
    *,
    gen_live: Any = None,
) -> None:
    st.subheader("Draft workspace")
    st.caption(
        "Choose workflow, load job requirements (1-on-1), and start generation. "
        "Review and finalize in **Review & finalize** (sidebar)."
    )

    if getattr(st.session_state, "jobs_load_error", None):
        st.error(f"Could not load job spreadsheet: {st.session_state.jobs_load_error}")
    if not jobs:
        st.info("Add **`jobs_spreadsheet`** to `docbuilder.json`, then refresh.")
        return

    _render_run_recovery_status(root, jobs, key)

    labels = [f"{j.company_name} — {j.role_name}" for j in jobs]
    if len(jobs) > 1:
        st.radio(
            "Workflow",
            ("one_by_one", "batch"),
            format_func=lambda m: (
                "1-on-1 — one listing at a time"
                if m == "one_by_one"
                else "Batch — generate all drafts, then review each"
            ),
            key="workflow_mode",
            horizontal=True,
            disabled=_batch_generation_in_progress(),
        )

    bq_job = st.session_state.get("_batch_gen_queue")
    if bq_job:
        bi = int(bq_job[0])
        st.info(
            f"**Batch generating** job **{bi + 1} of {len(jobs)}** — "
            f"**{jobs[bi].company_name}** — _{jobs[bi].role_name}_."
        )
        ready_n = len(_batch_draft_ready_indices(root, jobs))
        if ready_n:
            st.success(
                f"**{ready_n}** draft(s) ready — open **Review & finalize** in the sidebar to edit and export."
            )
    elif _batch_mode_selected(jobs):
        ready_n = len(_batch_draft_ready_indices(root, jobs))
        if ready_n:
            st.success(f"**{ready_n}** batch draft(s) on disk. Use **Review & finalize** to continue.")

    if not _batch_mode_selected(jobs):
        picked = st.selectbox(
            "Listing",
            range(len(jobs)),
            format_func=lambda i: labels[i],
            index=min(int(st.session_state.job_idx), len(jobs) - 1),
            key=f"draft_job_picker_{st.session_state.run_id}",
        )
        if picked != st.session_state.job_idx:
            st.session_state.job_idx = picked
            st.session_state.jd = None
            st.rerun()
        row = jobs[st.session_state.job_idx]
        st.link_button("Open job posting ↗", row.job_url, use_container_width=True)
        if st.button("Load what the job asks for", type="primary", use_container_width=True):
            with st.spinner("Reading the posting…"):
                try:
                    fetched = fetch_listing_job_text(row.job_url)
                    if not fetched.ok or not fetched.text.strip():
                        raise RuntimeError(fetched.reason or "Could not load job posting")
                    adapter = _create_llm_adapter(key)
                    jd = adapter.extract_jd_from_text(fetched.text)
                    st.session_state.jd = jd
                    persist_jd_json(
                        root,
                        int(st.session_state.job_idx),
                        jd.model_dump_json(indent=2),
                        batch_mode=False,
                    )
                    _touch_run_meta(root, jobs)
                    st.session_state.cover_letter_text = None
                    st.session_state.cover_letter_confirmed = False
                except Exception as e:  # noqa: BLE001
                    st.error(str(e))
                else:
                    st.rerun()
        if st.session_state.get("jd"):
            with st.expander("Extracted job requirements", expanded=False):
                st.markdown(_jd_markdown(st.session_state.jd))

    if _show_batch_multi_job_ui(root, jobs):
        _render_batch_jd_fetch_failure_banner(root, jobs)
        with st.expander("Batch actions", expanded=True):
            _render_rate_limit_preflight()
            active_batch_tpl = st.session_state.get("template_docx_path")
            if active_batch_tpl:
                st.caption(f"Template: `{active_batch_tpl}` (change in **Control pane**)")
            bmf = _read_batch_manifest(root)
            resume_pending = _batch_resume_pending_list(bmf, len(jobs))
            last_err = (bmf or {}).get("last_error")
            detail = _batch_gauntlet_interrupt_detail(root, bmf)
            if detail:
                job_i = _batch_interrupt_job_index(bmf)
                job_note = ""
                if job_i is not None and 0 <= job_i < len(jobs):
                    j = jobs[job_i]
                    job_note = f" (listing **{job_i + 1}**: {j.company_name} — {j.role_name})"
                fast_q = bool(st.session_state.get("fast_quality_mode"))
                cause, google_detail, log_guidance = split_interrupt_detail(detail)
                guidance = log_guidance or gemini_failure_guidance(
                    Exception(f"{cause} {google_detail}"),
                    fast_quality_mode=fast_q,
                    exhausted_retries=True,
                )
                body = f"Batch paused during AI review{job_note}.\n\n**Cause:** {cause}"
                if google_detail:
                    body += f"\n\n**{_provider_api_label()}:** {google_detail}"
                body += (
                    f"\n\n**What to do:** {guidance}\n\n"
                    "- **Resume batch** — retry from the saved checkpoint (keeps drafts already on disk).\n"
                    "- **Regenerate all drafts** — delete **all** saved batch drafts and start every listing over."
                )
                st.warning(body)
            elif last_err:
                st.error(f"Last batch error: `{last_err}`")
            if st.session_state.get("_confirm_regenerate_all_batch"):
                st.warning(
                    "**Regenerate all drafts** deletes every saved batch draft and cover letter in this run, "
                    "then rebuilds all listings from scratch. Listings that already finalized in "
                    "**Review & finalize** are not affected until you regenerate that job."
                )
                reg_yes, reg_no = st.columns(2)
                with reg_yes:
                    if st.button(
                        "Yes — regenerate all drafts",
                        type="primary",
                        use_container_width=True,
                        key="btn_batch_regenerate_confirm",
                    ):
                        if _start_batch_generation(root, jobs, key, restart=True):
                            st.rerun()
                with reg_no:
                    if st.button(
                        "Cancel",
                        use_container_width=True,
                        key="btn_batch_regenerate_cancel",
                    ):
                        st.session_state.pop("_confirm_regenerate_all_batch", None)
                        st.rerun()
            else:
                cba, cbb = st.columns(2)
                with cba:
                    if st.button(
                        "Regenerate all drafts",
                        key="btn_batch_generate_all",
                        disabled=_batch_generation_in_progress(),
                        help="Deletes all saved batch drafts and runs every listing again.",
                    ):
                        st.session_state["_confirm_regenerate_all_batch"] = True
                        st.rerun()
                with cbb:
                    if st.button(
                        "Resume batch",
                        key="btn_batch_resume",
                        disabled=not resume_pending or _batch_generation_in_progress(),
                        help="Continue pending listings; resumes from checkpoint when interrupted.",
                    ):
                        if not _install_batch_template_from_ui(root):
                            st.stop()
                        _render_rate_limit_preflight(prominent=True)
                        if bmf and bmf.get("batch_wall_start_epoch") is not None:
                            st.session_state.batch_wall_start_epoch = float(bmf["batch_wall_start_epoch"])
                        else:
                            _start_batch_wall_clock(root)
                        st.session_state._batch_gen_queue = list(resume_pending)
                        _write_batch_manifest(
                            root,
                            total=len(jobs),
                            completed_through=int(bmf.get("completed_through", -1)) if bmf else -1,
                            failed_at=None,
                            last_error=None,
                            pending_indices=list(resume_pending),
                            batch_wall_start_epoch=bmf.get("batch_wall_start_epoch") if bmf else None,
                            jd_fetch_failures=_manifest_jd_fetch_failures(root),
                        )
                        _touch_run_meta(
                            root,
                            jobs,
                            generation_in_progress=True,
                            generation_paused_by_user=False,
                        )
                        reporter = make_batch_jd_load_reporter(
                            job_index=int(resume_pending[0]),
                            total=len(jobs),
                            live_placeholder=gen_live,
                        )
                        _prime_batch_from_queue_head(root, jobs, key, on_progress=reporter)
                        if st.session_state.get("_batch_gen_queue"):
                            st.session_state["_trigger_batch_single_generate"] = True
                        else:
                            st.error(
                                "Could not resume batch — no listings left in the queue "
                                "(all may have failed to load). See **Batch actions** / job folders for details."
                            )

    if _show_one_by_one_generate_controls(jobs):
        if st.session_state.get("template_docx_path"):
            st.caption(f"DOCX template active — change in **Control pane**.")
        if st.button("Generate resume & cover letter", type="primary", use_container_width=True):
            st.session_state["_trigger_generate_resume"] = True
            st.session_state["_also_generate_cover_letter"] = True
            st.rerun()
        if st.button(
            "Resume DocBeautifier only",
            key="btn_resume_beautifier_draft",
        ):
            st.session_state["_trigger_beautifier_resume"] = True
            st.rerun()

    if not _batch_generation_in_progress() and not _generation_triggers_armed():
        st.caption("Progress appears above while a draft is being built.")


def _generation_triggers_armed() -> bool:
    return bool(
        st.session_state.get("_trigger_generate_resume")
        or st.session_state.get("_trigger_beautifier_resume")
        or st.session_state.get("_trigger_batch_single_generate")
    )


def _bind_progress_logger(progress_ui: GenerationProgressUI, log: List[str]) -> Callable[[str], None]:
    progress_ui.attach_persist_log(log)
    return progress_ui.make_progress_callback()


def _append_progress_summary(progress_ui: GenerationProgressUI, progress_log: List[str]) -> None:
    summary = progress_ui.finish_draft()
    if not progress_log or progress_log[-1] != summary:
        progress_log.append(summary)


def _init_generation_progress(
    live_placeholder: Any,
    jobs: List[JobRow],
    *,
    status_box: Any = None,
    batch_queue: Optional[List[int]] = None,
    resumed_from_checkpoint: bool = False,
    status_label: str = "Building draft…",
) -> GenerationProgressUI:
    reset_llm_usage_session()
    spec = _selected_model_spec()
    apply_model_rate_limits(spec)
    header_parts: List[str] = []
    if batch_queue and jobs:
        cur = min(int(batch_queue[0]), len(jobs) - 1)
        row = jobs[cur]
        header_parts.append(
            format_batch_job_banner(
                job_index=cur,
                total=len(jobs),
                company=row.company_name,
                role=row.role_name,
            )
        )
        action = "resumed" if resumed_from_checkpoint else "started"
        header_parts.append(f"Batch {action} with {format_model_banner(spec)}")
    else:
        header_parts.append(format_model_banner(spec))
    progress_ui = GenerationProgressUI(
        live_placeholder,
        status_box=status_box,
        header="\n".join(header_parts),
        status_label=status_label,
    )
    set_llm_usage_listener(progress_ui.llm_usage_listener)
    progress_ui.set_step("Preparing generation…", trace=True)
    return progress_ui


def _run_pending_generation(
    root: Path,
    jobs: List[JobRow],
    key: str,
    *,
    live_placeholder: Any = None,
    status_box: Any = None,
    status_label: str = "Building draft…",
) -> bool:
    """Run one resume generation step if triggers are set. Returns True if rerun is needed."""

    resume_triggered = st.session_state.pop("_trigger_generate_resume", False)
    beautifier_resume_triggered = st.session_state.pop("_trigger_beautifier_resume", False)
    batch_auto_gen = st.session_state.pop("_trigger_batch_single_generate", False)
    gen = resume_triggered or beautifier_resume_triggered or batch_auto_gen
    if not gen:
        return False

    review_restore: Optional[Tuple[int, Optional[str]]] = None
    if st.session_state.get("app_screen") == "review":
        review_restore = (
            int(st.session_state.get("review_job_idx", st.session_state.get("job_idx", 0))),
            st.session_state.get("_generation_output_dir"),
        )

    st.session_state.pop("gauntlet_progress_log", None)
    st.session_state.pop("doc_beautifier_summary", None)
    bq_now_pre = st.session_state.get("_batch_gen_queue")
    if batch_auto_gen and bq_now_pre:
        cur_skip = int(bq_now_pre[0])
        if _batch_job_jd_marked_skipped(root, cur_skip):
            msg = f"Skipping listing **{cur_skip + 1}** (job description unavailable)…"
            if live_placeholder is not None:
                live_placeholder.markdown(msg)
            elif status_box is not None:
                status_box.markdown(msg)
            _on_batch_job_generation_complete(root, jobs, key, cur_skip)
            return True
        if st.session_state.get("jd") is None:
            reporter = None
            if live_placeholder is not None and bq_now_pre:
                reporter = make_batch_jd_load_reporter(
                    job_index=int(bq_now_pre[0]),
                    total=len(jobs),
                    live_placeholder=live_placeholder,
                )
            _prime_batch_from_queue_head(root, jobs, key, on_progress=reporter)
        if st.session_state.get("jd") is None:
            msg = f"Could not load job requirements for listing **{cur_skip + 1}** — advancing…"
            if live_placeholder is not None:
                live_placeholder.markdown(msg)
            elif status_box is not None:
                status_box.markdown(msg)
            _on_batch_job_generation_complete(root, jobs, key, cur_skip)
            return True
    if not beautifier_resume_triggered:
        clear_generation_resume_files(_generation_output_dir_for_ui(root))
    pipeline_t0 = time.perf_counter()

    resumed_cp = False
    if not beautifier_resume_triggered:
        cp_peek = _generation_output_dir_for_ui(root) / "gauntlet_checkpoint.json"
        resumed_cp = cp_peek.is_file()

    progress_ui = _init_generation_progress(
        live_placeholder,
        jobs,
        status_box=status_box,
        batch_queue=[int(x) for x in bq_now_pre] if bq_now_pre else None,
        resumed_from_checkpoint=resumed_cp,
        status_label=status_label,
    )
    batch_jd_progress = (
        (lambda msg: progress_ui.set_step(msg, trace=True)) if batch_auto_gen else None
    )

    def _on_rate_limit_wait(delay_s: float, message: str) -> None:
        label = "Groq" if "tokens per day" in message.lower() else "API"
        progress_ui.set_step(
            format_rate_limit_wait_step(label=label, delay_s=delay_s),
            trace=True,
        )

    def _finish_generation_run() -> bool:
        set_llm_usage_listener(None)
        set_rate_limit_wait_listener(None)
        return True

    set_rate_limit_wait_listener(_on_rate_limit_wait)

    bq_now = st.session_state.get("_batch_gen_queue")

    def _load_gauntlet_checkpoint() -> Optional[GauntletCheckpoint]:
        checkpoint = st.session_state.get("gauntlet_checkpoint")
        if checkpoint is None:
            cp_file = _generation_output_dir_for_ui(root) / "gauntlet_checkpoint.json"
            if cp_file.is_file():
                try:
                    checkpoint = _checkpoint_from_json(
                        json.loads(cp_file.read_text(encoding="utf-8"))
                    )
                    st.session_state.gauntlet_checkpoint = checkpoint
                except Exception:  # noqa: BLE001
                    checkpoint = None
        return checkpoint

    tpl_path_str = st.session_state.get("template_docx_path")
    docx_tpl_mode = bool(tpl_path_str and Path(tpl_path_str).is_file())
    kb_path, kb_recursive = _knowledge_dir(root)
    jd = st.session_state.get("jd")
    if jd is None and not beautifier_resume_triggered:
        progress_ui.error("Job requirements are not loaded for this listing.")
        st.error(
            "Job requirements missing. Batch will skip this listing if it cannot load a posting."
        )
        if batch_auto_gen and bq_now_pre:
            cur = int(bq_now_pre[0])
            if _batch_job_jd_marked_skipped(root, cur):
                _on_batch_job_generation_complete(root, jobs, key, cur)
                return _finish_generation_run()
            _mark_batch_job_jd_skipped(
                root, cur, "Job requirements not available at generation time"
            )
            _on_batch_job_generation_complete(root, jobs, key, cur)
            return _finish_generation_run()
        return _finish_generation_run()

    if beautifier_resume_triggered:
        out_resume_dir = _generation_output_dir_for_ui(root)
        out_resume_dir.mkdir(parents=True, exist_ok=True)
        snap = load_pending_doc_beautifier_snapshot(out_resume_dir)
        progress_log_br: List[str] = []
        _track_br = _bind_progress_logger(progress_ui, progress_log_br)
        progress_ui.set_step("Running DocBeautifier only (resume from snapshot)…", trace=True)
        if snap is None:
            st.error(
                "No pending DocBeautifier snapshot (`generation_resume.json`). "
                "Run a full **Generate resume & cover letter** first."
            )
            st.stop()
        try:
            adapter = _create_llm_adapter(key)
            fmt = snap.get("format")
            if fmt == "classic":
                out_resume, bf_result = run_pending_doc_beautifier(adapter, snap, progress=_track_br)
                progress_log_br.extend(bf_result.log_lines)
                _append_generate_end_timing(progress_log_br, pipeline_t0, interrupted=False)
                clear_generation_resume_files(out_resume_dir)
                st.session_state.doc_beautifier_summary = bf_result.to_json_dict()
                st.session_state.draft = out_resume
                st.session_state.audit_summary = _audit_rows_from_saved_json(
                    out_resume_dir / "audit.json"
                )
                st.session_state.gauntlet_progress_log = progress_log_br
                st.session_state.gauntlet_checkpoint = None
                st.session_state.confirmed = False
                persist_doc_beautifier_result(out_resume_dir / "doc_beautifier.json", bf_result)
                (out_resume_dir / "draft_resume.json").write_text(
                    out_resume.model_dump_json(indent=2), encoding="utf-8"
                )
                (out_resume_dir / "gauntlet_progress.log").write_text(
                    "\n".join(progress_log_br) + ("\n" if progress_log_br else ""),
                    encoding="utf-8",
                )
                cp_file = out_resume_dir / "gauntlet_checkpoint.json"
                if cp_file.is_file():
                    cp_file.unlink()
                _append_progress_summary(progress_ui, progress_log_br)
                st.success("DocBeautifier finished. Scroll down to review the draft.")
                _completed = _batch_queue_head_index()
                _on_batch_job_generation_complete(
                    root,
                    jobs,
                    key,
                    _completed if _completed is not None else st.session_state.job_idx,
                    on_progress=batch_jd_progress,
                )
            else:
                merged_regions, bf_result = run_pending_doc_beautifier(
                    adapter, snap, progress=_track_br
                )
                progress_log_br.extend(bf_result.log_lines)
                _append_generate_end_timing(progress_log_br, pipeline_t0, interrupted=False)
                clear_generation_resume_files(out_resume_dir)
                resume_ph = ResumeContent.model_validate(snap["post_gauntlet_resume"])
                man_list = [DocxTemplateRegion.model_validate(x) for x in snap["manifest"]]
                st.session_state.draft = resume_ph
                st.session_state.template_region_texts = merged_regions
                st.session_state.draft_export_document = _docx_template_export_dict(
                    resume_ph,
                    merged_regions,
                    manifest=man_list,
                    template_path=snap.get("template_source_path"),
                )
                st.session_state.audit_summary = _audit_rows_from_saved_json(
                    out_resume_dir / "audit.json"
                )
                st.session_state.gauntlet_progress_log = progress_log_br
                st.session_state.gauntlet_checkpoint = None
                st.session_state.confirmed = False
                persist_doc_beautifier_result(out_resume_dir / "doc_beautifier.json", bf_result)
                (out_resume_dir / "draft_resume.json").write_text(
                    json.dumps(st.session_state.draft_export_document, indent=2),
                    encoding="utf-8",
                )
                tpl_fix = snap.get("template_source_path") or st.session_state.get(
                    "template_docx_path"
                )
                if tpl_fix and Path(str(tpl_fix)).is_file():
                    apply_region_text_to_docx(
                        Path(str(tpl_fix)),
                        merged_regions,
                        out_resume_dir / "draft_resume.docx",
                    )
                (out_resume_dir / "gauntlet_progress.log").write_text(
                    "\n".join(progress_log_br) + ("\n" if progress_log_br else ""),
                    encoding="utf-8",
                )
                cp_f2 = out_resume_dir / "gauntlet_checkpoint.json"
                if cp_f2.is_file():
                    cp_f2.unlink()
                st.session_state.doc_beautifier_summary = bf_result.to_json_dict()
                _append_progress_summary(progress_ui, progress_log_br)
                st.success("Draft ready (DOCX template) after DocBeautifier resume.")
                _completed = _batch_queue_head_index()
                _on_batch_job_generation_complete(
                    root,
                    jobs,
                    key,
                    _completed if _completed is not None else st.session_state.job_idx,
                    on_progress=batch_jd_progress,
                )
        except Exception as e:  # noqa: BLE001
            progress_ui.error(str(e))
            st.error(str(e))
            progress_log_br.append(f"**DocBeautifier resume failed:** {e}")
            (out_resume_dir / "gauntlet_progress.log").write_text(
                "\n".join(progress_log_br) + ("\n" if progress_log_br else ""),
                encoding="utf-8",
            )
            return _finish_generation_run()
        return _finish_generation_run()

    if docx_tpl_mode:
        fast_quality = bool(st.session_state.get("fast_quality_mode")) and not beautifier_resume_triggered
        manifest = extract_regions_from_docx(Path(tpl_path_str))
        if not manifest:
            progress_ui.error("Template has no extractable text regions.")
            st.error(
                "DOCX template has no extractable non-empty text regions. "
                "Add body paragraphs or table cells with text."
            )
        else:
            kb_text = read_kb_plaintext_files(kb_path, recursive=kb_recursive)
            notes_free = st.session_state.get("optional_background_notes", "").strip()
            extra_user_feedback = st.session_state.get("optional_extra_feedback", "").strip()
            summary = st.session_state.get("summary_input", "").strip()
            skills_raw = st.session_state.get("skills_input", "")
            skills_list = [x.strip() for x in skills_raw.replace("\n", ",").split(",") if x.strip()]
            roles = _gather_roles_from_session()
            source_truth_parts: List[str] = []
            instruction_parts: List[str] = []
            if kb_text.strip():
                source_truth_parts.append("Knowledge repository text:\n" + kb_text)
            if summary:
                source_truth_parts.append(f"Professional summary (from form):\n{summary}")
            if skills_list:
                source_truth_parts.append("Skills (from form): " + ", ".join(skills_list))
            if roles:
                source_truth_parts.append(
                    "Structured work history (JSON):\n"
                    + json.dumps(
                        [x.model_dump(mode="json") for x in roles],
                        indent=2,
                    )
                )
            if notes_free:
                source_truth_parts.append("User notes:\n" + notes_free)
            if extra_user_feedback:
                instruction_parts.append("Optional extra user feedback:\n" + extra_user_feedback)
            tpl_feedback_hist = st.session_state.get("template_feedback_history") or []
            if tpl_feedback_hist:
                instruction_parts.append(
                    "User feedback to apply in this template draft (latest last):\n"
                    + "\n".join(f"- {x}" for x in tpl_feedback_hist if str(x).strip())
                )
            sys_feedback = _system_feedback_lines()
            if sys_feedback:
                instruction_parts.append(
                    "Automatic agent feedback (from prior review cycles):\n"
                    + "\n".join(f"- {x}" for x in sys_feedback)
                )
            extra_context = (
                "SOURCE OF TRUTH candidate content (uploaded docs, notes, structured profile only; "
                "never the DOCX template):\n"
                + "\n\n".join(source_truth_parts or ["(none)"])
                + "\n\nAdditional instructions / feedback (not source facts):\n"
                + "\n\n".join(instruction_parts or ["(none)"])
            )
            progress_log: List[str] = []
            _track_tpl = _bind_progress_logger(progress_ui, progress_log)

            with st.spinner("Reviewing and improving your DOCX template for this job…"):
                try:
                    adapter = _create_llm_adapter(key)
                    checkpoint = _load_gauntlet_checkpoint()
                    if not _checkpoint_matches_docx_template(checkpoint, docx_template_mode=True):
                        checkpoint = None
                    if checkpoint is None and not source_truth_parts:
                        progress_ui.error(
                            "Add source-of-truth content before using a DOCX template."
                        )
                        st.error(
                            "DOCX template mode needs candidate source content outside the template. "
                            "Add/upload a resume or notes in **Your documents**, write background notes, "
                            "or fill structured details. The template is used only for style and structure."
                        )
                        if st.session_state.get("_batch_gen_queue"):
                            _halt_batch_generation(
                                root, jobs, last_error="missing_source_content"
                            )
                            return _finish_generation_run()
                        st.stop()
                    template_baseline = regions_to_text_map(manifest)
                    initial_map = dict(template_baseline)
                    if checkpoint is not None and checkpoint.template_region_texts is not None:
                        initial_map = dict(checkpoint.template_region_texts)
                        _track_tpl(
                            "Resuming from checkpoint — running **fast-quality** review on saved template text."
                            if fast_quality
                            else "Resuming review pipeline from the last saved checkpoint."
                        )
                    elif checkpoint is None:
                        if not hasattr(adapter, "draft_template_regions"):
                            st.error(
                                "The running app has an older GeminiAdapter loaded. Restart `docbuilder-ui` "
                                "so template batch generation can use the source-of-truth drafting pass."
                            )
                            if st.session_state.get("_batch_gen_queue"):
                                _halt_batch_generation(
                                    root, jobs, last_error="gemini_adapter_outdated"
                                )
                                return _finish_generation_run()
                            st.stop()
                        _track_tpl(
                            "**Template drafting:** replacing sample/template text with a grounded, "
                            "JD-tailored first draft before review."
                        )
                        initial_map = adapter.draft_template_regions(
                            jd,
                            manifest,
                            extra_context=extra_context,
                        )
                    if fast_quality:
                        outcome = run_template_fast_quality_with_hooks(
                            jd,
                            initial_map,
                            manifest,
                            lambda lanes, regions, man, jd_now, phase: adapter.review_template_multi_lane(
                                lanes,
                                regions,
                                man,
                                jd_now,
                                phase,
                                extra_context=extra_context,
                            ),
                            lambda regions, man, jd_now, reviews, phase: adapter.revise_template_regions_from_reviews(
                                regions,
                                man,
                                jd_now,
                                reviews,
                                phase,
                                extra_context=extra_context,
                            ),
                            progress=_track_tpl,
                            template_source_path=str(Path(tpl_path_str).resolve()),
                            baseline_region_texts=template_baseline,
                        )
                    else:
                        outcome = _invoke_template_gauntlet(
                            jd,
                            initial_map,
                            manifest,
                            adapter.as_template_reviewer(extra_context=extra_context),
                            adapter.as_template_builder(extra_context=extra_context),
                            progress=_track_tpl,
                            resume_from=checkpoint,
                            template_source_path=str(Path(tpl_path_str).resolve()),
                        )
                except GauntletInterruptedError as e:
                    st.session_state.gauntlet_checkpoint = e.checkpoint
                    st.session_state.draft = e.checkpoint.resume
                    if (
                        e.checkpoint.template_manifest is not None
                        and e.checkpoint.template_region_texts is not None
                    ):
                        st.session_state.template_region_texts = e.checkpoint.template_region_texts
                        st.session_state.draft_export_document = _docx_template_export_dict(
                            e.checkpoint.resume,
                            e.checkpoint.template_region_texts,
                            manifest=e.checkpoint.template_manifest,
                            template_path=e.checkpoint.template_source_path,
                        )
                        draft_body = json.dumps(st.session_state.draft_export_document, indent=2)
                    else:
                        st.session_state.template_region_texts = None
                        st.session_state.draft_export_document = None
                        draft_body = e.checkpoint.resume.model_dump_json(indent=2)
                    st.session_state.audit_summary = _audit_to_rows(e.checkpoint.audit_trail)
                    st.session_state.doc_beautifier_summary = None
                    _fast_q = bool(st.session_state.get("fast_quality_mode"))
                    progress_log.extend(
                        format_gauntlet_interrupt_log_lines(e, fast_quality_mode=_fast_q)
                    )
                    _append_generate_end_timing(progress_log, pipeline_t0, interrupted=True)
                    st.session_state.gauntlet_progress_log = progress_log
                    out = _generation_output_dir_for_ui(root)
                    out.mkdir(parents=True, exist_ok=True)
                    (out / "draft_resume.json").write_text(draft_body, encoding="utf-8")
                    if (
                        e.checkpoint.template_region_texts is not None
                        and tpl_path_str
                        and Path(tpl_path_str).is_file()
                    ):
                        apply_region_text_to_docx(
                            Path(tpl_path_str),
                            e.checkpoint.template_region_texts,
                            out / "draft_resume.docx",
                        )
                    (out / "gauntlet_checkpoint.json").write_text(
                        json.dumps(_checkpoint_to_json(e.checkpoint), indent=2),
                        encoding="utf-8",
                    )
                    (out / "gauntlet_progress.log").write_text(
                        "\n".join(progress_log) + ("\n" if progress_log else ""),
                        encoding="utf-8",
                    )
                    if st.session_state.get("_batch_gen_queue"):
                        cur_i = int(st.session_state._batch_gen_queue[0])
                        _batch_fail_inflight(
                            root,
                            jobs,
                            last_error=_gauntlet_interrupt_last_error(e, fast_quality_mode=_fast_q),
                        )
                        st.warning(
                            _batch_interrupt_inline_message(
                                cur_i, jobs, e, fast_quality_mode=_fast_q
                            )
                        )
                        return _finish_generation_run()
                    st.warning(
                        "**Checkpoint saved.** The model stopped after retries.\n\n"
                        f"**What to do:** {gemini_failure_guidance(e, fast_quality_mode=_fast_q, exhausted_retries=True)}\n\n"
                        "Click **Resume from checkpoint** below, or scroll up and use "
                        "**Generate resume & cover letter**."
                    )
                    if st.button(
                        "Resume from checkpoint",
                        type="primary",
                        use_container_width=True,
                        key="resume_after_interrupt_tpl",
                    ):
                        st.session_state["_trigger_generate_resume"] = True
                except Exception as e:  # noqa: BLE001
                    _out_x = _generation_output_dir_for_ui(root)
                    _out_x.mkdir(parents=True, exist_ok=True)
                    write_gauntlet_failure_note(
                        _out_x, error_message=str(e), step="template_review_gauntlet"
                    )
                    progress_ui.error(str(e))
                    st.error(str(e))
                    if st.session_state.get("_batch_gen_queue"):
                        cur_i = int(st.session_state._batch_gen_queue[0])
                        st.warning(
                            f"Batch job **{cur_i + 1} of {len(jobs)}** failed — continuing with the next listing."
                        )
                        _batch_skip_failed_job_and_continue(
                            root, jobs, key, cur_i, last_error=str(e)
                        )
                        return _finish_generation_run()
                else:
                    out = _generation_output_dir_for_ui(root)
                    out.mkdir(parents=True, exist_ok=True)
                    persist_gauntlet_draft_and_audit(
                        out,
                        outcome,
                        docx_template_mode=True,
                        template_docx_path=Path(tpl_path_str),
                    )
                    if fast_quality:
                        _append_generate_end_timing(progress_log, pipeline_t0, interrupted=False)
                        clear_generation_resume_files(out)
                        merged_regions = outcome.template_region_texts or {}
                        st.session_state.doc_beautifier_summary = {
                            "ran": False,
                            "skipped_reason": "fast_quality_mode",
                            "log_lines": [
                                "Skipped DocBeautifier because fast quality mode already ran final level/format verification."
                            ],
                        }
                        st.session_state.draft = outcome.final_resume
                        st.session_state.template_region_texts = merged_regions
                        st.session_state.draft_export_document = _docx_template_export_dict(
                            outcome.final_resume,
                            merged_regions,
                            manifest=outcome.template_manifest or [],
                            template_path=outcome.template_source_path,
                        )
                        st.session_state.audit_summary = _audit_to_rows(outcome.audit_trail)
                        _set_revision_log_from_outcome(outcome)
                        st.session_state.gauntlet_progress_log = progress_log
                        st.session_state.gauntlet_checkpoint = None
                        st.session_state.confirmed = False
                        draft_ok = json.dumps(st.session_state.draft_export_document, indent=2)
                        (out / "draft_resume.json").write_text(draft_ok, encoding="utf-8")
                        if merged_regions and tpl_path_str:
                            apply_region_text_to_docx(
                                Path(tpl_path_str),
                                merged_regions,
                                out / "draft_resume.docx",
                            )
                        (out / "gauntlet_progress.log").write_text(
                            "\n".join(progress_log) + ("\n" if progress_log else ""),
                            encoding="utf-8",
                        )
                        cp_file = out / "gauntlet_checkpoint.json"
                        if cp_file.exists():
                            cp_file.unlink()
                        _append_progress_summary(progress_ui, progress_log)
                        _after_draft_ready(
                            root,
                            jobs,
                            key,
                            st.session_state.job_idx,
                            success_message="Draft ready (fast DOCX template mode). Scroll down to review.",
                            on_batch_advance=batch_jd_progress,
                        )
                    else:
                        try:
                            merged_regions, bf_result = run_doc_beautifier_phase_template(
                                adapter,
                                jd,
                                outcome.template_region_texts or {},
                                outcome.template_manifest or manifest,
                                kb_context=kb_text,
                                seed_resume_json=json.dumps(initial_map, indent=2),
                                extra_context=extra_context,
                                progress=_track_tpl,
                            )
                        except Exception as bf_exc:  # noqa: BLE001
                            write_pending_doc_beautifier_resume(
                                out,
                                jd=jd,
                                error_message=str(bf_exc),
                                kb_context=kb_text,
                                seed_resume_json=json.dumps(initial_map, indent=2),
                                fmt="docx_template",
                                post_gauntlet_resume=outcome.final_resume,
                                region_texts=outcome.template_region_texts or {},
                                manifest=list(outcome.template_manifest or manifest),
                                template_source_path=str(Path(tpl_path_str).resolve()),
                                extra_context=extra_context,
                            )
                            progress_log.append(f"**DocBeautifier failed:** {bf_exc}")
                            _append_generate_end_timing(progress_log, pipeline_t0, interrupted=True)
                            st.session_state.draft = outcome.final_resume
                            st.session_state.template_region_texts = outcome.template_region_texts
                            st.session_state.draft_export_document = _docx_template_export_dict(
                                outcome.final_resume,
                                outcome.template_region_texts or {},
                                manifest=outcome.template_manifest or manifest,
                                template_path=outcome.template_source_path,
                            )
                            st.session_state.audit_summary = _audit_to_rows(outcome.audit_trail)
                            _set_revision_log_from_outcome(outcome)
                            st.session_state.doc_beautifier_summary = {
                                "ran": False,
                                "skipped_reason": "doc_beautifier_failed",
                                "error": str(bf_exc),
                                "log_lines": [],
                            }
                            st.session_state.gauntlet_progress_log = progress_log
                            (out / "gauntlet_progress.log").write_text(
                                "\n".join(progress_log) + ("\n" if progress_log else ""),
                                encoding="utf-8",
                            )
                            progress_ui.error(f"Stopped at DocBeautifier: {bf_exc}")
                            st.warning(
                                "**Gauntlet finished; DocBeautifier failed.** "
                                "Your **post-gauntlet** draft is saved under `output/draft_resume.json` "
                                "and described in `generation_failure.txt`. "
                                "Use **Resume DocBeautifier only** above, then click **Generate**."
                            )
                            if st.button(
                                "Resume DocBeautifier only",
                                type="primary",
                                use_container_width=True,
                                key="resume_bf_after_fail_tpl",
                            ):
                                st.session_state["_trigger_beautifier_resume"] = True
                        else:
                            progress_log.extend(bf_result.log_lines)
                            _append_generate_end_timing(progress_log, pipeline_t0, interrupted=False)
                            clear_generation_resume_files(out)
                            st.session_state.doc_beautifier_summary = bf_result.to_json_dict()
                            st.session_state.draft = outcome.final_resume
                            st.session_state.template_region_texts = merged_regions
                            st.session_state.draft_export_document = _docx_template_export_dict(
                                outcome.final_resume,
                                merged_regions,
                                manifest=outcome.template_manifest or [],
                                template_path=outcome.template_source_path,
                            )
                            st.session_state.audit_summary = _audit_to_rows(outcome.audit_trail)
                            _set_revision_log_from_outcome(outcome)
                            st.session_state.gauntlet_progress_log = progress_log
                            st.session_state.gauntlet_checkpoint = None
                            st.session_state.confirmed = False
                            persist_doc_beautifier_result(out / "doc_beautifier.json", bf_result)
                            draft_ok = json.dumps(st.session_state.draft_export_document, indent=2)
                            (out / "draft_resume.json").write_text(draft_ok, encoding="utf-8")
                            if merged_regions and tpl_path_str:
                                apply_region_text_to_docx(
                                    Path(tpl_path_str),
                                    merged_regions,
                                    out / "draft_resume.docx",
                                )
                            (out / "gauntlet_progress.log").write_text(
                                "\n".join(progress_log) + ("\n" if progress_log else ""),
                                encoding="utf-8",
                            )
                            cp_file = out / "gauntlet_checkpoint.json"
                            if cp_file.exists():
                                cp_file.unlink()
                            _append_progress_summary(progress_ui, progress_log)
                            _after_draft_ready(
                                root,
                                jobs,
                                key,
                                st.session_state.job_idx,
                                success_message="Draft ready (DOCX template mode). Scroll down to review.",
                                on_batch_advance=batch_jd_progress,
                            )
    else:
        st.session_state.template_region_texts = None
        st.session_state.draft_export_document = None
        kb_text = read_kb_plaintext_files(kb_path, recursive=kb_recursive)
        notes_free = st.session_state.get("optional_background_notes", "").strip()
        extra_user_feedback = st.session_state.get("optional_extra_feedback", "").strip()
        summary = st.session_state.get("summary_input", "").strip()
        skills_raw = st.session_state.get("skills_input", "")
        skills_list = [x.strip() for x in skills_raw.replace("\n", ",").split(",") if x.strip()]
        roles = _gather_roles_from_session()

        extras: List[str] = []
        if summary:
            extras.append(f"Professional summary (from form):\n{summary}")
        if skills_list:
            extras.append("Skills (from form): " + ", ".join(skills_list))
        form_blob = "\n\n".join(extras)
        user_background = notes_free
        if form_blob:
            user_background = (
                f"{form_blob}\n\n{user_background}".strip() if user_background else form_blob
            )
        sys_feedback = _system_feedback_lines()
        if sys_feedback:
            sys_blob = "Automatic agent feedback:\n" + "\n".join(f"- {x}" for x in sys_feedback)
            user_background = (
                f"{user_background}\n\n{sys_blob}".strip() if user_background else sys_blob
            )
        if extra_user_feedback:
            user_background = (
                f"{user_background}\n\nOptional extra user feedback:\n{extra_user_feedback}".strip()
                if user_background
                else f"Optional extra user feedback:\n{extra_user_feedback}"
            )

        has_structured = roles is not None
        has_kb = bool(kb_text.strip())
        has_user_text = bool(user_background.strip())

        resume: Optional[ResumeContent] = None
        if has_structured:
            resume = ResumeContent(
                summary=summary or None,
                skills=skills_list,
                experience=roles,
            )
        elif has_kb or has_user_text:
            progress_ui.set_step("Building an initial draft from your documents…", trace=True)
            with st.spinner("Building a first draft from your documents and notes…"):
                try:
                    adapter = _create_llm_adapter(key)
                    resume = adapter.synthesize_resume_from_sources(
                        jd,
                        kb_context=kb_text,
                        user_background=user_background if has_user_text else "(Use repository text only.)",
                    )
                except Exception as e:  # noqa: BLE001
                    progress_ui.error(str(e))
                    st.error(str(e))
        else:
            progress_ui.error(
                "Add knowledge files, notes, or structured work history first."
            )
            st.error(
                "Add at least one readable file (.txt, .md, or .csv) under **Your documents**, "
                "or write something in **Anything else about you?** "
                "You can also fill **Structured details** with at least one complete job."
            )

        if resume is not None:
            progress_log: List[str] = []
            _track = _bind_progress_logger(progress_ui, progress_log)

            with st.spinner("Reviewing and improving your resume for this job (may take a minute)…"):
                try:
                    adapter = _create_llm_adapter(key)
                    checkpoint = _load_gauntlet_checkpoint()
                    if not _checkpoint_matches_docx_template(checkpoint, docx_template_mode=False):
                        checkpoint = None
                    fast_quality = bool(st.session_state.get("fast_quality_mode"))
                    if checkpoint is not None:
                        resume = checkpoint.resume.model_copy(deep=True)
                    if fast_quality:
                        outcome = run_fast_quality_with_hooks(
                            jd,
                            resume,
                            adapter.review_resume_multi_lane,
                            adapter.revise_resume_from_reviews,
                            progress=_track,
                        )
                    else:
                        outcome = _invoke_gauntlet(
                            jd,
                            resume,
                            adapter.as_reviewer(),
                            adapter.as_builder(),
                            progress=_track,
                            resume_from=checkpoint,
                        )
                except GauntletInterruptedError as e:
                    st.session_state.gauntlet_checkpoint = e.checkpoint
                    st.session_state.draft = e.checkpoint.resume
                    st.session_state.audit_summary = _audit_to_rows(e.checkpoint.audit_trail)
                    st.session_state.doc_beautifier_summary = None
                    _fast_q = bool(st.session_state.get("fast_quality_mode"))
                    progress_log.extend(
                        format_gauntlet_interrupt_log_lines(e, fast_quality_mode=_fast_q)
                    )
                    _append_generate_end_timing(progress_log, pipeline_t0, interrupted=True)
                    st.session_state.gauntlet_progress_log = progress_log
                    out = _generation_output_dir_for_ui(root)
                    out.mkdir(parents=True, exist_ok=True)
                    (out / "draft_resume.json").write_text(
                        e.checkpoint.resume.model_dump_json(indent=2),
                        encoding="utf-8",
                    )
                    (out / "gauntlet_checkpoint.json").write_text(
                        json.dumps(_checkpoint_to_json(e.checkpoint), indent=2),
                        encoding="utf-8",
                    )
                    (out / "gauntlet_progress.log").write_text(
                        "\n".join(progress_log) + ("\n" if progress_log else ""),
                        encoding="utf-8",
                    )
                    if st.session_state.get("_batch_gen_queue"):
                        cur_i = int(st.session_state._batch_gen_queue[0])
                        _batch_fail_inflight(
                            root,
                            jobs,
                            last_error=_gauntlet_interrupt_last_error(e, fast_quality_mode=_fast_q),
                        )
                        st.warning(
                            _batch_interrupt_inline_message(
                                cur_i, jobs, e, fast_quality_mode=_fast_q
                            )
                        )
                        return _finish_generation_run()
                    st.warning(
                        "**Checkpoint saved.** The model stopped after retries.\n\n"
                        f"**What to do:** {gemini_failure_guidance(e, fast_quality_mode=_fast_q, exhausted_retries=True)}\n\n"
                        "Click **Resume from checkpoint** below, or scroll up and use "
                        "**Generate resume & cover letter**."
                    )
                    if st.button(
                        "Resume from checkpoint",
                        type="primary",
                        use_container_width=True,
                        key="resume_after_interrupt_classic",
                    ):
                        st.session_state["_trigger_generate_resume"] = True
                except Exception as e:  # noqa: BLE001
                    _out_g = _generation_output_dir_for_ui(root)
                    _out_g.mkdir(parents=True, exist_ok=True)
                    write_gauntlet_failure_note(
                        _out_g, error_message=str(e), step="classic_review_gauntlet"
                    )
                    progress_ui.error(str(e))
                    st.error(str(e))
                    if st.session_state.get("_batch_gen_queue"):
                        cur_i = int(st.session_state._batch_gen_queue[0])
                        st.warning(
                            f"Batch job **{cur_i + 1} of {len(jobs)}** failed — continuing with the next listing."
                        )
                        _batch_skip_failed_job_and_continue(
                            root, jobs, key, cur_i, last_error=str(e)
                        )
                        return _finish_generation_run()
                else:
                    out = _generation_output_dir_for_ui(root)
                    out.mkdir(parents=True, exist_ok=True)
                    persist_gauntlet_draft_and_audit(
                        out,
                        outcome,
                        docx_template_mode=False,
                        template_docx_path=None,
                    )
                    if bool(st.session_state.get("fast_quality_mode")):
                        _append_generate_end_timing(progress_log, pipeline_t0, interrupted=False)
                        clear_generation_resume_files(out)
                        st.session_state.doc_beautifier_summary = {
                            "ran": False,
                            "skipped_reason": "fast_quality_mode",
                            "log_lines": [
                                "Skipped DocBeautifier because fast quality mode already ran final level/format verification."
                            ],
                        }
                        st.session_state.draft = outcome.final_resume
                        st.session_state.audit_summary = _audit_to_rows(outcome.audit_trail)
                        _set_revision_log_from_outcome(outcome)
                        st.session_state.gauntlet_progress_log = progress_log
                        st.session_state.gauntlet_checkpoint = None
                        st.session_state.confirmed = False
                        (out / "draft_resume.json").write_text(
                            outcome.final_resume.model_dump_json(indent=2),
                            encoding="utf-8",
                        )
                        (out / "gauntlet_progress.log").write_text(
                            "\n".join(progress_log) + ("\n" if progress_log else ""),
                            encoding="utf-8",
                        )
                        cp_file = out / "gauntlet_checkpoint.json"
                        if cp_file.exists():
                            cp_file.unlink()
                        _append_progress_summary(progress_ui, progress_log)
                        _after_draft_ready(
                            root,
                            jobs,
                            key,
                            st.session_state.job_idx,
                            success_message=(
                                "Draft ready (fast quality mode). Scroll down to read it, or add feedback."
                            ),
                            on_batch_advance=batch_jd_progress,
                        )
                    else:
                        try:
                            out_resume, bf_result = run_doc_beautifier_phase(
                                adapter,
                                jd,
                                outcome.final_resume,
                                kb_context=kb_text,
                                seed_resume_json=resume.model_dump_json(indent=2),
                                progress=_track,
                            )
                        except Exception as bf_exc:  # noqa: BLE001
                            write_pending_doc_beautifier_resume(
                                out,
                                jd=jd,
                                error_message=str(bf_exc),
                                kb_context=kb_text,
                                seed_resume_json=resume.model_dump_json(indent=2),
                                fmt="classic",
                                post_gauntlet_resume=outcome.final_resume,
                            )
                            progress_log.append(f"**DocBeautifier failed:** {bf_exc}")
                            _append_generate_end_timing(progress_log, pipeline_t0, interrupted=True)
                            st.session_state.draft = outcome.final_resume
                            st.session_state.audit_summary = _audit_to_rows(outcome.audit_trail)
                            _set_revision_log_from_outcome(outcome)
                            st.session_state.doc_beautifier_summary = {
                                "ran": False,
                                "skipped_reason": "doc_beautifier_failed",
                                "error": str(bf_exc),
                                "log_lines": [],
                            }
                            st.session_state.gauntlet_progress_log = progress_log
                            (out / "gauntlet_progress.log").write_text(
                                "\n".join(progress_log) + ("\n" if progress_log else ""),
                                encoding="utf-8",
                            )
                            progress_ui.error(f"Stopped at DocBeautifier: {bf_exc}")
                            st.warning(
                                "**Gauntlet finished; DocBeautifier failed.** "
                                "Post-gauntlet draft is in `output/draft_resume.json`. "
                                "See `generation_failure.txt`. Use **Resume DocBeautifier only**, then **Generate**."
                            )
                            if st.button(
                                "Resume DocBeautifier only",
                                type="primary",
                                use_container_width=True,
                                key="resume_bf_after_fail_classic",
                            ):
                                st.session_state["_trigger_beautifier_resume"] = True
                        else:
                            progress_log.extend(bf_result.log_lines)
                            _append_generate_end_timing(progress_log, pipeline_t0, interrupted=False)
                            clear_generation_resume_files(out)
                            st.session_state.doc_beautifier_summary = bf_result.to_json_dict()
                            st.session_state.draft = out_resume
                            st.session_state.audit_summary = _audit_to_rows(outcome.audit_trail)
                            _set_revision_log_from_outcome(outcome)
                            st.session_state.gauntlet_progress_log = progress_log
                            st.session_state.gauntlet_checkpoint = None
                            st.session_state.confirmed = False
                            persist_doc_beautifier_result(out / "doc_beautifier.json", bf_result)
                            (out / "draft_resume.json").write_text(
                                out_resume.model_dump_json(indent=2),
                                encoding="utf-8",
                            )
                            (out / "gauntlet_progress.log").write_text(
                                "\n".join(progress_log) + ("\n" if progress_log else ""),
                                encoding="utf-8",
                            )
                            cp_file = out / "gauntlet_checkpoint.json"
                            if cp_file.exists():
                                cp_file.unlink()
                            _append_progress_summary(progress_ui, progress_log)
                            _after_draft_ready(
                                root,
                                jobs,
                                key,
                                st.session_state.job_idx,
                                success_message="Draft ready. Scroll down to read it, or add feedback.",
                                on_batch_advance=batch_jd_progress,
                            )
    if review_restore is not None:
        ridx, _ = review_restore
        _activate_review_job(root, ridx, jobs)
    return _finish_generation_run()


def _render_control_pane(root: Path, jobs: List[JobRow]) -> None:
    """Settings and template configuration outside the draft workflow."""

    st.subheader("Control pane")
    st.caption(
        "Configure API access, templates, export names, knowledge files, and generation inputs. "
        "Use **Draft workspace** to generate and **Review & finalize** to edit exports."
    )

    if _batch_generation_in_progress():
        st.info("Batch generation is running. You can adjust settings; some controls are locked.")

    st.markdown("### API & review pipeline")
    model_options = [m.id for m in FREE_MODELS]
    st.selectbox(
        "LLM model (free tier)",
        options=model_options,
        format_func=lambda mid: get_model_spec_or_default(mid).selectbox_label(),
        key="llm_model_select",
        on_change=_on_llm_model_select_changed,
        help="Selection is saved automatically. Rate limits are typical free-tier caps — confirm yours in Google AI Studio or Groq console.",
    )
    _model_spec = _selected_model_spec()
    apply_model_rate_limits(_model_spec)
    pref_path = preferences_path()
    st.caption(f"Saved to `{pref_path}` · file: `{saved_llm_model_id() or _model_spec.id}`")
    st.caption(
        f"**Active:** {_model_spec.label} · {_model_spec.limits_summary()} · "
        f"enforced min gap **{_model_spec.effective_min_interval_s():.1f}s** (~"
        f"{_model_spec.rps_approx:.2f} RPS)."
    )
    _rl = _rate_limit_usage_snapshot_for_active_model()
    st.caption(format_rate_limit_usage_line(_rl))
    if _model_spec.notes:
        st.caption(_model_spec.notes)
    st.text_input(
        "Gemini API key",
        type="password",
        key="gemini_key_input",
        help="Google AI Studio key (Gemini models), or set GEMINI_API_KEY / GOOGLE_API_KEY on the server.",
    )
    st.text_input(
        "Groq API key",
        type="password",
        key="groq_key_input",
        help="console.groq.com key (Llama models), or set GROQ_API_KEY on the server.",
    )
    st.checkbox(
        "Fast quality mode",
        value=True,
        key="fast_quality_mode",
        help=(
            "Runs ATS, recruiter, and hiring-manager reviews together with one consolidated revision. "
            "Skips the slower DocBeautifier pass. Also used when resuming from a checkpoint."
        ),
    )
    st.caption(
        "Review caps (env): "
        f"**{max_review_iterations}** rounds per lane · "
        f"**{max_formatter_review_iterations}** formatter rounds "
        "(override with `DOCBUILDER_MAX_REVIEW_ITERATIONS`, `DOCBUILDER_MAX_FORMATTER_ITERATIONS`)."
    )

    st.divider()
    st.markdown("### Appearance")
    st.selectbox(
        "Panel background (draft columns)",
        options=list(_PANEL_BG_STREAMLIT_OPTIONS),
        format_func=lambda x: _PANEL_BG_STREAMLIT_LABELS[x],
        key="panel_bg_sel",
    )

    st.divider()
    st.markdown("### Export file names")
    _ensure_export_stem_defaults_in_session()
    st.caption(
        "Defaults from `docbuilder.json` → `export_defaults` "
        f"(resume: `{_configured_resume_save_stem()}`, cover: `{_configured_cover_save_stem()}`)."
    )
    st.text_input("Resume base name (no extension)", key="final_resume_save_stem")
    st.text_input("Cover letter base name (no extension)", key="final_cover_letter_save_stem")

    st.divider()
    _render_generation_inputs_section()
    _render_knowledge_upload_section(root)

    st.divider()
    st.markdown("### DOCX templates")
    if len(jobs) > 1:
        _render_batch_docx_template_settings(root, jobs)
        st.divider()
    _render_one_by_one_docx_template_settings(root)

    st.divider()
    st.markdown("### Project paths (`docbuilder.json`)")
    _render_config_paths_summary()
    st.caption("Edit `docbuilder.json` in the repo (or set `DOCBUILDER_CONFIG`) to change these paths.")

    st.divider()
    st.markdown("### Workspace")
    st.caption(f"Current run folder: `{root}`")
    if st.button("Start a new workspace", key="ctrl_btn_new_workspace"):
        for k in list(st.session_state.keys()):
            del st.session_state[k]
        st.rerun()
    if _batch_generation_in_progress():
        if st.button("Unlock job picker", key="ctrl_btn_unlock_job_picker"):
            st.session_state.pop("_batch_gen_queue", None)
            st.session_state.pop("_trigger_batch_single_generate", None)
            st.rerun()


def main() -> None:
    load_env_dotfiles()
    _sync_llm_model_from_prefs()

    st.set_page_config(
        page_title="DocBuilder",
        layout="wide",
        page_icon="📄",
        initial_sidebar_state="expanded",
    )

    if "panel_bg_sel" not in st.session_state:
        st.session_state.panel_bg_sel = _PANEL_BG_STREAMLIT_DEFAULT

    st.markdown(
        """
        <style>
        div[data-testid="stVerticalBlock"] > div:has(div.block-container) { max-width: 1400px; }
        h1 { font-weight: 600; letter-spacing: -0.02em; }
        .stAlert { border-radius: 8px; }
        </style>
        """,
        unsafe_allow_html=True,
    )

    if "run_id" not in st.session_state:
        cfg = load_config(force_reload=True)
        path = resolve_path_relative_to_config(cfg.jobs_spreadsheet)
        st.session_state.job_rows = []
        spreadsheet_path_str: Optional[str] = None
        if path is not None and path.is_file():
            spreadsheet_path_str = str(path.resolve())
            try:
                st.session_state.job_rows = load_job_rows(path)
            except Exception as e:  # noqa: BLE001
                st.session_state.jobs_load_error = str(e)
        st.session_state.jobs_spreadsheet_path = spreadsheet_path_str

        init_jobs: List[JobRow] = st.session_state.job_rows
        latest_run = find_latest_matching_run(init_jobs) if init_jobs else None
        recovered = False
        if latest_run is not None and init_jobs:
            mismatch = spreadsheet_matches_run(
                latest_run,
                init_jobs,
                spreadsheet_path=spreadsheet_path_str,
            )
            if mismatch:
                st.session_state.spreadsheet_mismatch_error = mismatch
                st.session_state.run_id = new_run_id()
                st.session_state.ws = ensure_run_workspace(None, st.session_state.run_id)
            else:
                st.session_state.run_id = latest_run.name
                st.session_state.ws = ensure_run_workspace(None, st.session_state.run_id)
                st.session_state._run_recovered = True
                recovered = True
                meta = read_run_meta(latest_run) or {}
                wf = meta.get("workflow_mode")
                if wf in ("one_by_one", "batch"):
                    st.session_state.workflow_mode = wf
                    st.session_state._prev_workflow_mode = wf
        else:
            st.session_state.run_id = new_run_id()
            st.session_state.ws = ensure_run_workspace(None, st.session_state.run_id)

        st.session_state.job_idx = 0
        st.session_state.jd = None
        st.session_state.draft = None
        st.session_state.audit_summary = None
        st.session_state.gauntlet_checkpoint = None
        st.session_state.template_docx_path = None
        st.session_state.template_region_texts = None
        st.session_state.draft_export_document = None
        st.session_state.confirmed = False
        if "workflow_mode" not in st.session_state:
            st.session_state.workflow_mode = "one_by_one"
        if "_prev_workflow_mode" not in st.session_state:
            st.session_state._prev_workflow_mode = st.session_state.workflow_mode
        st.session_state.app_screen = "draft"
        st.session_state.review_job_idx = 0
        default_batch_tpl = _configured_default_batch_template_display()
        if default_batch_tpl:
            st.session_state.batch_docx_template_disk_path = default_batch_tpl
        st.session_state.final_resume_save_stem = _configured_resume_save_stem()
        st.session_state.cover_letter_text = None
        st.session_state.cover_letter_confirmed = False
        st.session_state.final_cover_letter_save_stem = _configured_cover_save_stem()
        st.session_state.last_final_cover_path = None
        st.session_state.last_final_cover_docx_path = None
        st.session_state.last_final_cover_export_stem = None

        if init_jobs and not st.session_state.get("spreadsheet_mismatch_error"):
            root_init = st.session_state.ws.root
            _touch_run_meta(root_init, init_jobs)
            if recovered:
                batch_mode = _is_batch_context_for_jobs(root_init, init_jobs)
                summary = summarize_run_status(root_init, init_jobs, batch_mode=batch_mode)
                if summary.pending_finalize:
                    st.session_state.app_screen = "review"
                    idx = first_review_job_index(root_init, init_jobs, batch_mode=batch_mode)
                    if idx is not None:
                        st.session_state.review_job_idx = idx
    workspace: RunWorkspace = st.session_state.ws
    root: Path = workspace.root
    jobs: List[JobRow] = st.session_state.job_rows

    if st.session_state.get("spreadsheet_mismatch_error"):
        st.error(st.session_state.spreadsheet_mismatch_error)
        st.info("Use **Control pane → Start a new workspace** after fixing the spreadsheet, then reload this page.")
        st.stop()

    with st.sidebar:
        st.header("Navigation")
        if "app_screen" not in st.session_state:
            st.session_state.app_screen = "draft"
        review_label = _review_sidebar_label(root, jobs)
        st.radio(
            "View",
            ("draft", "review", "controls"),
            format_func=lambda s: {
                "draft": "Draft workspace",
                "review": review_label,
                "controls": "Control pane",
            }[s],
            key="app_screen",
        )
        if _batch_generation_in_progress():
            st.caption("Batch is generating — switch to **Review** for ready drafts.")
        if _review_pane_available(root, jobs) and st.session_state.get("app_screen") != "review":
            st.caption(f"**{review_label}** is available.")

    st.title("Build a tailored resume & cover letter")
    st.markdown(
        "Use **Control pane** for settings and knowledge files, **Draft workspace** to generate, "
        "and **Review & finalize** to edit drafts and export Word files."
    )

    key = _resolve_key()

    _reconcile_batch_session(root, jobs)
    if key:
        _sync_batch_generation_job(root, jobs, key)

    if st.session_state.get("app_screen") == "controls":
        _execute_pending_generation(root, jobs, key)
        _render_control_pane(root, jobs)
        _apply_streamlit_panel_colors(_streamlit_panel_bg_hex(st.session_state.get("panel_bg_sel")))
        st.divider()
        out_base = resolve_outputs_base()
        out_note = (
            f" · Configured resume output base: `{out_base}` (files go under `<company>/`)"
            if out_base
            else ""
        )
        st.caption(f"Run workspace: `{root}`{out_note}.")
        return

    if not key:
        spec = _selected_model_spec()
        if spec.provider == "groq":
            st.warning(
                "Add your **Groq API key** in **Control pane** "
                "or set `GROQ_API_KEY` on the machine running this app."
            )
        else:
            st.warning(
                "Add your **Gemini API key** in **Control pane** "
                "or set `GEMINI_API_KEY` on the machine running this app."
            )
        st.stop()

    if "workflow_mode" not in st.session_state:
        st.session_state.workflow_mode = "one_by_one"
    _ensure_export_stem_defaults_in_session()

    screen = st.session_state.get("app_screen", "draft")
    gen_live = None
    if screen != "review":
        st.markdown("#### Generation status")
        gen_live = st.empty()
        if not _generation_triggers_armed() and not _batch_generation_in_progress():
            _render_idle_generation_status(gen_live)
        st.caption(f"Active LLM: {_active_llm_status_line()}")
    if screen == "review":
        if not _review_pane_available(root, jobs):
            st.info("No drafts available yet. Generate from **Draft workspace** first.")
        else:
            _render_review_pane(root, jobs, key)
    else:
        _render_draft_workspace(root, jobs, key, gen_live=gen_live)

    _execute_pending_generation(root, jobs, key, gen_live=gen_live)

    if screen != "review":
        _render_batch_stalled_warning_if_needed(root)

    _apply_streamlit_panel_colors(_streamlit_panel_bg_hex(st.session_state.get("panel_bg_sel")))

    st.divider()
    out_base = resolve_outputs_base()
    out_note = (
        f" · Configured resume output base: `{out_base}` (files go under `<company>/`)"
        if out_base
        else ""
    )
    st.caption(f"Run workspace: `{root}`{out_note}. Not a substitute for proofreading.")


if __name__ == "__main__":
    main()
