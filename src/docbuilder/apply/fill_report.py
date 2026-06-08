"""Structured outcomes from portal form auto-fill."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Literal

FillStatus = Literal["filled", "no_value", "not_found", "failed"]


@dataclass
class FieldFillOutcome:
    field_key: str
    status: FillStatus
    reason: str
    value_preview: str = ""


@dataclass
class FillReport:
    outcomes: List[FieldFillOutcome] = field(default_factory=list)

    def add(
        self,
        field_key: str,
        status: FillStatus,
        reason: str,
        *,
        value_preview: str = "",
    ) -> None:
        self.outcomes.append(
            FieldFillOutcome(
                field_key=field_key,
                status=status,
                reason=reason,
                value_preview=value_preview,
            )
        )

    def filled_keys(self) -> List[str]:
        return [o.field_key for o in self.outcomes if o.status == "filled"]

    def not_found(self) -> List[FieldFillOutcome]:
        return [o for o in self.outcomes if o.status == "not_found"]

    def skipped_no_value(self) -> List[FieldFillOutcome]:
        return [o for o in self.outcomes if o.status == "no_value"]

    def failed(self) -> List[FieldFillOutcome]:
        return [o for o in self.outcomes if o.status == "failed"]

    def summary_lines(self) -> List[str]:
        lines: List[str] = []
        filled = self.filled_keys()
        if filled:
            lines.append(f"Filled ({len(filled)}): {', '.join(filled)}")
        for o in self.not_found():
            lines.append(f"Not found on form — {o.field_key}: {o.reason}")
        for o in self.skipped_no_value():
            lines.append(f"Skipped (no value in config) — {o.field_key}: {o.reason}")
        for o in self.failed():
            lines.append(f"Failed — {o.field_key}: {o.reason}")
        return lines
