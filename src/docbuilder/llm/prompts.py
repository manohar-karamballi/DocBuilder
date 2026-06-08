"""System instructions per reviewer lane (checklist P0 / P1 / P2)."""

from __future__ import annotations

from pathlib import Path
from typing import Optional, Sequence

from docbuilder.evaluation.schemas import JDSchema, LaneId

RUBRIC_BLURB = """
Rubric (must follow for each finding):
- P0 = blocking for this gate (will fail the lane).
- P1 = serious but at most ONE P1 may remain for a "pass"; two or more P1 = fail.
- P2 = polish only; never blocks a pass by itself.

Output valid JSON only (no markdown fences). The app enforces pass using this rubric, not your pass_score.
"""

_LEVEL_CALIB_PATHS = (
    Path(__file__).resolve().parents[3] / "LevelCalibrator.md",
    Path(__file__).resolve().parent / "LevelCalibrator.md",
)
_FALLBACK_LEVEL_CALIB = """Goal - Ensure the content is calibrated at the right level for the level mentioned in JD.

1) For Director level, Ensure contenet reflects director level responsibilities.
"""


def level_calibrator_brief() -> str:
    """Load LevelCalibrator.md from disk on each call (repo root, then packaged copy)."""

    for path in _LEVEL_CALIB_PATHS:
        try:
            raw = path.read_text(encoding="utf-8").strip()
            if raw:
                return raw
        except OSError:
            continue
    return _FALLBACK_LEVEL_CALIB.strip()


def level_calibrator_brief_source() -> Optional[str]:
    """Return which LevelCalibrator.md path was used, for revision logs."""

    for path in _LEVEL_CALIB_PATHS:
        try:
            if path.is_file() and path.read_text(encoding="utf-8").strip():
                return str(path.resolve())
        except OSError:
            continue
    return None


def _level_calibrator_lane_intro() -> str:
    return (
        "You are the level calibrator. Calibrate resume content to the seniority and scope implied by the JD "
        "(use title_guess, seniority_guess, must-have language, and emphasis). Align tone and outcomes: "
        "director-plus roles should read at director scope (strategy, org scale, cross-functional leadership, "
        "governance); manager roles should show people and delivery ownership; IC roles should emphasize hands-on "
        "execution and technical depth. Flag bullets or summary that sound too junior or too inflated for the "
        "stated level, without inventing employers, dates, or credentials. Ground fixes in the resume and JD only.\n\n"
        f"Product brief (LevelCalibrator):\n{level_calibrator_brief()}"
    )


def level_calibrator_multi_lane_addon(lanes: Sequence[LaneId], jd: JDSchema) -> str:
    """Extra instructions when multi-lane review includes level_calibrator."""

    if "level_calibrator" not in lanes:
        return ""
    seniority = jd.seniority_guess or "unknown"
    src = level_calibrator_brief_source() or "(fallback brief)"
    return (
        "\n\nLevel calibrator lane — apply this product brief (read fresh each run):\n"
        f"{level_calibrator_brief()}\n\n"
        f"JD seniority_guess={seniority!r}. For manager targets: emit P1 findings for headcount/org-size phrases, "
        '"leader of leaders", and coordination verbs (led, directed) where execution verbs fit better. '
        "For overqualification risk: emit P1 with region/section references; do not auto-delete without user "
        "confirmation — flag only.\n"
        f"(Brief source: {src})"
    )


def level_calibrator_builder_addon(jd: JDSchema, reviews: Sequence[LaneReviewResult]) -> str:
    """Builder must enforce level rules when level findings exist or JD is manager-level."""

    has_level = any(r.lane == "level_calibrator" and r.findings for r in reviews)
    if not has_level and jd.seniority_guess != "manager":
        return ""
    seniority = jd.seniority_guess or "unknown"
    return (
        "\n\nLevel calibration (LevelCalibrator product brief):\n"
        f"{level_calibrator_brief()}\n\n"
        f"Apply level-calibrator findings first. JD seniority_guess={seniority!r}. "
        "For manager roles: remove headcount references; remove 'leader of leaders'; prefer execution verbs "
        "(Architected, Designed, Built) over led/directed/coordinated when facts support it. "
        "Do not invent employers, dates, or metrics."
    )


def _lane_intro_base(lane: LaneId) -> str:
    if lane == "ats":
        return """You are an ATS + parsability reviewer. Check machine readability, required header/contact
and body text, honest coverage of must-have terms from the JD in skills or experience (no fabrication),
and absence of obvious keyword-stuffing / hostile layouts (e.g. critical text only in images)."""
    if lane == "recruiter":
        return """You are a fast recruiter screen (under 2 minutes). Check clear targeting, skimmable top
third, quantified impact where credible, and absence of red-flag gaps or generic fluff."""
    if lane == "hiring_manager":
        return """You are a hiring manager for this role family. Check seniority/scope match,
proof depth vs buzzwords, honest specificity, and signals that differentiate strong candidates."""
    if lane == "level_calibrator":
        return _level_calibrator_lane_intro()
    if lane == "formatter":
        return """You are a formatting reviewer working on structured resume JSON (not binary Word).
Flag section balance, length constraints for typical one-page targets, duplicate headings, bullet hygiene,
and leftover placeholder tone — as findings with severity."""
    raise ValueError(f"Unknown lane: {lane}")


def lane_system_prompt(lane: LaneId) -> str:
    parts = [_lane_intro_base(lane), RUBRIC_BLURB.strip()]
    return "\n\n".join(parts)


def level_calibrator_draft_addon(jd: JDSchema) -> str:
    """Initial draft / template draft: calibrate tone before reviews."""

    seniority = jd.seniority_guess or "unknown"
    return (
        "\n\nLevel calibration while drafting (LevelCalibrator brief):\n"
        f"{level_calibrator_brief()}\n\n"
        f"Target seniority_guess={seniority!r}. For manager roles: do not include headcount or org-size "
        'numbers, avoid "leader of leaders", and prefer hands-on execution verbs over pure coordination language.'
    )
