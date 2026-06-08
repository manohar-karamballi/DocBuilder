"""Small helpers for writing inline markdown-like emphasis to DOCX runs."""

from __future__ import annotations

from typing import Iterator, Tuple


def iter_strong_segments(text: str) -> Iterator[Tuple[str, bool]]:
    """Yield ``(segment, is_bold)`` for simple ``**bold**`` spans.

    Unmatched ``**`` markers are left as literal text so malformed content does
    not silently disappear.
    """

    pos = 0
    while pos < len(text):
        start = text.find("**", pos)
        if start == -1:
            yield text[pos:], False
            return
        end = text.find("**", start + 2)
        if end == -1:
            yield text[pos:], False
            return
        if start > pos:
            yield text[pos:start], False
        if end > start + 2:
            yield text[start + 2 : end], True
        pos = end + 2


def clear_paragraph_runs(paragraph) -> None:
    """Remove runs while keeping paragraph-level style/properties."""

    for run in list(paragraph.runs):
        el = run._element
        parent = el.getparent()
        if parent is not None:
            parent.remove(el)


def set_paragraph_markdown_text(paragraph, text: str, *, default_bold: bool = False) -> None:
    """Replace paragraph text, converting ``**strong**`` spans to bold runs.

    ``default_bold`` carries forward template formatting for placeholders whose
    original run/style was already bold.
    """

    clear_paragraph_runs(paragraph)
    for segment, is_bold in iter_strong_segments(text):
        if not segment:
            continue
        run = paragraph.add_run(segment)
        if is_bold or default_bold:
            run.bold = True
