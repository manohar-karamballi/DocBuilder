"""Load :class:`~docbuilder.evaluation.schemas.JobRow` from Excel."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import pandas as pd

from docbuilder.evaluation.schemas import JobRow


def load_job_rows(path: Path) -> list[JobRow]:
    """Read spreadsheet; columns matched case-insensitively."""

    df = pd.read_excel(path)
    cols = {c.lower().strip().replace(" ", "_"): c for c in df.columns}

    def col(*names: str) -> Optional[str]:
        for n in names:
            key = n.lower().replace(" ", "_")
            if key in cols:
                return cols[key]
        return None

    c_company = col("company_name", "company")
    c_role = col("role_name", "role", "title")
    c_url = col("job_url", "url", "link")
    c_job_id = col("job_id", "jobid", "id", "requisition_id", "req_id")
    if not all([c_company, c_role, c_url]):
        raise ValueError(
            "Spreadsheet needs columns company_name (or company), "
            "role_name (or role/title), job_url (or url/link)."
        )

    rows: list[JobRow] = []
    for _, r in df.iterrows():
        company = r[c_company]
        role = r[c_role]
        url = r[c_url]
        if pd.isna(company) or pd.isna(role) or pd.isna(url):
            continue
        s_company, s_role, s_url = str(company).strip(), str(role).strip(), str(url).strip()
        if not s_company or not s_role or not s_url:
            continue
        job_id_val: Optional[str] = None
        if c_job_id is not None and not pd.isna(r[c_job_id]):
            jid = str(r[c_job_id]).strip()
            if jid:
                job_id_val = jid
        rows.append(
            JobRow(
                company_name=s_company,
                role_name=s_role,
                job_url=s_url,
                job_id=job_id_val,
            )
        )
    return rows
