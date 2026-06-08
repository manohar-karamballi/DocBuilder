"""JSON parsing helpers for Gemini structured outputs."""

from __future__ import annotations

import json

import pytest

from docbuilder.evaluation.schemas import JDSchema
from docbuilder.llm.gemini import (
    MalformedModelJsonError,
    _extract_first_json_object,
    _parse_json_object,
    _repair_truncated_json,
)
from docbuilder.llm.gemini_schema import (
    DOCX_TEMPLATE_PATCH_GEMINI_SCHEMA,
    normalize_template_patch_payload,
    sanitize_schema_for_gemini,
)
from docbuilder.template.docx_regions import DocxTemplatePatch


def test_parse_json_object_from_markdown_fence() -> None:
    payload = {"must_have": ["Python"], "nice_to_have": []}
    text = f"Here is JSON:\n```json\n{json.dumps(payload)}\n```"
    assert _parse_json_object(text) == payload


def test_parse_json_object_repairs_truncated_string() -> None:
    truncated = '{"title_guess": "Engineer", "must_have": ["Python", "AWS and cloud'
    repaired = _repair_truncated_json(truncated)
    data = json.loads(repaired)
    assert data["title_guess"] == "Engineer"
    assert data["must_have"][0] == "Python"


def test_parse_json_object_extracts_first_balanced_object() -> None:
    text = 'noise {"a": 1, "b": {"c": 2}} trailing'
    assert _parse_json_object(text) == {"a": 1, "b": {"c": 2}}


def test_extract_first_json_object_returns_partial_when_unclosed() -> None:
    text = '{"must_have": ["one", "two'
    blob = _extract_first_json_object(text)
    assert blob.startswith('{"must_have"')


def test_parse_json_object_empty_raises() -> None:
    with pytest.raises(MalformedModelJsonError):
        _parse_json_object("   ")


def test_parse_json_object_repairs_truncated_template_updates() -> None:
    truncated = (
        '{"updates": {"p1": "Strategic Engineering Leader with 25+ years of experience, '
        "including nearly 10 years at Amazon, architecting mission-critical, planet-scale "
        'infrastructure and leading multiple global charters for AWS Applied AI S'
    )
    data = _parse_json_object(truncated)
    assert "updates" in data
    assert data["updates"]["p1"].startswith("Strategic Engineering Leader")


def test_docx_patch_gemini_schema_has_no_additional_properties() -> None:
    import json

    text = json.dumps(DOCX_TEMPLATE_PATCH_GEMINI_SCHEMA)
    assert "additionalProperties" not in text
    assert "additional_properties" not in text


def test_sanitize_schema_for_gemini_strips_additional_properties() -> None:
    raw = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "updates": {"type": "object", "additionalProperties": {"type": "string"}},
        },
    }
    cleaned = sanitize_schema_for_gemini(raw)
    assert "additionalProperties" not in json.dumps(cleaned)


def test_normalize_template_patch_payload_accepts_array_updates() -> None:
    data = {
        "updates": [
            {"region_id": "p1", "text": "Summary line."},
            {"region_id": "p2", "text": "Another region."},
        ]
    }
    normalized = normalize_template_patch_payload(data)
    patch = DocxTemplatePatch.model_validate(normalized)
    assert patch.updates == {"p1": "Summary line.", "p2": "Another region."}


def test_normalize_template_patch_payload_keeps_dict_updates() -> None:
    data = {"updates": {"p1": "Legacy dict form."}}
    assert normalize_template_patch_payload(data) == data


def test_jd_schema_validate_from_repaired_payload() -> None:
    truncated = (
        '{"title_guess": "Staff Engineer", "seniority_guess": "IC", '
        '"emphasis": "tech", "must_have": ["Kubernetes", "Go"], "nice_to_have": ["Graph'
    )
    data = _parse_json_object(truncated)
    jd = JDSchema.model_validate(data)
    assert jd.title_guess == "Staff Engineer"
    assert "Kubernetes" in jd.must_have
