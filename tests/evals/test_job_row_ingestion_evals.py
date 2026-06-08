"""Evals: job spreadsheet row contract (columns → JobRow)."""

from __future__ import annotations

import io

import pytest

pytest.importorskip("pandas")

import pandas as pd

from docbuilder.evaluation.schemas import JobRow

pytestmark = pytest.mark.eval


def test_expected_columns_roundtrip_to_job_row() -> None:
    """Minimal Excel-like ingest: company, role, URL."""

    df = pd.DataFrame(
        [
            {
                "company_name": "Acme",
                "role_name": "Senior Engineer",
                "job_url": "https://example.com/jobs/1",
            }
        ]
    )
    buf = io.BytesIO()
    df.to_excel(buf, index=False)
    buf.seek(0)
    df2 = pd.read_excel(buf)
    row = df2.iloc[0].to_dict()
    job = JobRow.model_validate(
        {
            "company_name": str(row["company_name"]).strip(),
            "role_name": str(row["role_name"]).strip(),
            "job_url": str(row["job_url"]).strip(),
        }
    )
    assert job.company_name == "Acme"
