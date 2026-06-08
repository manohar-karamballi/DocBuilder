"""Pydantic models for DocBeautifier phase (post-gauntlet checklist)."""

from __future__ import annotations

from typing import Any, List, Literal, Optional

from pydantic import BaseModel, Field, model_validator

from docbuilder.evaluation.schemas import Finding


class BeautifierChange(BaseModel):
    checklist_item: str = Field(min_length=1, description="Checklist item reference, e.g. 3 or 4")
    summary: str = Field(min_length=1)
    detail: Optional[str] = None


class DocBeautifierReviewOutput(BaseModel):
    lane: Literal["formatter"] = "formatter"
    findings: List[Finding] = Field(default_factory=list)
    planned_changes: List[BeautifierChange] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _normalize_llm_doc_beautifier_payload(cls, data: Any) -> Any:
        """
        Gemini sometimes returns alternate shapes (rubric_item vs severity, int checklist_item).
        Coerce before nested Finding / BeautifierChange validation.
        """

        if not isinstance(data, dict):
            return data
        out = dict(data)

        raw_findings = out.get("findings")
        if raw_findings is None:
            out["findings"] = []
        elif isinstance(raw_findings, list):
            fixed: List[Any] = []
            for i, item in enumerate(raw_findings):
                if not isinstance(item, dict):
                    fixed.append(item)
                    continue
                f = dict(item)
                if f.get("severity") is None:
                    alt = f.get("rubric_item") or f.get("tier") or f.get("priority")
                    if alt is not None:
                        f["severity"] = alt
                sev = f.get("severity")
                if sev is not None and isinstance(sev, str):
                    u = sev.strip().upper()
                    if u in ("P0", "P1", "P2"):
                        f["severity"] = u
                code = f.get("code")
                if code is None or (isinstance(code, str) and not code.strip()):
                    f["code"] = f"BEAUTIFIER_{i + 1}"
                if f.get("message") is None or (
                    isinstance(f.get("message"), str) and not str(f.get("message")).strip()
                ):
                    for alt in ("detail", "description", "comment", "text", "issue"):
                        v = f.get(alt)
                        if v is not None and str(v).strip():
                            f["message"] = str(v).strip()
                            break
                fixed.append(f)
            out["findings"] = fixed

        raw_pc = out.get("planned_changes")
        if raw_pc is None:
            out["planned_changes"] = []
        elif isinstance(raw_pc, list):
            pc_fixed: List[Any] = []
            for item in raw_pc:
                if not isinstance(item, dict):
                    pc_fixed.append(item)
                    continue
                p = dict(item)
                ci = p.get("checklist_item")
                if isinstance(ci, int):
                    p["checklist_item"] = str(ci)
                elif ci is not None and not isinstance(ci, str):
                    p["checklist_item"] = str(ci).strip()
                pc_fixed.append(p)
            out["planned_changes"] = pc_fixed

        return out
