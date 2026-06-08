"""Optional live Gemini smoke tests — run with GEMINI_API_KEY set."""

from __future__ import annotations

from typing import Optional

import pytest
from google.genai.errors import ClientError

from docbuilder.evaluation.schemas import JDSchema, ResumeContent
from docbuilder.llm import GeminiAdapter
from docbuilder.pipeline import run_gauntlet_with_hooks

pytestmark = [pytest.mark.eval, pytest.mark.live_llm]

_SKIP_NO_KEY = (
    "live_llm: no API key visible to this pytest process. "
    "Fix: run pytest from the same terminal where you `export GEMINI_API_KEY=...`, "
    "or prefix the command: GEMINI_API_KEY=... python3 -m pytest ... "
    "If both GOOGLE_API_KEY and GEMINI_API_KEY exist, only GOOGLE_API_KEY is used — unset or align them. "
    "IDE Test panels often do not load shell exports — use Integrated Terminal or env config."
)

_INVALID_KEY_HINT = (
    "Google returned API_KEY_INVALID (400). The **exact key string** sent to "
    "generativelanguage.googleapis.com was rejected.\n"
    "  • If **both** GOOGLE_API_KEY and GEMINI_API_KEY are set, google-genai uses "
    "**GOOGLE_API_KEY first**. Unset the other or make them identical.\n"
    "  • Other apps may only read GEMINI_API_KEY — DocBuilder/tests now match SDK precedence.\n"
    "  • Create/fix keys: https://aistudio.google.com/apikey ; GCP restrictions: README.\n"
    "Run: python3 scripts/verify_gemini_key.py"
)


def _fail_if_invalid_api_key(exc: ClientError) -> None:
    msg = (exc.message or str(exc) or "").lower()
    if exc.code == 400 and ("api key" in msg or "invalid_argument" in msg or "invalid api" in msg):
        pytest.fail(f"{_INVALID_KEY_HINT}\n\nOriginal error: {exc!r}")


def test_gemini_adapter_review_lane_smoke(gemini_key: Optional[str]) -> None:
    if not gemini_key:
        pytest.skip(_SKIP_NO_KEY)

    jd = JDSchema(must_have=["Python"], title_guess="Backend Engineer")
    resume = ResumeContent(
        summary="Python engineer",
        skills=["Python", "Kubernetes"],
        experience=[],
    )
    adapter = GeminiAdapter(api_key=gemini_key)
    try:
        r = adapter.review_lane("ats", resume, jd, 1)
    except ClientError as e:
        _fail_if_invalid_api_key(e)
        raise
    assert r.lane == "ats"
    assert r.findings is not None


def test_gemini_full_gauntlet_tiny(gemini_key: Optional[str]) -> None:
    if not gemini_key:
        pytest.skip(_SKIP_NO_KEY)

    jd = JDSchema(must_have=["Python"], title_guess="Engineer")
    resume = ResumeContent(
        summary="Experienced Python developer building APIs and data pipelines.",
        skills=["Python", "SQL", "Docker"],
        experience=[],
    )
    adapter = GeminiAdapter(api_key=gemini_key)
    try:
        out = run_gauntlet_with_hooks(
            jd,
            resume,
            adapter.as_reviewer(),
            adapter.as_builder(),
            lane_order=("ats", "recruiter"),
            max_iters_per_lane=2,
        )
    except ClientError as e:
        _fail_if_invalid_api_key(e)
        raise
    assert out.final_resume.summary
    assert out.audit_trail
