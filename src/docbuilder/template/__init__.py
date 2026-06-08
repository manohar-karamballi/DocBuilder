"""DOCX template preservation (region extraction and patch application)."""

from docbuilder.template.docx_regions import (
    DocxTemplatePatch,
    DocxTemplateRegion,
    apply_region_text_to_docx,
    assert_patch_keys_valid,
    extract_regions_from_docx,
    iter_block_items,
    load_region_texts_from_docx,
    merge_region_patch,
)

__all__ = [
    "DocxTemplatePatch",
    "DocxTemplateRegion",
    "apply_region_text_to_docx",
    "assert_patch_keys_valid",
    "extract_regions_from_docx",
    "iter_block_items",
    "load_region_texts_from_docx",
    "merge_region_patch",
]
