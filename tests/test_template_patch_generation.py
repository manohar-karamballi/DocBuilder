"""Template patch Gemini calls use schema, high token limit, and retries."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from docbuilder.evaluation.schemas import JDSchema
from docbuilder.llm.gemini import GeminiAdapter, MalformedModelJsonError
from docbuilder.template.docx_regions import DocxTemplatePatch, DocxTemplateRegion


def test_generate_template_patch_retries_on_truncated_json(monkeypatch) -> None:
    adapter = GeminiAdapter(api_key="fake")
    calls = {"n": 0}

    def fake_generate(*, model, contents, config):
        calls["n"] += 1
        if calls["n"] == 1:
            return SimpleNamespace(
                text='{"updates": {"p1": "Long summary text that gets cut off mid',
                candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name="MAX_TOKENS"))],
            )
        return SimpleNamespace(
            text=json.dumps({"updates": {"p1": "Complete summary."}}),
            candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name="STOP"))],
        )

    monkeypatch.setattr(adapter, "_generate_content_with_retry", fake_generate)
    patch = adapter._generate_template_patch(
        system_instruction="sys",
        user="user",
        temperature=0.3,
        operation="test",
    )
    assert patch == DocxTemplatePatch(updates={"p1": "Complete summary."})
    assert calls["n"] == 2


def test_generate_template_patch_raises_after_exhausted_retries(monkeypatch) -> None:
    adapter = GeminiAdapter(api_key="fake")

    def fake_generate(*, model, contents, config):
        return SimpleNamespace(
            text="not json at all",
            candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name="STOP"))],
        )

    monkeypatch.setattr(adapter, "_generate_content_with_retry", fake_generate)
    with pytest.raises(MalformedModelJsonError):
        adapter._generate_template_patch(
            system_instruction="sys",
            user="user",
            temperature=0.3,
            operation="test",
        )
