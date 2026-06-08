"""On-disk layout for runs and resume outputs."""

from docbuilder.config import resolve_runs_base
from docbuilder.storage.cover_letter_paths import (
    FinalCoverLetterPaths,
    default_cover_letter_stem,
    write_final_cover_letter_files,
)
from docbuilder.storage.resume_paths import (
    FinalResumePaths,
    build_final_resume_path,
    sanitize_company_dir,
    sanitize_job_subdir,
    sanitize_output_stem,
    write_final_resume_files,
)
from docbuilder.storage.run_workspace import (
    RunWorkspace,
    ensure_run_workspace,
    new_run_id,
    sanitize_run_id,
)

__all__ = [
    "RunWorkspace",
    "ensure_run_workspace",
    "new_run_id",
    "resolve_runs_base",
    "sanitize_run_id",
    "FinalResumePaths",
    "FinalCoverLetterPaths",
    "build_final_resume_path",
    "default_cover_letter_stem",
    "sanitize_company_dir",
    "sanitize_job_subdir",
    "sanitize_output_stem",
    "write_final_resume_files",
    "write_final_cover_letter_files",
]
