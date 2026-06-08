"""Ingest helpers: job spreadsheets, HTML → text, KB files."""

from docbuilder.ingest.jobs import load_job_rows
from docbuilder.ingest.kb_read import (
    KB_RESUME_EXTENSIONS,
    KB_SUPPORTED_EXTENSIONS,
    KB_TEXT_EXTENSIONS,
    list_kb_text_files,
    read_kb_file_as_text,
    read_kb_plaintext_files,
)
from docbuilder.ingest.listing_fetch import ListingFetchResult, fetch_listing_job_text
from docbuilder.ingest.web_text import fetch_url_text

__all__ = [
    "load_job_rows",
    "fetch_url_text",
    "fetch_listing_job_text",
    "ListingFetchResult",
    "KB_TEXT_EXTENSIONS",
    "KB_RESUME_EXTENSIONS",
    "KB_SUPPORTED_EXTENSIONS",
    "list_kb_text_files",
    "read_kb_file_as_text",
    "read_kb_plaintext_files",
]
