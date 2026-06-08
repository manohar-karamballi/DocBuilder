"""FastAPI application: sessions, KB, JD ingest, gauntlet, feedback, export."""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any, Callable, Dict, Optional

from fastapi import FastAPI, File, Header, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from docbuilder.config import load_config, resolve_inputs_dir, resolve_path_relative_to_config
from docbuilder.evaluation.schemas import (
    ExperienceEntry,
    JDSchema,
    JobRow,
    LaneReviewResult,
    ResumeBullet,
    ResumeContent,
)
from docbuilder.ingest import fetch_url_text, load_job_rows
from docbuilder.ingest.kb_read import list_kb_text_files, read_kb_plaintext_files
from docbuilder.llm import GeminiAdapter
from docbuilder.llm.env_keys import api_key_from_env
from docbuilder.llm.gemini_errors import format_gauntlet_interrupt_log_lines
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
    write_pending_doc_beautifier_resume,
)
from docbuilder.pipeline.orchestrator import (
    AuditEntry,
    GauntletCheckpoint,
    GauntletInterruptedError,
    run_gauntlet_with_hooks,
    run_template_gauntlet_with_hooks,
)
from docbuilder.template.docx_regions import (
    DocxTemplateRegion,
    apply_region_text_to_docx,
    extract_regions_from_docx,
    regions_to_text_map,
)
from docbuilder.cover_letter.context import gather_profile_text_for_cover_letter, jd_text_for_cover_letter
from docbuilder.apply.documents import resolve_apply_document_paths
from docbuilder.apply.runner import close_apply_browser, run_job_application
from docbuilder.export.cover_letter_docx import cover_letter_text_to_docx_bytes
from docbuilder.storage.cover_letter_paths import default_cover_letter_stem, write_final_cover_letter_files
from docbuilder.storage.resume_paths import sanitize_output_stem, write_final_resume_files
from docbuilder.storage.run_workspace import RunWorkspace, ensure_run_workspace, new_run_id

_sessions: dict[str, "SessionState"] = {}


def _invoke_template_gauntlet(
    jd: JDSchema,
    initial_region_texts: Dict[str, str],
    manifest: list[DocxTemplateRegion],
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


def _default_seed_resume() -> ResumeContent:
    return ResumeContent(
        summary="Replace with your professional summary.",
        skills=[],
        experience=[
            ExperienceEntry(
                title="Your title",
                company="Your company",
                bullets=[
                    ResumeBullet(
                        text="Quantified achievement (e.g. improved reliability by 40%).",
                        metrics=[],
                    )
                ],
            )
        ],
    )


def _kb_dir(ws: RunWorkspace) -> Path:
    d = ws.uploads / "kb"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _api_kb_write_root(ws: RunWorkspace) -> Path:
    """Persistent ``inputs_dir`` when set; else per-session ``uploads/kb``."""

    inp = resolve_inputs_dir()
    if inp is not None:
        inp.mkdir(parents=True, exist_ok=True)
        return inp
    return _kb_dir(ws)


@dataclass
class SessionState:
    id: str
    workspace: RunWorkspace
    job_rows: list[JobRow]
    selected_job_index: int = 0
    jd: Optional[JDSchema] = None
    seed_resume: Optional[ResumeContent] = None
    draft_resume: Optional[ResumeContent] = None
    draft_export_document: Optional[dict] = None
    versions: list[tuple[str, ResumeContent, str]] = field(default_factory=list)
    last_audit: list[dict] = field(default_factory=list)
    gauntlet_progress: list[str] = field(default_factory=list)
    gauntlet_checkpoint: Optional[GauntletCheckpoint] = None
    template_docx_path: Optional[str] = None
    template_region_texts: Optional[dict[str, str]] = None
    beautifier_summary: Optional[dict] = None
    generation_resume: Optional[dict] = None
    confirmed: bool = False
    cover_letter_text: Optional[str] = None
    cover_letter_confirmed: bool = False
    last_final_cover_stem: Optional[str] = None
    apply_status: Optional[dict] = None
    last_error: Optional[str] = None


def _resolve_gemini_key(x_gemini_api_key: Optional[str]) -> str:
    if x_gemini_api_key and x_gemini_api_key.strip():
        return x_gemini_api_key.strip()
    k = api_key_from_env()
    if k:
        return k
    raise HTTPException(
        status_code=400,
        detail="Missing API key: set X-Gemini-Api-Key header or GEMINI_API_KEY / GOOGLE_API_KEY.",
    )


def _selected_job_row(s: SessionState) -> Optional[JobRow]:
    if not s.job_rows or s.selected_job_index >= len(s.job_rows):
        return None
    return s.job_rows[s.selected_job_index]


def _list_kb_relative_paths(ws: RunWorkspace) -> list[str]:
    root = _api_kb_write_root(ws)
    if not root.is_dir():
        return []
    paths = list_kb_text_files(root, recursive=True, max_files=200)
    out: list[str] = []
    for p in paths:
        try:
            rel = p.relative_to(root)
            out.append(str(rel).replace("\\", "/"))
        except ValueError:
            out.append(p.name)
    return sorted(out)


def _session_or_404(session_id: str) -> SessionState:
    s = _sessions.get(session_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return s


def _audit_to_json(audit) -> list[dict]:  # type: ignore[no-untyped-def]
    out = []
    for e in audit:
        out.append(
            {
                "lane": e.lane,
                "attempt_number": e.attempt_number,
                "lane_passed_rubric": e.lane_passed_rubric,
                "review": e.review.model_dump(mode="json"),
            }
        )
    return out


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


def _clear_checkpoint_file(ws: RunWorkspace) -> None:
    cp_file = ws.output / "gauntlet_checkpoint.json"
    if cp_file.exists():
        cp_file.unlink()


def _checkpoint_matches_docx_template(cp: Optional[GauntletCheckpoint], *, docx_template_mode: bool) -> bool:
    if cp is None:
        return False
    has_tm = cp.template_manifest is not None
    return has_tm == docx_template_mode


def _docx_template_export_dict(
    resume: ResumeContent,
    regions: Dict[str, str],
    *,
    manifest: Optional[list[DocxTemplateRegion]] = None,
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


class SelectJobBody(BaseModel):
    index: int = Field(ge=0)


class ReviseBody(BaseModel):
    feedback: str = Field(min_length=1)


class CoverLetterReviseBody(BaseModel):
    feedback: str = Field(min_length=1)


class SeedResumeBody(BaseModel):
    resume: Optional[ResumeContent] = None


class ApplyBody(BaseModel):
    headless: bool = Field(
        default=False,
        description="When false (default), opens a visible browser for review before submit.",
    )


def _cors_params() -> dict:
    """
    Browser uploads (multipart) from the Vite dev server or another port need CORS on the API.

    Default: allow any origin with credentials disabled — valid CORS combo and fine when the API
    binds to loopback (see ``run()``). Override with comma-separated ``DOCBUILDER_CORS_ORIGINS``
    (then credentials are enabled for that explicit list).
    """

    raw = os.environ.get("DOCBUILDER_CORS_ORIGINS", "").strip()
    if raw:
        origins = [x.strip() for x in raw.split(",") if x.strip()]
        if origins:
            return {
                "allow_origins": origins,
                "allow_credentials": True,
                "allow_methods": ["*"],
                "allow_headers": ["*"],
            }
    return {
        "allow_origins": ["*"],
        "allow_credentials": False,
        "allow_methods": ["*"],
        "allow_headers": ["*"],
    }


app = FastAPI(title="DocBuilder API", version="0.1.0")
app.add_middleware(CORSMiddleware, **_cors_params())


def _session_public(s: SessionState) -> dict:
    job = None
    if s.job_rows and 0 <= s.selected_job_index < len(s.job_rows):
        job = s.job_rows[s.selected_job_index].model_dump(mode="json")
    return {
        "id": s.id,
        "jobs": [j.model_dump(mode="json") for j in s.job_rows],
        "selected_job_index": s.selected_job_index,
        "selected_job": job,
        "jd": s.jd.model_dump(mode="json") if s.jd else None,
        "seed_resume": s.seed_resume.model_dump(mode="json") if s.seed_resume else None,
        "draft_resume": s.draft_resume.model_dump(mode="json") if s.draft_resume else None,
        "draft_export_document": s.draft_export_document,
        "docx_template_path": s.template_docx_path,
        "versions": [{"label": lab, "resume": r.model_dump(mode="json"), "at": ts} for lab, r, ts in s.versions],
        "last_audit": s.last_audit,
        "gauntlet_progress": list(getattr(s, "gauntlet_progress", [])),
        "has_checkpoint": s.gauntlet_checkpoint is not None,
        "confirmed": s.confirmed,
        "cover_letter_text": s.cover_letter_text,
        "cover_letter_confirmed": s.cover_letter_confirmed,
        "last_final_cover_stem": s.last_final_cover_stem,
        "apply_status": getattr(s, "apply_status", None),
        "last_error": s.last_error,
        "kb_files": _list_kb_relative_paths(s.workspace),
        "beautifier_summary": getattr(s, "beautifier_summary", None),
        "generation_resume": getattr(s, "generation_resume", None),
    }


@app.post("/api/sessions")
def create_session() -> dict:
    cfg = load_config(force_reload=True)
    sid = new_run_id()
    ws = ensure_run_workspace(None, sid)
    jobs_path = resolve_path_relative_to_config(cfg.jobs_spreadsheet)
    job_rows: list[JobRow] = []
    if jobs_path is not None and jobs_path.is_file():
        job_rows = load_job_rows(jobs_path)
    state = SessionState(id=sid, workspace=ws, job_rows=job_rows, seed_resume=_default_seed_resume())
    _sessions[sid] = state
    return _session_public(state)


@app.get("/api/sessions/{session_id}")
def get_session(session_id: str) -> dict:
    return _session_public(_session_or_404(session_id))


@app.post("/api/sessions/{session_id}/select-job")
def select_job(session_id: str, body: SelectJobBody) -> dict:
    s = _session_or_404(session_id)
    if not s.job_rows:
        raise HTTPException(status_code=400, detail="No jobs loaded (configure jobs_spreadsheet in docbuilder.json)")
    if body.index >= len(s.job_rows):
        raise HTTPException(status_code=400, detail="Invalid job index")
    s.selected_job_index = body.index
    s.gauntlet_checkpoint = None
    s.cover_letter_text = None
    s.cover_letter_confirmed = False
    s.last_final_cover_stem = None
    _clear_checkpoint_file(s.workspace)
    s.last_error = None
    return _session_public(s)


@app.post("/api/sessions/{session_id}/fetch-jd")
async def fetch_jd(
    session_id: str,
    x_gemini_api_key: Annotated[Optional[str], Header(alias="X-Gemini-Api-Key")] = None,
) -> dict:
    s = _session_or_404(session_id)
    if not s.job_rows or s.selected_job_index >= len(s.job_rows):
        raise HTTPException(status_code=400, detail="Select a job first")
    url = s.job_rows[s.selected_job_index].job_url
    key = _resolve_gemini_key(x_gemini_api_key)

    def _work() -> JDSchema:
        text = fetch_url_text(url)
        adapter = GeminiAdapter(api_key=key)
        return adapter.extract_jd_from_text(text)

    try:
        s.jd = await asyncio.to_thread(_work)
        s.gauntlet_checkpoint = None
        s.cover_letter_text = None
        s.cover_letter_confirmed = False
        s.last_final_cover_stem = None
        _clear_checkpoint_file(s.workspace)
        s.last_error = None
    except Exception as e:  # noqa: BLE001
        s.last_error = str(e)
        raise HTTPException(status_code=502, detail=str(e)) from e
    return _session_public(s)


@app.post("/api/sessions/{session_id}/seed-resume")
def seed_resume(session_id: str, body: SeedResumeBody) -> dict:
    s = _session_or_404(session_id)
    s.seed_resume = body.resume if body.resume is not None else _default_seed_resume()
    s.draft_resume = None
    s.draft_export_document = None
    s.template_region_texts = None
    s.versions.clear()
    s.last_audit.clear()
    s.gauntlet_checkpoint = None
    _clear_checkpoint_file(s.workspace)
    s.confirmed = False
    s.last_error = None
    return _session_public(s)


@app.get("/api/sessions/{session_id}/kb")
def list_kb(session_id: str) -> dict:
    s = _session_or_404(session_id)
    root = _api_kb_write_root(s.workspace)
    files = []
    if root.is_dir():
        for p in sorted(root.rglob("*")):
            if p.is_file():
                try:
                    rel = str(p.relative_to(root)).replace("\\", "/")
                except ValueError:
                    rel = p.name
                files.append({"name": rel, "size": p.stat().st_size})
    return {"files": files}


def _safe_kb_destination(kb: Path, filename: Optional[str]) -> Path:
    """Resolve a write path strictly under ``kb`` (basename only; allows ``..`` inside names like ``v1..2``)."""

    raw = (filename or "upload").strip() or "upload"
    name = Path(raw).name
    if not name or name in (".", ".."):
        raise HTTPException(status_code=400, detail="Invalid filename")
    name = "".join(c for c in name if ord(c) >= 0x20).strip() or "upload"
    kb_resolved = kb.resolve()
    dest = (kb_resolved / name).resolve()
    try:
        dest.relative_to(kb_resolved)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid filename path") from None
    return dest


@app.post("/api/sessions/{session_id}/kb/upload")
async def upload_kb(
    session_id: str,
    file: UploadFile = File(...),
) -> dict:
    s = _session_or_404(session_id)
    kb = _api_kb_write_root(s.workspace)
    kb.mkdir(parents=True, exist_ok=True)
    dest = _safe_kb_destination(kb, file.filename)
    name = dest.name
    try:
        content = await file.read()
        dest.write_bytes(content)
    except OSError as e:
        raise HTTPException(
            status_code=500,
            detail=f"Could not save file (permissions or disk): {e}",
        ) from e
    s.last_error = None
    return {"ok": True, "name": name}


@app.post("/api/sessions/{session_id}/docx-template")
async def upload_docx_template(
    session_id: str,
    file: UploadFile = File(...),
) -> dict:
    """Upload a ``.docx`` whose layout is preserved during generate/export (region text patches only)."""

    s = _session_or_404(session_id)
    raw = (file.filename or "").strip()
    raw_lower = raw.lower()
    if not raw_lower.endswith(".docx"):
        # Backward-compatible behavior: treat non-docx here as normal KB/sample-resume upload.
        kb = _api_kb_write_root(s.workspace)
        kb.mkdir(parents=True, exist_ok=True)
        dest = _safe_kb_destination(kb, file.filename)
        try:
            dest.write_bytes(await file.read())
        except OSError as e:
            raise HTTPException(status_code=500, detail=str(e)) from e
        s.last_error = None
        return {
            "ok": True,
            "mode": "kb_fallback",
            "name": dest.name,
            "detail": "Non-.docx upload was saved as knowledge/sample-resume file.",
        }
    dest_dir = s.workspace.uploads / "template"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / "source.docx"
    try:
        dest.write_bytes(await file.read())
    except OSError as e:
        raise HTTPException(status_code=500, detail=str(e)) from e
    s.template_docx_path = str(dest.resolve())
    s.gauntlet_checkpoint = None
    _clear_checkpoint_file(s.workspace)
    s.draft_resume = None
    s.draft_export_document = None
    s.template_region_texts = None
    s.confirmed = False
    s.last_error = None
    return _session_public(s)


@app.delete("/api/sessions/{session_id}/docx-template")
def delete_docx_template(session_id: str) -> dict:
    s = _session_or_404(session_id)
    s.template_docx_path = None
    s.template_region_texts = None
    s.draft_export_document = None
    p = s.workspace.uploads / "template" / "source.docx"
    if p.is_file():
        p.unlink()
    s.gauntlet_checkpoint = None
    _clear_checkpoint_file(s.workspace)
    s.last_error = None
    return _session_public(s)


@app.post("/api/sessions/{session_id}/generate")
async def generate(
    session_id: str,
    x_gemini_api_key: Annotated[Optional[str], Header(alias="X-Gemini-Api-Key")] = None,
) -> dict:
    s = _session_or_404(session_id)
    if s.jd is None:
        raise HTTPException(status_code=400, detail="Fetch JD first")
    seed = s.seed_resume or _default_seed_resume()
    checkpoint = s.gauntlet_checkpoint
    if checkpoint is None:
        cp_file = s.workspace.output / "gauntlet_checkpoint.json"
        if cp_file.is_file():
            try:
                checkpoint = _checkpoint_from_json(json.loads(cp_file.read_text(encoding="utf-8")))
                s.gauntlet_checkpoint = checkpoint
            except Exception:  # noqa: BLE001
                checkpoint = None
    docx_tpl_mode = bool(s.template_docx_path and Path(s.template_docx_path).is_file())
    if not _checkpoint_matches_docx_template(checkpoint, docx_template_mode=docx_tpl_mode):
        checkpoint = None
    key = _resolve_gemini_key(x_gemini_api_key)

    def _work():
        wall0 = time.perf_counter()
        adapter = GeminiAdapter(api_key=key)
        lines: list[str] = []

        def track(msg: str) -> None:
            lines.append(msg)

        kb_root = _api_kb_write_root(s.workspace)
        kb_text = read_kb_plaintext_files(kb_root, recursive=True) if kb_root.is_dir() else ""
        default_seed = _default_seed_resume()
        user_seed = seed if seed and seed != default_seed else None
        seed_text = seed.model_dump_json(indent=2) if seed else ""
        user_seed_text = user_seed.model_dump_json(indent=2) if user_seed else ""

        try:
            if docx_tpl_mode:
                tpl = Path(s.template_docx_path or "")
                manifest = extract_regions_from_docx(tpl)
                if not manifest:
                    raise ValueError(
                        "DOCX template has no extractable non-empty text regions "
                        "(add body paragraphs or table cells with text)."
                    )
                if checkpoint is None and not kb_text.strip() and not user_seed_text.strip():
                    raise ValueError(
                        "DOCX template mode needs source-of-truth candidate content outside the template. "
                        "Upload knowledge docs or provide a non-default seed resume. The template is used only "
                        "for style and structure."
                    )
                extra_context = (
                    "SOURCE OF TRUTH candidate content (uploaded docs / user-provided seed only; "
                    "never the DOCX template):\n"
                    f"Knowledge repository text:\n{kb_text or '(none)'}\n\n"
                    f"User-provided seed resume JSON:\n{user_seed_text or '(none)'}"
                )
                initial_map = regions_to_text_map(manifest)
                if checkpoint is None:
                    if not hasattr(adapter, "draft_template_regions"):
                        raise RuntimeError(
                            "The running app has an older GeminiAdapter loaded. Restart the server so DOCX "
                            "template generation can use the source-of-truth drafting pass."
                        )
                    track(
                        "**Template drafting:** replacing sample/template text with a grounded, "
                        "JD-tailored first draft before review."
                    )
                    initial_map = adapter.draft_template_regions(
                        s.jd,
                        manifest,
                        extra_context=extra_context,
                    )
                outcome = _invoke_template_gauntlet(
                    s.jd,
                    initial_map,
                    manifest,
                    adapter.as_template_reviewer(extra_context=extra_context),
                    adapter.as_template_builder(extra_context=extra_context),
                    progress=track,
                    resume_from=checkpoint,
                    template_source_path=str(tpl.resolve()),
                )
                out_dir = s.workspace.output
                out_dir.mkdir(parents=True, exist_ok=True)
                persist_gauntlet_draft_and_audit(
                    out_dir,
                    outcome,
                    docx_template_mode=True,
                    template_docx_path=tpl,
                )
                try:
                    merged, bf_result = run_doc_beautifier_phase_template(
                        adapter,
                        s.jd,
                        outcome.template_region_texts or {},
                        outcome.template_manifest or manifest,
                        kb_context=kb_text,
                        seed_resume_json=seed_text,
                        extra_context=extra_context,
                        progress=track,
                    )
                except Exception as bf_exc:  # noqa: BLE001
                    write_pending_doc_beautifier_resume(
                        out_dir,
                        jd=s.jd,
                        error_message=str(bf_exc),
                        kb_context=kb_text,
                        seed_resume_json=seed_text,
                        fmt="docx_template",
                        post_gauntlet_resume=outcome.final_resume,
                        region_texts=outcome.template_region_texts or {},
                        manifest=list(outcome.template_manifest or manifest),
                        template_source_path=str(tpl.resolve()),
                        extra_context=extra_context,
                    )
                    lines.append(f"**DocBeautifier failed:** {bf_exc}")
                    lines.append(
                        f"**Elapsed (partial — gauntlet done):** **{time.perf_counter() - wall0:.1f}s**"
                    )
                    return ("beautifier_failed", outcome, lines, bf_exc)
                outcome.template_region_texts = merged
            else:
                outcome = _invoke_gauntlet(
                    s.jd,
                    seed,
                    adapter.as_reviewer(),
                    adapter.as_builder(),
                    progress=track,
                    resume_from=checkpoint,
                )
                out_dir = s.workspace.output
                out_dir.mkdir(parents=True, exist_ok=True)
                persist_gauntlet_draft_and_audit(
                    out_dir,
                    outcome,
                    docx_template_mode=False,
                    template_docx_path=None,
                )
                try:
                    updated_resume, bf_result = run_doc_beautifier_phase(
                        adapter,
                        s.jd,
                        outcome.final_resume,
                        kb_context=kb_text,
                        seed_resume_json=seed_text,
                        progress=track,
                    )
                except Exception as bf_exc:  # noqa: BLE001
                    write_pending_doc_beautifier_resume(
                        out_dir,
                        jd=s.jd,
                        error_message=str(bf_exc),
                        kb_context=kb_text,
                        seed_resume_json=seed_text,
                        fmt="classic",
                        post_gauntlet_resume=outcome.final_resume,
                    )
                    lines.append(f"**DocBeautifier failed:** {bf_exc}")
                    lines.append(
                        f"**Elapsed (partial — gauntlet done):** **{time.perf_counter() - wall0:.1f}s**"
                    )
                    return ("beautifier_failed", outcome, lines, bf_exc)
                outcome.final_resume = updated_resume

            lines.append(
                f"**End-to-end wall time (API generate):** **{time.perf_counter() - wall0:.1f}s**"
            )
            return ("ok", outcome, lines, bf_result)
        except GauntletInterruptedError as e:
            lines.extend(format_gauntlet_interrupt_log_lines(e))
            lines.append(
                f"**Elapsed before interrupt (API generate):** **{time.perf_counter() - wall0:.1f}s**"
            )
            e.gauntlet_progress_lines = lines  # type: ignore[attr-defined]
            raise

    try:
        pack = await asyncio.to_thread(_work)
        out_dir = s.workspace.output
        if pack[0] == "beautifier_failed":
            _, outcome, progress_lines, bf_exc = pack
            gr_path = out_dir / "generation_resume.json"
            s.generation_resume = (
                json.loads(gr_path.read_text(encoding="utf-8")) if gr_path.is_file() else None
            )
            s.draft_resume = outcome.final_resume
            if outcome.template_region_texts is not None and outcome.template_manifest is not None:
                s.template_region_texts = outcome.template_region_texts
                s.draft_export_document = _docx_template_export_dict(
                    outcome.final_resume,
                    outcome.template_region_texts,
                    manifest=outcome.template_manifest,
                    template_path=outcome.template_source_path,
                )
            else:
                s.template_region_texts = None
                s.draft_export_document = None
            ts = datetime.now(timezone.utc).isoformat()
            s.versions.append(("gauntlet_only", outcome.final_resume, ts))
            s.last_audit = _audit_to_json(outcome.audit_trail)
            s.gauntlet_checkpoint = None
            _clear_checkpoint_file(s.workspace)
            s.confirmed = False
            s.beautifier_summary = {
                "ran": False,
                "skipped_reason": "doc_beautifier_failed",
                "error": str(bf_exc),
                "log_lines": [],
            }
            s.last_error = f"DocBeautifier failed after gauntlet: {bf_exc}"
            s.gauntlet_progress = progress_lines
            (out_dir / "gauntlet_progress.log").write_text(
                "\n".join(progress_lines) + ("\n" if progress_lines else ""),
                encoding="utf-8",
            )
            (out_dir / "audit.json").write_text(json.dumps(s.last_audit, indent=2), encoding="utf-8")
            return _session_public(s)

        _, outcome, progress_lines, bf_result = pack
        s.generation_resume = None
        s.draft_resume = outcome.final_resume
        if outcome.template_region_texts is not None and outcome.template_manifest is not None:
            s.template_region_texts = outcome.template_region_texts
            s.draft_export_document = _docx_template_export_dict(
                outcome.final_resume,
                outcome.template_region_texts,
                manifest=outcome.template_manifest,
                template_path=outcome.template_source_path,
            )
            draft_json_body = json.dumps(s.draft_export_document, indent=2)
        else:
            s.template_region_texts = None
            s.draft_export_document = None
            draft_json_body = outcome.final_resume.model_dump_json(indent=2)
        s.gauntlet_progress = progress_lines
        ts = datetime.now(timezone.utc).isoformat()
        s.versions.append(("gauntlet", outcome.final_resume, ts))
        s.last_audit = _audit_to_json(outcome.audit_trail)
        s.gauntlet_checkpoint = None
        _clear_checkpoint_file(s.workspace)
        s.confirmed = False
        s.last_error = None
        s.beautifier_summary = bf_result.to_json_dict()
        clear_generation_resume_files(out_dir)
        persist_doc_beautifier_result(out_dir / "doc_beautifier.json", bf_result)
        (out_dir / "draft_resume.json").write_text(draft_json_body, encoding="utf-8")
        if (
            outcome.template_region_texts is not None
            and s.template_docx_path
            and Path(s.template_docx_path).is_file()
        ):
            apply_region_text_to_docx(
                Path(s.template_docx_path),
                outcome.template_region_texts,
                out_dir / "draft_resume.docx",
            )
        (out_dir / "audit.json").write_text(json.dumps(s.last_audit, indent=2), encoding="utf-8")
        (out_dir / "gauntlet_progress.log").write_text(
            "\n".join(progress_lines) + ("\n" if progress_lines else ""),
            encoding="utf-8",
        )
        progress_lines.append("Generating tailored cover letter…")
        cover_err = await asyncio.to_thread(_generate_cover_letter_sync, s, key)
        if cover_err:
            progress_lines.append(f"**Cover letter:** {cover_err}")
            s.last_error = cover_err
        else:
            progress_lines.append("**Cover letter:** draft ready.")
        s.gauntlet_progress = progress_lines
        (out_dir / "gauntlet_progress.log").write_text(
            "\n".join(progress_lines) + ("\n" if progress_lines else ""),
            encoding="utf-8",
        )
    except GauntletInterruptedError as e:
        s.gauntlet_checkpoint = e.checkpoint
        s.draft_resume = e.checkpoint.resume
        if (
            e.checkpoint.template_manifest is not None
            and e.checkpoint.template_region_texts is not None
        ):
            s.template_region_texts = e.checkpoint.template_region_texts
            s.draft_export_document = _docx_template_export_dict(
                e.checkpoint.resume,
                e.checkpoint.template_region_texts,
                manifest=e.checkpoint.template_manifest,
                template_path=e.checkpoint.template_source_path,
            )
            draft_interrupt_body = json.dumps(s.draft_export_document, indent=2)
        else:
            s.template_region_texts = None
            s.draft_export_document = None
            draft_interrupt_body = e.checkpoint.resume.model_dump_json(indent=2)
        s.last_audit = _audit_to_json(e.checkpoint.audit_trail)
        s.beautifier_summary = None
        partial = getattr(e, "gauntlet_progress_lines", None)
        lines = list(partial) if partial is not None else [*getattr(s, "gauntlet_progress", []), str(e)]
        s.gauntlet_progress = lines
        s.last_error = str(e)
        out_dir = s.workspace.output
        (out_dir / "draft_resume.json").write_text(draft_interrupt_body, encoding="utf-8")
        if (
            e.checkpoint.template_region_texts is not None
            and s.template_docx_path
            and Path(s.template_docx_path).is_file()
        ):
            apply_region_text_to_docx(
                Path(s.template_docx_path),
                e.checkpoint.template_region_texts,
                out_dir / "draft_resume.docx",
            )
        (out_dir / "audit.json").write_text(json.dumps(s.last_audit, indent=2), encoding="utf-8")
        (out_dir / "gauntlet_progress.log").write_text(
            "\n".join(lines) + ("\n" if lines else ""),
            encoding="utf-8",
        )
        (out_dir / "gauntlet_checkpoint.json").write_text(
            json.dumps(_checkpoint_to_json(e.checkpoint), indent=2),
            encoding="utf-8",
        )
        raise HTTPException(
            status_code=503,
            detail=(
                "Model unavailable after retry attempts. Please click Generate again; "
                "the run will resume from the last checkpoint."
            ),
        ) from e
    except Exception as e:  # noqa: BLE001
        s.last_error = str(e)
        raise HTTPException(status_code=502, detail=str(e)) from e
    return _session_public(s)


@app.post("/api/sessions/{session_id}/resume-doc-beautifier")
async def resume_doc_beautifier(
    session_id: str,
    x_gemini_api_key: Annotated[Optional[str], Header(alias="X-Gemini-Api-Key")] = None,
) -> dict:
    """Continue from a saved post-gauntlet snapshot after DocBeautifier failed (see ``generation_resume.json``)."""

    s = _session_or_404(session_id)
    if s.jd is None:
        raise HTTPException(status_code=400, detail="Fetch JD first")
    snap = load_pending_doc_beautifier_snapshot(s.workspace.output)
    if snap is None:
        raise HTTPException(
            status_code=400,
            detail="No pending DocBeautifier snapshot. Run generate first or check output/generation_resume.json.",
        )
    key = _resolve_gemini_key(x_gemini_api_key)

    def _work():
        lines: list[str] = []

        def track(msg: str) -> None:
            lines.append(msg)

        adapter = GeminiAdapter(api_key=key)
        merged_or_resume, bf_result = run_pending_doc_beautifier(adapter, snap, progress=track)
        return merged_or_resume, bf_result, lines

    try:
        merged_or_resume, bf_result, progress_lines = await asyncio.to_thread(_work)
    except Exception as e:  # noqa: BLE001
        s.last_error = str(e)
        raise HTTPException(status_code=502, detail=str(e)) from e

    clear_generation_resume_files(s.workspace.output)
    fmt = snap.get("format")
    out_dir = s.workspace.output
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).isoformat()

    if fmt == "docx_template":
        resume_ph = ResumeContent.model_validate(snap["post_gauntlet_resume"])
        regions = merged_or_resume  # type: ignore[assignment]
        man_list = [DocxTemplateRegion.model_validate(x) for x in snap["manifest"]]
        s.draft_resume = resume_ph
        s.template_region_texts = regions
        s.draft_export_document = _docx_template_export_dict(
            resume_ph,
            regions,
            manifest=man_list,
            template_path=snap.get("template_source_path"),
        )
        draft_body = json.dumps(s.draft_export_document, indent=2)
        if s.template_docx_path and Path(s.template_docx_path).is_file():
            apply_region_text_to_docx(
                Path(s.template_docx_path),
                regions,
                out_dir / "draft_resume.docx",
            )
    else:
        s.template_region_texts = None
        s.draft_export_document = None
        s.draft_resume = merged_or_resume  # type: ignore[assignment]
        draft_body = s.draft_resume.model_dump_json(indent=2)

    s.versions.append(("doc_beautifier_resume", s.draft_resume, ts))
    s.gauntlet_progress = progress_lines
    s.last_audit = []
    audit_path = out_dir / "audit.json"
    if audit_path.is_file():
        try:
            s.last_audit = json.loads(audit_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            s.last_audit = []
    s.gauntlet_checkpoint = None
    _clear_checkpoint_file(s.workspace)
    s.confirmed = False
    s.last_error = None
    s.beautifier_summary = bf_result.to_json_dict()
    s.generation_resume = None
    persist_doc_beautifier_result(out_dir / "doc_beautifier.json", bf_result)
    (out_dir / "draft_resume.json").write_text(draft_body, encoding="utf-8")
    (out_dir / "gauntlet_progress.log").write_text(
        "\n".join(progress_lines) + ("\n" if progress_lines else ""),
        encoding="utf-8",
    )
    audit_path.write_text(json.dumps(s.last_audit, indent=2), encoding="utf-8")

    return _session_public(s)


@app.post("/api/sessions/{session_id}/revise")
async def revise(
    session_id: str,
    body: ReviseBody,
    x_gemini_api_key: Annotated[Optional[str], Header(alias="X-Gemini-Api-Key")] = None,
) -> dict:
    s = _session_or_404(session_id)
    if s.template_docx_path:
        raise HTTPException(
            status_code=400,
            detail="Feedback revision is not supported in DOCX template mode; regenerate instead.",
        )
    if s.jd is None:
        raise HTTPException(status_code=400, detail="Fetch JD first")
    base = s.draft_resume or s.seed_resume
    if base is None:
        raise HTTPException(status_code=400, detail="Nothing to revise; generate or seed a resume first")
    key = _resolve_gemini_key(x_gemini_api_key)

    def _work():
        adapter = GeminiAdapter(api_key=key)
        return adapter.revise_from_user_feedback(base, s.jd, body.feedback)

    try:
        updated = await asyncio.to_thread(_work)
        s.draft_resume = updated
        s.beautifier_summary = None
        s.gauntlet_checkpoint = None
        _clear_checkpoint_file(s.workspace)
        ts = datetime.now(timezone.utc).isoformat()
        label = "feedback"
        if body.feedback.strip():
            short = body.feedback.strip()[:60].replace("\n", " ")
            label = f"feedback: {short}"
        s.versions.append((label, updated, ts))
        s.last_error = None
        out_dir = s.workspace.output
        (out_dir / "draft_resume.json").write_text(updated.model_dump_json(indent=2), encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        s.last_error = str(e)
        raise HTTPException(status_code=502, detail=str(e)) from e
    return _session_public(s)


@app.post("/api/sessions/{session_id}/confirm")
def confirm(
    session_id: str,
    output_file_stem: Optional[str] = Query(
        None,
        description="Optional base file name (no extension) for company-folder exports; omit for default naming.",
    ),
) -> dict:
    s = _session_or_404(session_id)
    if s.draft_resume is None:
        raise HTTPException(status_code=400, detail="No draft to confirm")
    s.confirmed = True
    s.gauntlet_checkpoint = None
    _clear_checkpoint_file(s.workspace)
    ts = datetime.now(timezone.utc).isoformat()
    row = _selected_job_row(s)
    company = row.company_name if row else "Unknown-company"
    role_name = row.role_name if row else "resume"
    job_id = getattr(row, "job_id", None) if row else None
    stem_arg = (output_file_stem or "").strip() or None
    tpl = Path(s.template_docx_path) if s.template_docx_path else None
    if tpl is not None and tpl.is_file() and s.template_region_texts:
        write_final_resume_files(
            s.draft_resume,
            company=company,
            role_name=role_name,
            job_id=job_id,
            run_output_dir=s.workspace.output,
            template_docx_source=tpl,
            template_region_texts=s.template_region_texts,
            output_file_stem=stem_arg,
        )
    else:
        write_final_resume_files(
            s.draft_resume,
            company=company,
            role_name=role_name,
            job_id=job_id,
            run_output_dir=s.workspace.output,
            output_file_stem=stem_arg,
        )
    s.versions.append(("confirmed_final", s.draft_resume, ts))
    s.last_error = None
    return _session_public(s)


@app.get("/api/sessions/{session_id}/export.json")
def export_json(session_id: str) -> JSONResponse:
    s = _session_or_404(session_id)
    if not s.confirmed or s.draft_resume is None:
        raise HTTPException(status_code=400, detail="Confirm the draft before export")
    if s.draft_export_document is not None:
        return JSONResponse(content=s.draft_export_document)
    return JSONResponse(content=s.draft_resume.model_dump(mode="json"))


@app.get("/api/sessions/{session_id}/export.docx")
def export_docx(session_id: str) -> Response:
    s = _session_or_404(session_id)
    if not s.confirmed or s.draft_resume is None:
        raise HTTPException(status_code=400, detail="Confirm the draft before export")
    from docbuilder.export.resume_docx import resume_content_to_docx_bytes

    path = s.workspace.output / "final_resume.docx"
    data = path.read_bytes() if path.is_file() else resume_content_to_docx_bytes(s.draft_resume)
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": 'attachment; filename="final_resume.docx"'},
    )


def _api_kb_root(ws: RunWorkspace) -> Path:
    return _api_kb_write_root(ws)


def _generate_cover_letter_sync(s: SessionState, api_key: str) -> str:
    """Generate cover letter text; returns error message or empty string on success."""

    if s.jd is None:
        return "Fetch JD first"
    row = _selected_job_row(s)
    company = row.company_name if row else "Unknown-company"
    role_name = row.role_name if row else "role"
    kb_root = _api_kb_root(s.workspace)
    profile = gather_profile_text_for_cover_letter(
        kb_root=kb_root if kb_root.is_dir() else None,
        resume=s.draft_resume or s.seed_resume,
        template_regions=s.template_region_texts,
    )
    if not profile.strip():
        return "Add knowledge files, seed resume, or generate a draft before creating a cover letter."
    adapter = GeminiAdapter(api_key=api_key)
    text = adapter.generate_cover_letter(
        jd_text_for_cover_letter(s.jd),
        profile,
        company,
        role_name,
    )
    s.cover_letter_text = text
    s.cover_letter_confirmed = False
    s.last_final_cover_stem = None
    _persist_cover_draft_api(s, text)
    return ""


def _persist_cover_draft_api(s: SessionState, text: str) -> None:
    out = s.workspace.output
    out.mkdir(parents=True, exist_ok=True)
    (out / "draft_cover_letter.txt").write_text(text, encoding="utf-8")
    (out / "draft_cover_letter.docx").write_bytes(cover_letter_text_to_docx_bytes(text))


@app.post("/api/sessions/{session_id}/cover-letter/generate")
async def generate_cover_letter(
    session_id: str,
    x_gemini_api_key: Annotated[Optional[str], Header(alias="X-Gemini-Api-Key")] = None,
) -> dict:
    s = _session_or_404(session_id)
    if s.jd is None:
        raise HTTPException(status_code=400, detail="Fetch JD first")
    row = _selected_job_row(s)
    company = row.company_name if row else "Unknown-company"
    role_name = row.role_name if row else "role"
    key = _resolve_gemini_key(x_gemini_api_key)
    kb_root = _api_kb_root(s.workspace)
    profile = gather_profile_text_for_cover_letter(
        kb_root=kb_root if kb_root.is_dir() else None,
        resume=s.draft_resume or s.seed_resume,
        template_regions=s.template_region_texts,
    )
    if not profile.strip():
        raise HTTPException(
            status_code=400,
            detail="Add knowledge files, seed resume, or generate a draft before creating a cover letter.",
        )

    try:
        err = await asyncio.to_thread(_generate_cover_letter_sync, s, key)
        if err:
            s.last_error = err
            raise HTTPException(status_code=400, detail=err)
        s.last_error = None
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        s.last_error = str(e)
        raise HTTPException(status_code=502, detail=str(e)) from e
    return _session_public(s)


@app.post("/api/sessions/{session_id}/cover-letter/revise")
async def revise_cover_letter(
    session_id: str,
    body: CoverLetterReviseBody,
    x_gemini_api_key: Annotated[Optional[str], Header(alias="X-Gemini-Api-Key")] = None,
) -> dict:
    s = _session_or_404(session_id)
    if s.jd is None:
        raise HTTPException(status_code=400, detail="Fetch JD first")
    if not s.cover_letter_text:
        raise HTTPException(status_code=400, detail="Generate a cover letter first")
    row = _selected_job_row(s)
    company = row.company_name if row else "Unknown-company"
    role_name = row.role_name if row else "role"
    key = _resolve_gemini_key(x_gemini_api_key)

    def _work() -> str:
        adapter = GeminiAdapter(api_key=key)
        return adapter.revise_cover_letter_from_feedback(
            s.cover_letter_text or "",
            jd_text_for_cover_letter(s.jd),
            company,
            role_name,
            body.feedback,
        )

    try:
        updated = await asyncio.to_thread(_work)
        s.cover_letter_text = updated
        s.cover_letter_confirmed = False
        _persist_cover_draft_api(s, updated)
        s.last_error = None
    except Exception as e:  # noqa: BLE001
        s.last_error = str(e)
        raise HTTPException(status_code=502, detail=str(e)) from e
    return _session_public(s)


@app.post("/api/sessions/{session_id}/cover-letter/confirm")
def confirm_cover_letter(
    session_id: str,
    output_file_stem: Optional[str] = Query(
        None,
        description="Optional base file name (no extension) for company-folder exports.",
    ),
) -> dict:
    s = _session_or_404(session_id)
    if not s.cover_letter_text or not s.cover_letter_text.strip():
        raise HTTPException(status_code=400, detail="No cover letter to confirm")
    row = _selected_job_row(s)
    company = row.company_name if row else "Unknown-company"
    role_name = row.role_name if row else "role"
    job_id = getattr(row, "job_id", None) if row else None
    stem_arg = (output_file_stem or "").strip() or None
    out_stem = sanitize_output_stem(stem_arg) if stem_arg else default_cover_letter_stem(company)
    write_final_cover_letter_files(
        s.cover_letter_text.strip(),
        company=company,
        role_name=role_name,
        job_id=job_id,
        run_output_dir=s.workspace.output,
        output_file_stem=out_stem,
    )
    s.cover_letter_confirmed = True
    s.last_final_cover_stem = out_stem
    s.last_error = None
    return _session_public(s)


@app.get("/api/sessions/{session_id}/cover-letter/export.docx")
def export_cover_docx(session_id: str) -> Response:
    s = _session_or_404(session_id)
    if not s.cover_letter_confirmed or not s.cover_letter_text:
        raise HTTPException(status_code=400, detail="Confirm the cover letter before export")
    path = s.workspace.output / "final_cover_letter.docx"
    data = path.read_bytes() if path.is_file() else cover_letter_text_to_docx_bytes(s.cover_letter_text)
    stem = s.last_final_cover_stem or "final_cover_letter"
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{stem}.docx"'},
    )


def _resolve_apply_document_paths(s: SessionState) -> tuple[Path, Optional[Path], str, Optional[str]]:
    resume_stem = getattr(s, "last_final_export_stem", None)
    cover_stem = getattr(s, "last_final_cover_export_stem", None)
    company_resume = (
        Path(s.last_final_docx_path) if getattr(s, "last_final_docx_path", None) else None
    )
    company_cover = (
        Path(s.last_final_cover_docx_path) if getattr(s, "last_final_cover_docx_path", None) else None
    )
    docs = resolve_apply_document_paths(
        s.workspace.output,
        resume_stem=resume_stem,
        cover_stem=cover_stem,
        company_resume_docx=company_resume,
        company_cover_docx=company_cover,
    )
    return docs.resume_path, docs.cover_letter_path, docs.resume_upload_name, docs.cover_upload_name


@app.post("/api/sessions/{session_id}/apply")
async def apply_to_job_portal(session_id: str, body: Optional[ApplyBody] = None) -> dict:
    """
    Open the job posting in Chromium, prefill forms, replace uploads with confirmed documents.

    Stops before Submit — user must review in the browser and submit manually.
    """

    s = _session_or_404(session_id)
    row = _selected_job_row(s)
    if row is None:
        raise HTTPException(status_code=400, detail="Select a job first")
    if not s.confirmed:
        raise HTTPException(status_code=400, detail="Confirm the final resume before applying")
    if not s.cover_letter_confirmed:
        raise HTTPException(status_code=400, detail="Confirm the cover letter before applying")

    resume_path, cover_path, resume_upload_name, cover_upload_name = _resolve_apply_document_paths(s)
    if not resume_path.is_file():
        raise HTTPException(
            status_code=400,
            detail="No resume Word file found. Confirm the resume to write the export .docx.",
        )

    headless = body.headless if body is not None else False

    def _work():
        return run_job_application(
            job_url=row.job_url,
            resume_path=resume_path,
            cover_letter_path=cover_path,
            cover_letter_text=s.cover_letter_text,
            resume_upload_name=resume_upload_name,
            cover_upload_name=cover_upload_name,
            headless=headless,
            session_id=session_id,
        )

    try:
        result = await asyncio.to_thread(_work)
    except Exception as e:  # noqa: BLE001
        s.last_error = str(e)
        raise HTTPException(status_code=502, detail=str(e)) from e

    payload = {
        "status": result.status,
        "portal": result.portal,
        "job_url": result.job_url,
        "filled_fields": result.filled_fields,
        "log_lines": result.log_lines,
        "unfilled_summary": result.unfilled_summary,
        "message": result.message,
        "error": result.error,
    }
    s.apply_status = payload
    if result.status == "failed":
        s.last_error = result.error or result.message
        raise HTTPException(status_code=502, detail=result.error or result.message)
    s.last_error = None
    pub = _session_public(s)
    pub["apply_status"] = payload
    return pub


@app.delete("/api/sessions/{session_id}/apply/browser")
def close_apply_browser_endpoint(session_id: str) -> dict:
    """Close the headed browser opened by ``/apply`` for this session."""

    _session_or_404(session_id)
    closed = close_apply_browser(session_id)
    return {"closed": closed}


@app.get("/api/health")
def health() -> dict:
    cfg = load_config(force_reload=True)
    jp = resolve_path_relative_to_config(cfg.jobs_spreadsheet)
    return {"ok": True, "has_jobs_file": jp.is_file() if jp else False}


def run() -> None:
    import uvicorn

    uvicorn.run(
        "docbuilder.api.main:app",
        host="127.0.0.1",
        port=8000,
        reload=False,
        factory=False,
    )


if __name__ == "__main__":
    run()
