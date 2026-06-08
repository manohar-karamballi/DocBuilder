"""Read knowledge-base files for resume synthesis (text + common resume formats)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger(__name__)

# Plain text / CSV
KB_TEXT_EXTENSIONS = frozenset({".txt", ".md", ".markdown", ".csv"})
# Other resumes and documents (text extracted)
KB_RESUME_EXTENSIONS = frozenset({".pdf", ".docx"})
# Everything the pipeline can turn into context for the model
KB_SUPPORTED_EXTENSIONS = frozenset(KB_TEXT_EXTENSIONS | KB_RESUME_EXTENSIONS)


def _read_plain(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _extract_pdf(path: Path) -> Optional[str]:
    try:
        from pypdf import PdfReader
    except ImportError:
        logger.warning(
            "Skipping %s: install pypdf for PDF support (e.g. pip install pypdf).",
            path.name,
        )
        return None
    try:
        reader = PdfReader(str(path))
        parts: list[str] = []
        for page in reader.pages:
            parts.append(page.extract_text() or "")
        return "\n".join(parts).strip()
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not read PDF %s: %s", path.name, e)
        return None


def _extract_docx(path: Path) -> Optional[str]:
    try:
        from docx import Document
    except ImportError:
        logger.warning(
            "Skipping %s: install python-docx for Word support (e.g. pip install python-docx).",
            path.name,
        )
        return None
    try:
        doc = Document(str(path))
        lines = [p.text for p in doc.paragraphs if p.text and p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if c.text.strip()]
                if cells:
                    lines.append(" | ".join(cells))
        return "\n".join(lines).strip()
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not read DOCX %s: %s", path.name, e)
        return None


def read_kb_file_as_text(path: Path) -> Optional[str]:
    """Return extracted UTF-8 text for one knowledge file, or ``None`` if skipped/unreadable."""

    suf = path.suffix.lower()
    if suf in KB_TEXT_EXTENSIONS:
        try:
            return _read_plain(path)
        except OSError as e:
            logger.warning("Could not read %s: %s", path.name, e)
            return None
    if suf == ".pdf":
        return _extract_pdf(path)
    if suf == ".docx":
        return _extract_docx(path)
    return None


def list_kb_text_files(
    directory: Path,
    *,
    recursive: bool = False,
    max_files: int = 100,
) -> List[Path]:
    """Return sorted paths to knowledge files (text + PDF + Word; cap ``max_files``)."""

    if not directory.is_dir():
        return []
    if recursive:
        found = [
            p
            for p in directory.rglob("*")
            if p.is_file() and p.suffix.lower() in KB_SUPPORTED_EXTENSIONS
        ]
        found.sort(key=lambda x: str(x).lower())
        return found[:max_files]
    found = [
        p
        for p in directory.iterdir()
        if p.is_file() and p.suffix.lower() in KB_SUPPORTED_EXTENSIONS
    ]
    found.sort(key=lambda x: x.name.lower())
    return found[:max_files]


def read_kb_plaintext_files(
    directory: Path,
    max_chars: int = 48_000,
    *,
    recursive: bool = False,
    max_files: int = 100,
) -> str:
    """
    Concatenate text extracted from all supported knowledge files under ``directory``.

    Skips files that fail to decode or need optional dependencies. Truncates near ``max_chars``.
    """

    paths = list_kb_text_files(directory, recursive=recursive, max_files=max_files)
    parts: list[str] = []
    total = 0
    for p in paths:
        text = read_kb_file_as_text(p)
        if not text:
            continue
        rel = p.name if not recursive else str(p.relative_to(directory))
        header = f"\n\n--- {rel} ---\n"
        chunk = header + text
        if total + len(chunk) > max_chars:
            remain = max_chars - total
            if remain > 0:
                parts.append(chunk[:remain] + "\n[truncated]")
            break
        parts.append(chunk)
        total += len(chunk)
    return "".join(parts).strip()
