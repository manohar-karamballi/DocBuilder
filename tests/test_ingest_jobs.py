"""Spreadsheet job ingest."""

from __future__ import annotations

import pandas as pd
import pytest

from docbuilder.evaluation.schemas import JobRow
from docbuilder.ingest.jobs import load_job_rows


def test_load_job_rows(tmp_path) -> None:
    p = tmp_path / "jobs.xlsx"
    df = pd.DataFrame(
        {
            "Company_Name": ["Acme", "Beta"],
            "role": ["Engineer", "PM"],
            "job_url": ["https://a.example/j1", "https://b.example/j2"],
        }
    )
    df.to_excel(p, index=False)
    rows = load_job_rows(p)
    assert rows == [
        JobRow(company_name="Acme", role_name="Engineer", job_url="https://a.example/j1"),
        JobRow(company_name="Beta", role_name="PM", job_url="https://b.example/j2"),
    ]
