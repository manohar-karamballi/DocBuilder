"""Candidate contact defaults for cover letter headers and filenames."""

from __future__ import annotations

import os

from docbuilder.config import load_config


def candidate_name() -> str:
    cfg = load_config()
    if cfg.candidate_profile and cfg.candidate_profile.name:
        return cfg.candidate_profile.name.strip()
    return os.environ.get("CANDIDATE_NAME", "Manohar Karamballi").strip() or "Manohar Karamballi"


def default_email() -> str:
    cfg = load_config()
    if cfg.candidate_profile and cfg.candidate_profile.email:
        return cfg.candidate_profile.email.strip()
    return os.environ.get("DEFAULT_EMAIL", "manohar.kar@gmail.com").strip() or "manohar.kar@gmail.com"


def default_phone() -> str:
    cfg = load_config()
    if cfg.candidate_profile and cfg.candidate_profile.phone:
        return cfg.candidate_profile.phone.strip()
    return os.environ.get("DEFAULT_PHONE", "425 588 8875").strip() or "425 588 8875"
