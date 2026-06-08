"""Job-portal application auto-fill (Greenhouse, Workday, Vantana, generic)."""

from docbuilder.apply.profile import CandidateProfile, load_candidate_profile

__all__ = [
    "ApplyResult",
    "CandidateProfile",
    "load_candidate_profile",
    "run_job_application",
]


def __getattr__(name: str):
    if name in ("ApplyResult", "run_job_application"):
        from docbuilder.apply.runner import ApplyResult, run_job_application

        return {"ApplyResult": ApplyResult, "run_job_application": run_job_application}[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
