"""Map candidate_profile config values to ATS form controls."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, TYPE_CHECKING

from docbuilder.apply.fill_report import FillReport
from docbuilder.apply.profile import CandidateProfile

if TYPE_CHECKING:
    from playwright.sync_api import Page


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").lower()).strip()


def _humanize_key(key: str) -> str:
    return _norm(key.replace("_", " ").replace("-", " "))


def _default_patterns_for_extra_key(key: str) -> List[str]:
    human = _humanize_key(key)
    parts = [p for p in human.split() if p]
    patterns = [human]
    if len(parts) >= 2:
        patterns.append(" ".join(parts[-2:]))
    if parts:
        patterns.append(parts[-1])
    return list(dict.fromkeys(patterns))


@dataclass(frozen=True)
class ProfileFieldSpec:
    key: str
    value: str
    label_patterns: Sequence[str]


def build_profile_field_specs(profile: CandidateProfile) -> List[ProfileFieldSpec]:
    """Ordered list of config fields and label patterns used to match portal controls."""

    specs: List[ProfileFieldSpec] = [
        ProfileFieldSpec("first_name", profile.first_name, profile.patterns_for("first_name")),
        ProfileFieldSpec("last_name", profile.last_name, profile.patterns_for("last_name")),
        ProfileFieldSpec("full_name", profile.full_name, profile.patterns_for("full_name")),
        ProfileFieldSpec("email", profile.email, profile.patterns_for("email")),
        ProfileFieldSpec("phone", profile.phone, profile.patterns_for("phone")),
        ProfileFieldSpec("linkedin_url", profile.linkedin_url, profile.patterns_for("linkedin_url")),
        ProfileFieldSpec("location", profile.location, profile.patterns_for("location")),
        ProfileFieldSpec("education", profile.education, profile.patterns_for("education")),
        ProfileFieldSpec("gender", profile.gender, profile.patterns_for("gender")),
    ]
    for key, value in profile.extra_fields.items():
        patterns = profile.patterns_for(key)
        if not patterns:
            patterns = _default_patterns_for_extra_key(key)
        specs.append(ProfileFieldSpec(key, value, patterns))
    return specs


def fill_application_form(
    page: "Page",
    profile: CandidateProfile,
    *,
    filled: List[str],
    report: FillReport,
    log: Callable[[str], None],
) -> None:
    """
    Match ``candidate_profile`` values to visible inputs, selects, radios, and comboboxes.
    Records per-field outcomes in ``report``.
    """

    from docbuilder.apply.forms import (
        fill_by_automation_id,
        fill_choice_near_label,
        fill_input_near_label,
        fill_selects_for_profile,
    )

    specs = build_profile_field_specs(profile)
    seen_keys: set[str] = set()

    # Portal-specific automation ids (Workday) before generic label scan.
    automation_ids = {
        "first_name": "legalNameSection_firstName",
        "last_name": "legalNameSection_lastName",
        "email": "email",
        "phone": "phone",
    }
    for key, automation_id in automation_ids.items():
        spec = next((s for s in specs if s.key == key), None)
        if spec is None or not spec.value.strip():
            if spec is not None:
                report.add(key, "no_value", "No value configured in candidate_profile")
            continue
        if fill_by_automation_id(page, automation_id, spec.value, filled=filled):
            report.add(key, "filled", f"Matched Workday automation id `{automation_id}`", value_preview=spec.value)
            seen_keys.add(key)
            continue

    # Greenhouse-style id/name attributes.
    id_map = {
        "first_name": profile.first_name,
        "last_name": profile.last_name,
        "email": profile.email,
        "phone": profile.phone,
    }
    for key, val in id_map.items():
        if key in seen_keys or not val.strip():
            continue
        loc = page.locator(f"#{key}, input[name='{key}'], textarea[name='{key}']")
        if loc.count():
            try:
                loc.first.fill(val)
                filled.append(key)
                report.add(key, "filled", f"Matched element id/name `{key}`", value_preview=val)
                seen_keys.add(key)
            except Exception as exc:  # noqa: BLE001
                report.add(key, "failed", f"Found `{key}` but could not fill: {exc}", value_preview=val)

    for spec in specs:
        if spec.key in seen_keys:
            continue
        if not spec.value.strip():
            report.add(spec.key, "no_value", "No value configured in candidate_profile")
            continue

        if fill_input_near_label(
            page,
            spec.label_patterns,
            spec.value,
            filled=filled,
            field_key=spec.key,
        ):
            report.add(
                spec.key,
                "filled",
                f"Matched label/placeholder for: {spec.label_patterns[0]}",
                value_preview=spec.value,
            )
            seen_keys.add(spec.key)
            continue

        if fill_choice_near_label(
            page,
            spec.label_patterns,
            spec.value,
            filled=filled,
            field_key=spec.key,
        ):
            report.add(
                spec.key,
                "filled",
                f"Matched select/radio/checkbox for: {spec.label_patterns[0]}",
                value_preview=spec.value,
            )
            seen_keys.add(spec.key)
            continue

        report.add(
            spec.key,
            "not_found",
            f"No visible control matched patterns: {', '.join(spec.label_patterns[:3])}",
            value_preview=spec.value,
        )

    fill_selects_for_profile(page, profile, filled=filled, report=report, seen_keys=seen_keys, log=log)

    summary = report.summary_lines()
    for line in summary:
        log(line)
