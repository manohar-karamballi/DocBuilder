"""DocBuilder settings loaded from ``docbuilder.json`` (optional) plus env overrides."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field

CONFIG_FILENAME = "docbuilder.json"
ENV_CONFIG_PATH = "DOCBUILDER_CONFIG"
ENV_RUNS_DIR = "DOCBUILDER_RUNS_DIR"
ENV_INPUTS_DIR = "DOCBUILDER_INPUTS_DIR"
ENV_OUTPUTS_DIR = "DOCBUILDER_OUTPUTS_DIR"

_config_cache: Optional[Tuple[Optional[Path], "DocBuilderConfig"]] = None


class ExportDefaultsConfig(BaseModel):
    """Default file stems (no extension) for finalized resume and cover letter exports."""

    resume_stem: str = Field(
        default="Manohar_Karamballi_Engineering_Leader",
        description="Base filename for finalized resume .docx / .json under outputs_dir.",
    )
    cover_letter_stem: str = Field(
        default="Manohar_Karamballi_Cover_Letter",
        description="Base filename for finalized cover letter .docx / .txt under outputs_dir.",
    )


class CandidateProfileConfig(BaseModel):
    """Static applicant fields for job-portal auto-fill (supplements resume-derived data)."""

    model_config = ConfigDict(extra="allow")

    name: str = Field(default="Manohar Karamballi", description="Full legal name.")
    gender: Optional[str] = Field(default="Male", description="Gender for EEO / demographic questions.")
    education: Optional[str] = Field(
        default="Bachelor of Engineering, Computer Science",
        description="Highest degree line for education fields.",
    )
    email: Optional[str] = Field(default=None, description="Contact email; falls back to DEFAULT_EMAIL env.")
    phone: Optional[str] = Field(default=None, description="Contact phone; falls back to DEFAULT_PHONE env.")
    linkedin_url: Optional[str] = Field(default=None, description="LinkedIn profile URL when asked.")
    location: Optional[str] = Field(default=None, description="City / region for location fields.")
    field_mappings: Optional[Dict[str, List[str]]] = Field(
        default=None,
        description=(
            "Optional label patterns per profile key, e.g. "
            '{"Willingness_to_travel": ["willing to travel", "travel required"]}. '
            "Merged with built-in patterns for standard keys."
        ),
    )


class DocBuilderConfig(BaseModel):
    """Keys mirror the root object in ``docbuilder.json``."""

    model_config = ConfigDict(extra="ignore")

    candidate_profile: Optional[CandidateProfileConfig] = Field(
        default=None,
        description="Applicant defaults for portal Apply automation.",
    )
    runs_dir: str = Field(default="runs", description="Base directory for run workspaces.")
    jobs_spreadsheet: Optional[str] = Field(
        default=None,
        description="Optional .xlsx with company_name, role_name, job_url (flexible column names).",
    )
    kb_dir: Optional[str] = Field(
        default=None,
        description="Legacy: if ``inputs_dir`` is unset, used as the knowledge folder path.",
    )
    inputs_dir: Optional[str] = Field(
        default=None,
        description="Persistent knowledge (.txt/.md/.csv); shared across runs; edit offline.",
    )
    outputs_dir: Optional[str] = Field(
        default=None,
        description="Base folder for final resumes; a subfolder is created per company name.",
    )
    export_defaults: ExportDefaultsConfig = Field(
        default_factory=ExportDefaultsConfig,
        description="Default export file stems; override in docbuilder.json export_defaults.",
    )
    default_batch_docx_template: Optional[str] = Field(
        default=None,
        description=(
            "Default .docx layout template for batch workflow. Absolute path or path relative "
            "to docbuilder.json. Used when batch mode is selected unless overridden in the UI."
        ),
    )
    greenhouse_board_by_host: Dict[str, str] = Field(
        default_factory=dict,
        description=(
            "Optional last-resort map from careers-site hostnames to Greenhouse board tokens "
            "when listing/apply pages cannot be fetched. Job id is taken from /jobs/{slug}/{id}. "
            "Prefer job URLs (or apply links) that already point at job-boards.greenhouse.io."
        ),
    )


def clear_config_cache() -> None:
    """Drop cached config (e.g. between tests or after editing the file on disk)."""

    global _config_cache
    _config_cache = None


def load_env_dotfiles() -> None:
    """
    Load ``.env`` into ``os.environ`` without overriding variables already set in the process.

    Uses optional dependency ``python-dotenv`` (installed with ``pip install -e ".[ui]"``).
    Checks: ``.env`` next to ``DOCBUILDER_CONFIG`` (if set), then each directory from
    :func:`Path.cwd` upward (same walk as ``docbuilder.json`` discovery).
    """

    try:
        from dotenv import load_dotenv
    except ImportError:
        return

    paths: list[Path] = []
    explicit = os.environ.get(ENV_CONFIG_PATH)
    if explicit is not None and explicit.strip() != "":
        paths.append(Path(explicit).expanduser().resolve().parent / ".env")

    here = Path.cwd().resolve()
    for directory in (here, *here.parents):
        paths.append(directory / ".env")

    seen: set[Path] = set()
    for env_path in paths:
        try:
            resolved = env_path.resolve()
        except OSError:
            continue
        if resolved in seen or not resolved.is_file():
            continue
        seen.add(resolved)
        load_dotenv(resolved, override=False)


def _discover_config_path() -> Optional[Path]:
    """Resolve path to ``docbuilder.json`` if present."""

    explicit = os.environ.get(ENV_CONFIG_PATH)
    if explicit is not None and explicit.strip() != "":
        return Path(explicit).expanduser().resolve()

    here = Path.cwd().resolve()
    for directory in (here, *here.parents):
        candidate = directory / CONFIG_FILENAME
        if candidate.is_file():
            return candidate.resolve()
    return None


def load_config_with_source(*, force_reload: bool = False) -> Tuple[Optional[Path], DocBuilderConfig]:
    """
    Load ``docbuilder.json`` if found; otherwise return defaults.

    ``runs_dir`` in the file may be relative; resolve it with :func:`resolve_runs_base`.
    """

    global _config_cache
    if _config_cache is not None and not force_reload:
        return _config_cache

    path = _discover_config_path()
    data: dict = {}
    if path is not None:
        with path.open(encoding="utf-8") as f:
            data = json.load(f)

    cfg = DocBuilderConfig.model_validate(data)
    _config_cache = (path, cfg)
    return _config_cache


def load_config(*, force_reload: bool = False) -> DocBuilderConfig:
    """Return merged DocBuilder settings (file + defaults)."""

    _, cfg = load_config_with_source(force_reload=force_reload)
    return cfg


def _resolve_runs_dir(cfg: DocBuilderConfig, config_path: Optional[Path]) -> Path:
    p = Path(cfg.runs_dir).expanduser()
    if p.is_absolute():
        return p.resolve()
    anchor = config_path.parent if config_path is not None else Path.cwd()
    return (anchor / p).resolve()


def resolve_path_relative_to_config(path_str: Optional[str]) -> Optional[Path]:
    """
    Resolve an optional path from config: absolute paths as-is; relative paths
    against the config file's parent (or cwd if no config file).
    """

    if path_str is None or str(path_str).strip() == "":
        return None
    p = Path(path_str).expanduser()
    if p.is_absolute():
        return p.resolve()
    config_path, _ = load_config_with_source()
    anchor = config_path.parent if config_path is not None else Path.cwd()
    return (anchor / p).resolve()


def resolve_inputs_dir(*, force_reload: bool = False) -> Optional[Path]:
    """
    Persistent knowledge root: env ``DOCBUILDER_INPUTS_DIR``, then ``inputs_dir``,
    then legacy ``kb_dir``. Relative paths use the config file directory as anchor.
    """

    env = os.environ.get(ENV_INPUTS_DIR)
    if env is not None and env.strip() != "":
        return Path(env).expanduser().resolve()
    cfg = load_config(force_reload=force_reload)
    p = resolve_path_relative_to_config(cfg.inputs_dir)
    if p is not None:
        return p
    return resolve_path_relative_to_config(cfg.kb_dir)


def resolve_outputs_base(*, force_reload: bool = False) -> Optional[Path]:
    """
    Base directory for company-specific final resume folders.

    Precedence: ``DOCBUILDER_OUTPUTS_DIR`` (non-empty), then ``outputs_dir`` in config.
    """

    env = os.environ.get(ENV_OUTPUTS_DIR)
    if env is not None and env.strip() != "":
        return Path(env).expanduser().resolve()
    return resolve_path_relative_to_config(load_config(force_reload=force_reload).outputs_dir)


def default_resume_export_stem(*, force_reload: bool = False) -> str:
    """Configured resume export stem from ``export_defaults.resume_stem``."""

    return load_config(force_reload=force_reload).export_defaults.resume_stem.strip()


def default_cover_letter_export_stem(*, force_reload: bool = False) -> str:
    """Configured cover letter export stem from ``export_defaults.cover_letter_stem``."""

    return load_config(force_reload=force_reload).export_defaults.cover_letter_stem.strip()


def resolve_default_batch_docx_template(*, force_reload: bool = False) -> Optional[Path]:
    """Resolved path to the configured default batch DOCX template, if set and present on disk."""

    cfg = load_config(force_reload=force_reload)
    return resolve_path_relative_to_config(cfg.default_batch_docx_template)


def resolve_runs_base() -> Path:
    """
    Directory under which per-run folders are created.

    Precedence: ``DOCBUILDER_RUNS_DIR`` (if set and non-empty), then ``runs_dir`` in
    ``docbuilder.json``, then ``\"runs\"``. Relative ``runs_dir`` is resolved against
    the config file's directory; if no file exists, against the current working directory.
    """

    env = os.environ.get(ENV_RUNS_DIR)
    if env is not None and env.strip() != "":
        return Path(env).expanduser().resolve()

    config_path, cfg = load_config_with_source()
    return _resolve_runs_dir(cfg, config_path)
