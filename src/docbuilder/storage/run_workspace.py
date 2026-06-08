"""Per-run directory layout under a configurable base (default ``./runs``)."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from docbuilder.config import resolve_runs_base

_MAX_RUN_ID_LEN = 128


@dataclass(frozen=True)
class RunWorkspace:
    """Paths for one pipeline run (uploads, generated files, logs)."""

    root: Path
    uploads: Path
    output: Path
    logs: Path


def sanitize_run_id(run_id: str) -> str:
    """
    Safe folder segment: letters, digits, hyphens only (no path separators).

    Used so user-supplied labels cannot escape the run directory.
    """

    cleaned = re.sub(r"[^a-zA-Z0-9-]+", "", (run_id or "").strip())
    if not cleaned:
        raise ValueError("run_id is empty after sanitization")
    return cleaned[:_MAX_RUN_ID_LEN]


def new_run_id() -> str:
    """Opaque id suitable as a directory name (no secrets)."""

    return uuid.uuid4().hex


def ensure_run_workspace(base: Optional[Path], run_id: str) -> RunWorkspace:
    """
    Create ``<base>/<run_id>/{uploads,output,logs}`` and return paths.

    ``base`` defaults to :func:`resolve_runs_base` when ``None``.
    """

    root_base = base if base is not None else resolve_runs_base()
    sid = sanitize_run_id(run_id)
    root = Path(root_base) / sid
    uploads = root / "uploads"
    output = root / "output"
    logs = root / "logs"
    for p in (uploads, output, logs):
        p.mkdir(parents=True, exist_ok=True)
    return RunWorkspace(root=root, uploads=uploads, output=output, logs=logs)
