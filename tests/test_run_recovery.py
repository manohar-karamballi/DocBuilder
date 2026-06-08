"""Tests for disk-backed run recovery helpers."""

from __future__ import annotations

import json
from pathlib import Path

from docbuilder.evaluation.schemas import JobRow
from docbuilder.ui.run_recovery import (
    ListingStatus,
    batch_pending_indices_from_manifest,
    classify_listing_status,
    find_latest_matching_run,
    job_list_fingerprint,
    persist_jd_json,
    read_run_meta,
    spreadsheet_matches_run,
    summarize_run_status,
    write_run_meta,
)


def _jobs(n: int = 2) -> list[JobRow]:
    return [
        JobRow(company_name=f"Co{i}", role_name=f"Role{i}", job_url=f"https://example.com/{i}")
        for i in range(n)
    ]


def test_job_list_fingerprint_preserves_order() -> None:
    jobs = _jobs(3)
    assert job_list_fingerprint(jobs) == [
        "https://example.com/0",
        "https://example.com/1",
        "https://example.com/2",
    ]


def test_write_and_read_run_meta(tmp_path: Path) -> None:
    jobs = _jobs(2)
    write_run_meta(
        tmp_path,
        jobs=jobs,
        spreadsheet_path="/tmp/jobs.xlsx",
        workflow_mode="batch",
        generation_in_progress=True,
    )
    meta = read_run_meta(tmp_path)
    assert meta is not None
    assert meta["job_count"] == 2
    assert meta["workflow_mode"] == "batch"
    assert meta["generation_in_progress"] is True
    assert meta["job_urls"] == job_list_fingerprint(jobs)


def test_spreadsheet_mismatch_detects_url_change(tmp_path: Path) -> None:
    jobs = _jobs(2)
    write_run_meta(tmp_path, jobs=jobs)
    changed = [
        JobRow(company_name="Co0", role_name="Role0", job_url="https://other.com/0"),
        JobRow(company_name="Co1", role_name="Role1", job_url="https://example.com/1"),
    ]
    err = spreadsheet_matches_run(tmp_path, changed)
    assert err is not None
    assert "different job listing" in err


def test_classify_listing_status_batch(tmp_path: Path) -> None:
    out = tmp_path / "batch_jobs" / "0" / "output"
    out.mkdir(parents=True)
    assert classify_listing_status(tmp_path, 0, batch_mode=True) == ListingStatus.NOT_STARTED
    (out / "draft_resume.json").write_text("{}", encoding="utf-8")
    assert classify_listing_status(tmp_path, 0, batch_mode=True) == ListingStatus.DRAFT_READY
    (out / "final_resume.json").write_text("{}", encoding="utf-8")
    assert classify_listing_status(tmp_path, 0, batch_mode=True) == ListingStatus.FINALIZED


def test_classify_generation_partial_from_checkpoint(tmp_path: Path) -> None:
    out = tmp_path / "batch_jobs" / "1" / "output"
    out.mkdir(parents=True)
    (out / "gauntlet_checkpoint.json").write_text("{}", encoding="utf-8")
    assert classify_listing_status(tmp_path, 1, batch_mode=True) == ListingStatus.GENERATION_PARTIAL


def test_find_latest_matching_run_picks_newest(tmp_path: Path) -> None:
    jobs = _jobs(2)
    older = tmp_path / "aaaolder"
    newer = tmp_path / "zzznewer"
    for run in (older, newer):
        run.mkdir()
        write_run_meta(run, jobs=jobs, workflow_mode="batch")
    meta = read_run_meta(newer)
    assert meta is not None
    meta["last_updated_epoch"] = 9999999999.0
    (newer / "run_meta.json").write_text(json.dumps(meta), encoding="utf-8")

    found = find_latest_matching_run(jobs, runs_base=tmp_path)
    assert found == newer


def test_summarize_run_status_counts(tmp_path: Path) -> None:
    jobs = _jobs(3)
    write_run_meta(tmp_path, jobs=jobs, workflow_mode="batch", generation_in_progress=True)
    manifest_dir = tmp_path / "batch_jobs"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    (manifest_dir / "manifest.json").write_text(
        json.dumps({"pending_indices": [2]}),
        encoding="utf-8",
    )
    out0 = tmp_path / "batch_jobs" / "0" / "output"
    out0.mkdir(parents=True)
    (out0 / "draft_resume.json").write_text("{}", encoding="utf-8")
    out1 = tmp_path / "batch_jobs" / "1" / "output"
    out1.mkdir(parents=True)
    (out1 / "final_resume.json").write_text("{}", encoding="utf-8")

    summary = summarize_run_status(tmp_path, jobs, batch_mode=True)
    assert summary.draft_ready == 1
    assert summary.finalized == 1
    assert summary.not_started == 1
    assert summary.pending_finalize == 1
    assert summary.generation_in_progress is True


def test_batch_pending_indices_from_manifest() -> None:
    assert batch_pending_indices_from_manifest({"pending_indices": [2, 3]}, 5) == [2, 3]
    assert batch_pending_indices_from_manifest({"completed_through": 1}, 4) == [2, 3]


def test_persist_jd_json_one_on_one(tmp_path: Path) -> None:
    path = persist_jd_json(tmp_path, 0, '{"title": "Eng"}', batch_mode=False)
    assert path == tmp_path / "jd.json"
    assert path.read_text(encoding="utf-8") == '{"title": "Eng"}'
