"""Build per-phase revision logs (findings + region diffs) for UI and change_log.md."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from docbuilder.evaluation.schemas import Finding, LaneId, LaneReviewResult, ResumeContent
from docbuilder.pipeline.gauntlet_progress import LANE_DISPLAY

_SNIPPET_MAX = 420


@dataclass
class RegionChange:
    region_id: str
    before: str
    after: str

    def to_dict(self) -> dict[str, str]:
        return {"region_id": self.region_id, "before": self.before, "after": self.after}


@dataclass
class RevisionSection:
    """One collapsible block in the post-finalize change log."""

    section_id: str
    title: str
    findings: List[dict[str, Any]] = field(default_factory=list)
    changes: List[RegionChange] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "section_id": self.section_id,
            "title": self.title,
            "findings": self.findings,
            "changes": [c.to_dict() for c in self.changes],
            "notes": self.notes,
        }


def _clip(text: str, *, limit: int = _SNIPPET_MAX) -> str:
    t = (text or "").strip().replace("\r\n", "\n")
    if len(t) <= limit:
        return t
    return t[: limit - 20] + "\n… [truncated]"


def diff_region_maps(
    before: Dict[str, str],
    after: Dict[str, str],
    *,
    only_editable: Optional[Sequence[str]] = None,
) -> List[RegionChange]:
    """Return regions whose text changed between two maps."""

    keys = set(before) | set(after)
    if only_editable is not None:
        allowed = frozenset(only_editable)
        keys = {k for k in keys if k in allowed}
    out: List[RegionChange] = []
    for rid in sorted(keys):
        b = before.get(rid, "")
        a = after.get(rid, "")
        if b == a:
            continue
        out.append(RegionChange(region_id=rid, before=_clip(b), after=_clip(a)))
    return out


def diff_resume_content(before: ResumeContent, after: ResumeContent) -> List[RegionChange]:
    """Classic mode: treat summary/skills/experience JSON slices as pseudo-regions."""

    changes: List[RegionChange] = []
    pairs = [
        ("summary", (before.summary or ""), (after.summary or "")),
        ("skills", "\n".join(before.skills or []), "\n".join(after.skills or [])),
        (
            "experience",
            before.model_dump_json(indent=2, include={"experience"}),
            after.model_dump_json(indent=2, include={"experience"}),
        ),
    ]
    for rid, b, a in pairs:
        if b != a:
            changes.append(RegionChange(region_id=rid, before=_clip(b), after=_clip(a)))
    return changes


def findings_rows_for_lane(review: LaneReviewResult, *, attempt: Optional[int] = None) -> List[dict[str, Any]]:
    rows: List[dict[str, Any]] = []
    lane = review.lane
    if not review.findings:
        rows.append(
            {
                "lane": lane,
                "attempt": attempt,
                "severity": "PASS",
                "code": "NO_FINDINGS",
                "message": "No findings reported for this review.",
            }
        )
        return rows
    for f in review.findings:
        rows.append(_finding_row(lane, f, attempt=attempt))
    return rows


def findings_rows_for_reviews(
    reviews: Sequence[LaneReviewResult],
    *,
    attempt: Optional[int] = None,
) -> List[dict[str, Any]]:
    rows: List[dict[str, Any]] = []
    for r in reviews:
        rows.extend(findings_rows_for_lane(r, attempt=attempt))
    return rows


def section_for_lane_review(
    review: LaneReviewResult,
    *,
    attempt: Optional[int] = None,
    phase_label: str = "",
) -> RevisionSection:
    label = LANE_DISPLAY.get(review.lane, review.lane)
    title = label
    if phase_label:
        title = f"{phase_label} — {label}"
    if attempt is not None:
        title += f" (attempt {attempt})"
    return RevisionSection(
        section_id=f"review_{review.lane}_{attempt or 0}",
        title=title,
        findings=findings_rows_for_lane(review, attempt=attempt),
    )


def section_for_diff(
    section_id: str,
    title: str,
    before: Dict[str, str],
    after: Dict[str, str],
    *,
    only_editable: Optional[Sequence[str]] = None,
    notes: Optional[List[str]] = None,
) -> RevisionSection:
    changes = diff_region_maps(before, after, only_editable=only_editable)
    return RevisionSection(
        section_id=section_id,
        title=title,
        changes=changes,
        notes=list(notes or []),
    )


def section_for_resume_diff(
    section_id: str,
    title: str,
    before: ResumeContent,
    after: ResumeContent,
    *,
    notes: Optional[List[str]] = None,
) -> RevisionSection:
    return RevisionSection(
        section_id=section_id,
        title=title,
        changes=diff_resume_content(before, after),
        notes=list(notes or []),
    )


def revision_log_to_markdown(sections: Sequence[RevisionSection]) -> str:
    lines: List[str] = ["# Revision log (by review step)", ""]
    if not sections:
        lines.append("_No revision sections recorded._")
        return "\n".join(lines)

    for sec in sections:
        lines.append(f"## {sec.title}")
        if sec.notes:
            for n in sec.notes:
                lines.append(f"- {n}")
        if sec.findings:
            lines.append("### Reviewer findings")
            for row in sec.findings:
                sev = row.get("severity") or "?"
                code = row.get("code") or "finding"
                msg = row.get("message") or ""
                lane = row.get("lane") or ""
                attempt = row.get("attempt")
                prefix = f"- **[{sev}]** {lane}"
                if attempt is not None:
                    prefix += f" attempt {attempt}"
                prefix += f" · `{code}`: {msg}"
                lines.append(prefix)
        if sec.changes:
            lines.append("### Content changes")
            for ch in sec.changes:
                lines.append(f"#### Region `{ch.region_id}`")
                lines.append("**Before:**")
                lines.append("```")
                lines.append(ch.before or "(empty)")
                lines.append("```")
                lines.append("**After:**")
                lines.append("```")
                lines.append(ch.after or "(empty)")
                lines.append("```")
        if not sec.findings and not sec.changes and not sec.notes:
            lines.append("- _No findings or text changes recorded for this step._")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def revision_sections_to_json(sections: Sequence[RevisionSection]) -> List[dict[str, Any]]:
    return [s.to_dict() for s in sections]


def revision_sections_from_json(data: Any) -> List[RevisionSection]:
    if not isinstance(data, list):
        return []
    out: List[RevisionSection] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        changes = [
            RegionChange(
                region_id=str(c.get("region_id", "")),
                before=str(c.get("before", "")),
                after=str(c.get("after", "")),
            )
            for c in item.get("changes") or []
            if isinstance(c, dict)
        ]
        out.append(
            RevisionSection(
                section_id=str(item.get("section_id", "")),
                title=str(item.get("title", "Step")),
                findings=list(item.get("findings") or []),
                changes=changes,
                notes=[str(n) for n in item.get("notes") or []],
            )
        )
    return out


def _finding_row(lane: LaneId, f: Finding, *, attempt: Optional[int]) -> dict[str, Any]:
    return {
        "lane": lane,
        "attempt": attempt,
        "severity": f.severity.value if hasattr(f.severity, "value") else str(f.severity),
        "code": f.code,
        "message": f.message,
        "section": f.section,
        "bullet_index": f.bullet_index,
    }


def load_revision_log_json(path: Any) -> List[RevisionSection]:
    import json
    from pathlib import Path

    p = Path(path)
    if not p.is_file():
        return []
    try:
        return revision_sections_from_json(json.loads(p.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, ValueError):
        return []
