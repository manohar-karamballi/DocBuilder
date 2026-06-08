"""Tests for DOCX template region extraction and patching."""

from pathlib import Path

import pytest
from docx import Document as DocxWriter
from docx.shared import Inches

from docbuilder.template.docx_regions import (
    DocxTemplateRegion,
    apply_region_text_to_docx,
    assert_patch_keys_valid,
    editable_region_ids,
    extract_regions_from_docx,
    load_region_texts_from_docx,
    merge_region_patch,
    normalize_template_patch_updates,
)


def _fixture_docx(path: Path) -> None:
    doc = DocxWriter()
    doc.add_paragraph("First line")
    doc.add_paragraph("Second line")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "CellA"
    table.cell(0, 1).text = "CellB"
    doc.save(str(path))


def test_extract_regions_ids_and_order(tmp_path: Path) -> None:
    p = tmp_path / "t.docx"
    _fixture_docx(p)
    regions = extract_regions_from_docx(p)
    ids = [r.id for r in regions]
    assert ids == ["p0", "p1", "t0_r0_c0", "t0_r0_c1"]
    assert all(isinstance(r, DocxTemplateRegion) for r in regions)


def test_extract_regions_marks_bullet_tags_and_strips_them(tmp_path: Path) -> None:
    p = tmp_path / "bullet_tag.docx"
    doc = DocxWriter()
    doc.add_paragraph("<bullet><<EXP_BULLETS|use JD-relevant achievements>></bullet>")
    doc.save(str(p))

    regions = extract_regions_from_docx(p)

    assert regions[0].text == "<<EXP_BULLETS|use JD-relevant achievements>>"
    assert regions[0].placeholder_name == "EXP_BULLETS"
    assert regions[0].bullet_region is True


def test_apply_region_text_preserves_structure(tmp_path: Path) -> None:
    p = tmp_path / "t.docx"
    _fixture_docx(p)
    texts = load_region_texts_from_docx(p)
    texts["p1"] = "Updated second"
    out = tmp_path / "out.docx"
    apply_region_text_to_docx(p, texts, out)
    doc = DocxWriter(str(out))
    paras = [x.text for x in doc.paragraphs if x.text.strip()]
    assert paras[0] == "First line"
    assert paras[1] == "Updated second"


def test_apply_region_text_converts_markdown_strong_to_bold_runs(tmp_path: Path) -> None:
    p = tmp_path / "t.docx"
    _fixture_docx(p)
    texts = load_region_texts_from_docx(p)
    texts["p1"] = "Updated **second**"
    texts["t0_r0_c0"] = "Cell **A**"
    out = tmp_path / "out.docx"

    apply_region_text_to_docx(p, texts, out)

    doc = DocxWriter(str(out))
    para = next(x for x in doc.paragraphs if x.text == "Updated second")
    assert "**" not in para.text
    assert [run.text for run in para.runs if run.bold] == ["second"]

    cell_para = doc.tables[0].cell(0, 0).paragraphs[0]
    assert cell_para.text == "Cell A"
    assert [run.text for run in cell_para.runs if run.bold] == ["A"]


def test_apply_region_text_converts_markdown_bullet_lines_to_word_bullets(tmp_path: Path) -> None:
    p = tmp_path / "t.docx"
    _fixture_docx(p)
    texts = load_region_texts_from_docx(p)
    texts["p1"] = "- Led platform migration\n- Improved **latency** by 30%"
    texts["t0_r0_c0"] = "- Owned roadmap\n- Reduced cost"
    out = tmp_path / "out.docx"

    apply_region_text_to_docx(p, texts, out)

    doc = DocxWriter(str(out))
    paras = [x for x in doc.paragraphs if x.text in {"Led platform migration", "Improved latency by 30%"}]
    assert [p.text for p in paras] == ["Led platform migration", "Improved latency by 30%"]
    assert all("List Bullet" in p.style.name for p in paras)
    assert [run.text for run in paras[1].runs if run.bold] == ["latency"]

    cell_paras = [x for x in doc.tables[0].cell(0, 0).paragraphs if x.text.strip()]
    assert [p.text for p in cell_paras] == ["Owned roadmap", "Reduced cost"]
    assert all("List Bullet" in p.style.name for p in cell_paras)


def test_apply_region_text_preserves_template_bold_for_replacement_runs(tmp_path: Path) -> None:
    p = tmp_path / "bold_template.docx"
    doc = DocxWriter()
    para = doc.add_paragraph()
    run = para.add_run("<<NAME>>")
    run.bold = True
    doc.save(str(p))
    texts = load_region_texts_from_docx(p)
    texts["p0"] = "Jane Candidate"
    out = tmp_path / "out.docx"

    apply_region_text_to_docx(p, texts, out)

    result = DocxWriter(str(out))
    assert result.paragraphs[0].text == "Jane Candidate"
    assert [run.text for run in result.paragraphs[0].runs if run.bold] == ["Jane Candidate"]


def test_apply_region_text_keeps_template_bullet_alignment_for_multiline_points(tmp_path: Path) -> None:
    p = tmp_path / "bullet_template.docx"
    doc = DocxWriter()
    para = doc.add_paragraph("<<BULLETS>>", style="List Bullet")
    para.paragraph_format.left_indent = Inches(0.42)
    expected_indent = para.paragraph_format.left_indent
    doc.save(str(p))
    texts = load_region_texts_from_docx(p)
    texts["p0"] = "Led platform migration\nImproved latency by 30%"
    out = tmp_path / "out.docx"

    apply_region_text_to_docx(p, texts, out)

    result = DocxWriter(str(out))
    paras = [x for x in result.paragraphs if x.text.strip()]
    assert [x.text for x in paras] == ["Led platform migration", "Improved latency by 30%"]
    assert all("List Bullet" in x.style.name for x in paras)
    assert all(x.paragraph_format.left_indent == expected_indent for x in paras)


def test_apply_region_text_forces_bullets_for_bullet_tagged_template_region(tmp_path: Path) -> None:
    p = tmp_path / "bullet_tag_template.docx"
    doc = DocxWriter()
    doc.add_paragraph("<bullet><<BULLETS>></bullet>")
    doc.save(str(p))
    texts = load_region_texts_from_docx(p)
    texts["p0"] = "Owned onboarding workflow\nReduced cycle time with automation"
    out = tmp_path / "out.docx"

    apply_region_text_to_docx(p, texts, out)

    result = DocxWriter(str(out))
    paras = [x for x in result.paragraphs if x.text.strip()]
    assert [x.text for x in paras] == ["Owned onboarding workflow", "Reduced cycle time with automation"]
    assert all("List Bullet" in x.style.name for x in paras)
    assert all("<bullet>" not in x.text and "</bullet>" not in x.text for x in paras)


def test_apply_region_text_strips_generated_bullet_tags_and_bullets_contents(tmp_path: Path) -> None:
    p = tmp_path / "generated_bullet_tag.docx"
    _fixture_docx(p)
    texts = load_region_texts_from_docx(p)
    texts["p1"] = "<bullet>- Owned roadmap\n- Reduced cost</bullet>"
    out = tmp_path / "out.docx"

    apply_region_text_to_docx(p, texts, out)

    result = DocxWriter(str(out))
    paras = [x for x in result.paragraphs if x.text in {"Owned roadmap", "Reduced cost"}]
    assert [x.text for x in paras] == ["Owned roadmap", "Reduced cost"]
    assert all("List Bullet" in x.style.name for x in paras)


def test_assert_patch_keys_valid_rejects_unknown() -> None:
    valid = frozenset({"p0", "p1"})
    with pytest.raises(ValueError, match="unknown"):
        assert_patch_keys_valid(valid, {"p0": "x", "bad": "y"})


def test_merge_region_patch() -> None:
    cur = {"p0": "a", "p1": "b"}
    valid = frozenset({"p0", "p1"})
    merged = merge_region_patch(cur, {"p1": "new"}, valid)
    assert merged == {"p0": "a", "p1": "new"}


def _leader_style_manifest() -> list[DocxTemplateRegion]:
    """Minimal manifest mirroring placeholder + preamble layout."""

    return [
        DocxTemplateRegion(
            id="p0",
            kind="paragraph",
            text="Leader of Leaders | GenAI",
        ),
        DocxTemplateRegion(
            id="p1",
            kind="paragraph",
            text="<<Summary| tagline>>",
            placeholder_name="Summary",
        ),
        DocxTemplateRegion(
            id="p2",
            kind="paragraph",
            text="SUMMARY OF SKILLS",
        ),
        DocxTemplateRegion(
            id="p3",
            kind="paragraph",
            text="<<Skills| table>>",
            placeholder_name="Skills",
        ),
        DocxTemplateRegion(
            id="p7",
            kind="paragraph",
            text="Amazon, Sr. Software Development Manager",
        ),
    ]


def test_editable_region_ids_includes_preamble_before_first_placeholder() -> None:
    manifest = _leader_style_manifest()
    assert editable_region_ids(manifest) == frozenset({"p0", "p1", "p3"})


def test_normalize_template_patch_maps_placeholder_name_and_drops_headers() -> None:
    manifest = _leader_style_manifest()
    coerced = normalize_template_patch_updates(
        manifest,
        {
            "p0": "Tailored tagline",
            "Summary": "Tailored summary body",
            "p7": "Should be dropped",
            "bad": "unknown",
        },
    )
    assert coerced == {"p0": "Tailored tagline", "p1": "Tailored summary body"}
