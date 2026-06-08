"""LevelCalibrator.md is read fresh for prompts (not frozen at import)."""

from __future__ import annotations

import docbuilder.llm.prompts as prompts_mod
from docbuilder.evaluation.schemas import JDSchema


def test_level_calibrator_brief_reads_file(monkeypatch, tmp_path) -> None:
    brief_path = tmp_path / "LevelCalibrator.md"
    brief_path.write_text("Custom rule: remove all headcounts.", encoding="utf-8")
    monkeypatch.setattr(prompts_mod, "_LEVEL_CALIB_PATHS", (brief_path,))
    assert "headcounts" in prompts_mod.level_calibrator_brief()


def test_lane_system_prompt_includes_fresh_brief(monkeypatch, tmp_path) -> None:
    brief_path = tmp_path / "LevelCalibrator.md"
    brief_path.write_text("Rule X from disk.", encoding="utf-8")
    monkeypatch.setattr(prompts_mod, "_LEVEL_CALIB_PATHS", (brief_path,))
    text = prompts_mod.lane_system_prompt("level_calibrator")
    assert "Rule X from disk." in text


def test_multi_lane_addon_only_when_lane_requested() -> None:
    jd = JDSchema(seniority_guess="manager")
    empty = prompts_mod.level_calibrator_multi_lane_addon(["ats"], jd)
    assert empty == ""
    filled = prompts_mod.level_calibrator_multi_lane_addon(["level_calibrator"], jd)
    assert "Level calibrator" in filled
    assert "headcount" in filled.lower()
