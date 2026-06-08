"""Candidate profile loading for apply automation."""

from __future__ import annotations

import json

import pytest

from docbuilder.config import CONFIG_FILENAME, clear_config_cache
from docbuilder.apply.profile import load_candidate_profile


@pytest.fixture(autouse=True)
def _reset_config_cache() -> None:
    clear_config_cache()
    yield
    clear_config_cache()


def test_load_candidate_profile_from_config(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / CONFIG_FILENAME).write_text(
        json.dumps(
            {
                "candidate_profile": {
                    "name": "Manohar Karamballi",
                    "gender": "Male",
                    "education": "Bachelor of Engineering, Computer Science",
                    "email": "test@example.com",
                    "phone": "555-0100",
                    "Willingness_to_travel": "Yes",
                    "field_mappings": {
                        "Willingness_to_travel": ["willing to travel", "travel required"]
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    clear_config_cache()
    prof = load_candidate_profile()
    assert prof.full_name == "Manohar Karamballi"
    assert prof.first_name == "Manohar"
    assert prof.last_name == "Karamballi"
    assert prof.gender == "Male"
    assert prof.education == "Bachelor of Engineering, Computer Science"
    assert prof.email == "test@example.com"
    assert prof.phone == "555-0100"
    assert prof.extra_fields["Willingness_to_travel"] == "Yes"
    assert "willing to travel" in prof.patterns_for("Willingness_to_travel")
