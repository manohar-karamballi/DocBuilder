"""KB plaintext reader."""

from __future__ import annotations

from pathlib import Path

import pytest

from docbuilder.ingest.kb_read import KB_TEXT_EXTENSIONS, read_kb_file_as_text, read_kb_plaintext_files


def test_read_kb_plaintext_files(tmp_path: Path) -> None:
    kb = tmp_path / "kb"
    kb.mkdir()
    (kb / "a.txt").write_text("hello", encoding="utf-8")
    (kb / "b.md").write_text("world", encoding="utf-8")
    (kb / "skip.pdf").write_bytes(b"%PDF")
    assert read_kb_plaintext_files(kb) == "--- a.txt ---\nhello\n\n--- b.md ---\nworld"


def test_kb_extensions_frozen() -> None:
    assert ".txt" in KB_TEXT_EXTENSIONS


def test_read_kb_docx(tmp_path: Path) -> None:
    pytest.importorskip("docx")
    from docx import Document

    p = tmp_path / "cv.docx"
    d = Document()
    d.add_paragraph("Senior Engineer at Acme")
    d.add_paragraph("Led platform migration")
    d.save(p)
    text = read_kb_file_as_text(p)
    assert text and "Acme" in text and "migration" in text


def test_read_kb_recursive(tmp_path: Path) -> None:
    kb = tmp_path / "kb"
    (kb / "sub").mkdir(parents=True)
    (kb / "sub" / "n.md").write_text("nested", encoding="utf-8")
    (kb / "root.txt").write_text("top", encoding="utf-8")
    text = read_kb_plaintext_files(kb, recursive=True)
    assert "root.txt" in text and "sub/n.md" in text and "nested" in text
