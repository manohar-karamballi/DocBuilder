"""Extract editable regions from a .docx (body order) and apply content-only text patches."""

from __future__ import annotations

import re
from copy import deepcopy
from pathlib import Path
from typing import Dict, Iterator, List, Literal, Optional, Set, Tuple, Union

from docx import Document as DocxDocument
from docx.oxml import OxmlElement
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from pydantic import BaseModel, Field

from docbuilder.export.docx_inline import set_paragraph_markdown_text


class DocxTemplateRegion(BaseModel):
    """One editable text region in template traversal order."""

    id: str = Field(min_length=1)
    kind: Literal["paragraph", "table_cell"]
    # Allow empty text during iterative revisions (builder may intentionally clear a region).
    text: str
    style_name: Optional[str] = None
    # Optional placeholder metadata, parsed from text like:
    #   [[SUMMARY]]
    #   [[EXP_BULLETS|add bullets; quantify impact]]
    placeholder_name: Optional[str] = None
    placeholder_instructions: List[str] = Field(default_factory=list)
    # Template authoring hint: text wrapped in <bullet>...</bullet> should export as Word bullets.
    bullet_region: bool = False


class DocxTemplatePatch(BaseModel):
    """Content-only updates keyed by region id (subset of template regions allowed)."""

    updates: Dict[str, str] = Field(default_factory=dict)


_PLACEHOLDER_TOKEN_RE = re.compile(
    r"""
    (                           # group 1: [[...]] form
        \[\[\s*([A-Za-z0-9_.:-]+)(?:\|([^\]]+))?\s*\]\]
    )
    |
    (                           # group 4: <<...>> form (your Angular-bracket placeholders)
        <<\s*([A-Za-z0-9_.:-]+)(?:\|([^>]+))?\s*>>
    )
    """,
    re.VERBOSE,
)


_BULLET_LINE_RE = re.compile(r"^\s*(?:[-*•‣▪]|\d+[.)])\s+(?P<text>.+?)\s*$")
_BULLET_TAG_RE = re.compile(r"</?\s*bullet\s*>", re.IGNORECASE)
_MAX_AUTO_BULLET_LINE_CHARS = 240


def _has_bullet_tag(text: str) -> bool:
    return bool(_BULLET_TAG_RE.search(text or ""))


def _strip_bullet_tags(text: str) -> str:
    return _BULLET_TAG_RE.sub("", text or "").strip()


def _parse_placeholder_token(text: str) -> tuple[Optional[str], List[str]]:
    """
    Parse first placeholder token from region text.

    Supported forms:
    - ``[[FIELD]]``
    - ``[[FIELD|instruction one; instruction two]]``
    - ``<<FIELD>>``
    - ``<<FIELD|instruction one; instruction two>>``
    """

    m = _PLACEHOLDER_TOKEN_RE.search(text or "")
    if not m:
        return None, []

    # For [[...]] form, groups 2 and 3 are populated; for <<...>> form, groups 5 and 6.
    name = (m.group(2) or m.group(5) or "").strip() or None
    raw_instr = (m.group(3) or m.group(6) or "").strip()
    if not raw_instr:
        return name, []
    parts = [p.strip(" -\t\r\n") for p in re.split(r"[;\n]+", raw_instr)]
    instructions = [p for p in parts if p]
    return name, instructions


def _preamble_paragraph_region_ids(manifest: List[DocxTemplateRegion]) -> frozenset[str]:
    """
    Paragraph regions that appear before the first placeholder token.

    Typical templates keep a tagline or headline in ``p0`` without a ``[[PLACEHOLDER]]``
    token; models still need to tailor that line per job.
    """

    preamble: List[str] = []
    for r in manifest:
        if r.placeholder_name:
            break
        if r.kind == "paragraph" and (r.text or "").strip():
            preamble.append(r.id)
    return frozenset(preamble)


def editable_region_ids(manifest: List[DocxTemplateRegion]) -> frozenset[str]:
    """
    Return ids that builders may update.

    If any placeholder tokens are present, placeholder regions are editable, plus any
    preamble paragraphs before the first placeholder (e.g. tagline under the name).
    Otherwise (legacy templates), all regions are editable.
    """

    placeholder_ids = {r.id for r in manifest if r.placeholder_name}
    if placeholder_ids:
        return frozenset(placeholder_ids | _preamble_paragraph_region_ids(manifest))
    return frozenset(r.id for r in manifest)


def normalize_template_patch_updates(
    manifest: List[DocxTemplateRegion],
    updates: Dict[str, str],
) -> Dict[str, str]:
    """
    Coerce model patch keys onto editable region ids.

    - Maps placeholder names (e.g. ``Summary``) to region ids (e.g. ``p1``).
    - Drops keys for non-editable regions (section headings, employer lines).
    """

    editable = editable_region_ids(manifest)
    by_placeholder: Dict[str, str] = {}
    for r in manifest:
        if r.placeholder_name:
            by_placeholder[r.placeholder_name] = r.id
            by_placeholder[r.placeholder_name.lower()] = r.id

    coerced: Dict[str, str] = {}
    for key, text in updates.items():
        rid = key
        if rid not in editable:
            mapped = by_placeholder.get(str(key)) or by_placeholder.get(str(key).lower())
            if mapped:
                rid = mapped
        if rid in editable:
            coerced[rid] = text
    return coerced


def iter_block_items(document: DocxDocument) -> Iterator[Union[Paragraph, Table]]:
    """Yield body paragraphs and tables in document order."""

    body = document.element.body
    for el in body.iterchildren():
        if isinstance(el, CT_P):
            yield Paragraph(el, document)
        elif isinstance(el, CT_Tbl):
            yield Table(el, document)


def extract_regions_from_docx(path: Union[Path, str]) -> List[DocxTemplateRegion]:
    """
    Walk body blocks in order; emit stable region IDs for non-empty text only.

    IDs: ``p0``, ``p1``, ... for body paragraphs; ``t{table_idx}_r{row}_c{col}`` for table cells.
    """

    doc = DocxDocument(str(path))
    regions: List[DocxTemplateRegion] = []
    p_idx = 0
    t_idx = 0

    for block in iter_block_items(doc):
        if isinstance(block, Paragraph):
            raw_text = (block.text or "").strip()
            text = _strip_bullet_tags(raw_text)
            if not text:
                continue
            style = None
            try:
                style = block.style.name if block.style is not None else None
            except (AttributeError, ValueError):
                style = None
            rid = f"p{p_idx}"
            p_idx += 1
            ph_name, ph_instr = _parse_placeholder_token(text)
            regions.append(
                DocxTemplateRegion(
                    id=rid,
                    kind="paragraph",
                    text=text,
                    style_name=style,
                    placeholder_name=ph_name,
                    placeholder_instructions=ph_instr,
                    bullet_region=_has_bullet_tag(raw_text),
                )
            )
        else:
            tbl = block
            for ri, row in enumerate(tbl.rows):
                for ci, cell in enumerate(row.cells):
                    raw_text = (cell.text or "").strip()
                    text = _strip_bullet_tags(raw_text)
                    if not text:
                        continue
                    rid = f"t{t_idx}_r{ri}_c{ci}"
                    ph_name, ph_instr = _parse_placeholder_token(text)
                    regions.append(
                        DocxTemplateRegion(
                            id=rid,
                            kind="table_cell",
                            text=text,
                            style_name=None,
                            placeholder_name=ph_name,
                            placeholder_instructions=ph_instr,
                            bullet_region=_has_bullet_tag(raw_text),
                        )
                    )
            t_idx += 1

    return regions


def regions_to_text_map(regions: List[DocxTemplateRegion]) -> Dict[str, str]:
    return {r.id: r.text for r in regions}


def load_region_texts_from_docx(path: Union[Path, str]) -> Dict[str, str]:
    """Convenience: extract regions and return id -> text."""

    return regions_to_text_map(extract_regions_from_docx(path))


def assert_patch_keys_valid(valid_ids: frozenset[str], patch: Dict[str, str]) -> None:
    """Raise ValueError if patch contains unknown region IDs."""

    bad = sorted(k for k in patch if k not in valid_ids)
    if bad:
        raise ValueError(
            f"Patch contains unknown region id(s): {bad}. "
            f"Valid ids are editable template regions only: {sorted(valid_ids)}."
        )


def _style_name(paragraph: Paragraph) -> str:
    try:
        return (paragraph.style.name if paragraph.style is not None else "") or ""
    except (AttributeError, ValueError):
        return ""


def _set_style_if_available(paragraph: Paragraph, style_name: str) -> None:
    if not style_name:
        return
    try:
        paragraph.style = style_name
    except (KeyError, ValueError):
        return


def _paragraph_default_bold(paragraph: Paragraph) -> bool:
    nonempty_runs = [r for r in paragraph.runs if (r.text or "").strip()]
    if nonempty_runs and all(r.bold is True for r in nonempty_runs):
        return True
    try:
        return paragraph.style is not None and paragraph.style.font.bold is True
    except (AttributeError, ValueError):
        return False


def _copy_paragraph_properties(src: Paragraph, dest: Paragraph) -> None:
    src_ppr = src._p.pPr
    if src_ppr is None:
        return
    dest_ppr = dest._p.pPr
    if dest_ppr is not None:
        dest._p.remove(dest_ppr)
    dest._p.insert(0, deepcopy(src_ppr))


def _insert_paragraph_after(paragraph: Paragraph, *, style_name: str = "", copy_from: Optional[Paragraph] = None) -> Paragraph:
    new_p = OxmlElement("w:p")
    paragraph._p.addnext(new_p)
    new_para = Paragraph(new_p, paragraph._parent)
    if copy_from is not None:
        _copy_paragraph_properties(copy_from, new_para)
    elif style_name:
        _set_style_if_available(new_para, style_name)
    return new_para


def _text_blocks(text: str, *, default_bullet: bool, force_bullet: bool = False) -> List[Tuple[str, bool]]:
    tagged = _has_bullet_tag(str(text or ""))
    force_bullet = force_bullet or tagged
    clean_text = _strip_bullet_tags(str(text or "")) if tagged else str(text or "")
    lines = [line.strip() for line in clean_text.splitlines() if line.strip()]
    if not lines:
        return [("", False)]
    has_explicit_bullets = any(_BULLET_LINE_RE.match(line) for line in lines)
    auto_bullet_multiline = (
        not force_bullet
        and
        len(lines) > 1
        and all(len(line) <= _MAX_AUTO_BULLET_LINE_CHARS for line in lines)
        and not any(line.endswith(":") for line in lines[:-1])
    )
    list_mode = force_bullet or default_bullet or has_explicit_bullets or auto_bullet_multiline
    out: List[Tuple[str, bool]] = []
    for line in lines:
        m = _BULLET_LINE_RE.match(line)
        if m:
            out.append((m.group("text").strip(), True))
        else:
            out.append((line, list_mode))
    return out


def _set_paragraph_text(paragraph: Paragraph, text: str, *, force_bullet: bool = False) -> None:
    original_style = _style_name(paragraph)
    default_bullet = "list" in original_style.lower() or "bullet" in original_style.lower()
    default_bold = _paragraph_default_bold(paragraph)
    force_bullet = force_bullet or _has_bullet_tag(paragraph.text or "") or _has_bullet_tag(text)
    blocks = _text_blocks(text, default_bullet=default_bullet, force_bullet=force_bullet)
    current = paragraph
    for idx, (line, is_bullet) in enumerate(blocks):
        target = paragraph if idx == 0 else _insert_paragraph_after(current, style_name=original_style, copy_from=current)
        if is_bullet and not default_bullet:
            _set_style_if_available(target, "List Bullet")
        elif idx > 0:
            _set_style_if_available(target, original_style)
        set_paragraph_markdown_text(target, line, default_bold=default_bold)
        current = target


def _set_cell_text(cell, text: str, *, force_bullet: bool = False) -> None:
    force_bullet = force_bullet or _has_bullet_tag(cell.text or "") or _has_bullet_tag(text)
    if not cell.paragraphs:
        cell.add_paragraph()
    first = cell.paragraphs[0]
    for paragraph in list(cell.paragraphs)[1:]:
        el = paragraph._element
        parent = el.getparent()
        if parent is not None:
            parent.remove(el)
    _set_paragraph_text(first, text, force_bullet=force_bullet)


def apply_region_text_to_docx(
    template_path: Union[Path, str],
    region_texts: Dict[str, str],
    output_path: Union[Path, str],
    *,
    bullet_region_ids: Optional[Set[str]] = None,
) -> None:
    """
    Copy template layout by opening ``template_path``, rewriting region texts from ``region_texts``.

    Regions are resolved with the same traversal rules as :func:`extract_regions_from_docx`.
    Every extracted region id must have a key in ``region_texts`` (values may equal original).
    """

    template_path = Path(template_path)
    output_path = Path(output_path)
    doc = DocxDocument(str(template_path))
    bullet_region_ids = set(bullet_region_ids or set())

    # Collect ids first; applying text can insert new bullet paragraphs.
    targets: List[Tuple[str, Union[Paragraph, object], bool]] = []
    p_idx = 0
    t_idx = 0

    for block in iter_block_items(doc):
        if isinstance(block, Paragraph):
            text = (block.text or "").strip()
            if not text:
                continue
            rid = f"p{p_idx}"
            p_idx += 1
            targets.append((rid, block, _has_bullet_tag(text) or rid in bullet_region_ids))
        else:
            tbl = block
            for ri, row in enumerate(tbl.rows):
                for ci, cell in enumerate(row.cells):
                    raw_text = (cell.text or "").strip()
                    if not raw_text:
                        continue
                    rid = f"t{t_idx}_r{ri}_c{ci}"
                    targets.append((rid, cell, _has_bullet_tag(raw_text) or rid in bullet_region_ids))
            t_idx += 1

    seen_ids = [rid for rid, _, _ in targets]
    for rid in seen_ids:
        if rid not in region_texts:
            raise ValueError(f"Missing text for region {rid} in region_texts")

    manifest_ids = frozenset(seen_ids)
    extra = sorted(k for k in region_texts if k not in manifest_ids)
    if extra:
        raise ValueError(f"region_texts contains unknown region id(s): {extra}")

    for rid, target, force_bullet in targets:
        if isinstance(target, Paragraph):
            _set_paragraph_text(target, region_texts[rid], force_bullet=force_bullet)
        else:
            _set_cell_text(target, region_texts[rid], force_bullet=force_bullet)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))


def merge_region_patch(current: Dict[str, str], patch: Dict[str, str], valid_ids: frozenset[str]) -> Dict[str, str]:
    """Return updated map; validates patch keys."""

    assert_patch_keys_valid(valid_ids, patch)
    out = dict(current)
    out.update(patch)
    return out
