"""Initial DOCX template drafting should not preserve sample resume content."""

from __future__ import annotations

import json
from types import SimpleNamespace

from docbuilder.evaluation.schemas import JDSchema
from docbuilder.llm.gemini import GeminiAdapter
from docbuilder.template.docx_regions import DocxTemplateRegion


def test_draft_template_regions_treats_template_text_as_sample(monkeypatch) -> None:
    adapter = GeminiAdapter(api_key="fake")
    seen: dict[str, str] = {}

    def fake_generate(*, model, contents, config):
        seen["contents"] = contents
        seen["system"] = config.system_instruction
        seen["mime"] = config.response_mime_type
        seen["schema"] = config.response_schema
        seen["max_tokens"] = config.max_output_tokens
        return SimpleNamespace(
            text=json.dumps(
                {
                    "updates": {
                        "p1": "Built Python automation for fraud operations using grounded candidate facts."
                    }
                }
            )
        )

    monkeypatch.setattr(adapter, "_generate_content_with_retry", fake_generate)
    manifest = [
        DocxTemplateRegion(id="p0", kind="paragraph", text="Experience"),
        DocxTemplateRegion(id="p1", kind="paragraph", text="Sample person led Java marketing projects."),
    ]

    out = adapter.draft_template_regions(
        JDSchema(must_have=["Python", "fraud operations"]),
        manifest,
        extra_context="Candidate has Python automation experience in fraud operations.",
    )

    assert out["p0"] == "Experience"
    assert out["p1"] == "Built Python automation for fraud operations using grounded candidate facts."
    assert seen["mime"] == "application/json"
    assert seen["schema"] is not None
    assert seen["max_tokens"] >= 8192
    assert "layout/sample" in seen["system"]
    assert "Do not copy sample" in seen["system"]
    assert "TEMPLATE LAYOUT/STRUCTURE ONLY" in seen["contents"]
    assert "SOURCE OF TRUTH" in seen["contents"]
    assert "fraud operations" in seen["contents"]
    assert "JD's must-have requirements" in seen["system"]
    assert "generic resume wording is a defect" in seen["system"]
