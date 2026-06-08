"""Fill report summary tests."""

from __future__ import annotations

from docbuilder.apply.fill_report import FillReport


def test_fill_report_summary_lines() -> None:
    report = FillReport()
    report.add("email", "filled", "Matched label", value_preview="a@b.com")
    report.add("linkedin_url", "no_value", "No value configured")
    report.add("Willingness_to_travel", "not_found", "No control matched")
    lines = report.summary_lines()
    assert any("Filled" in line and "email" in line for line in lines)
    assert any("Skipped" in line and "linkedin_url" in line for line in lines)
    assert any("Not found" in line and "Willingness_to_travel" in line for line in lines)
