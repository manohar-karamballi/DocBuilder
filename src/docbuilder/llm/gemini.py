"""Google Gemini client wiring for structured reviewer and builder steps."""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Sequence

from google import genai
from google.genai import types

from docbuilder.evaluation.doc_beautifier_schemas import DocBeautifierReviewOutput
from docbuilder.evaluation.schemas import JDSchema, LaneId, LaneReviewResult, MultiLaneReviewResult, ResumeContent
from docbuilder.candidate import candidate_name
from docbuilder.llm.cover_letter_prompts import (
    COVER_LETTER_SYSTEM,
    build_cover_letter_prompt,
    build_cover_letter_regenerate_prompt,
)
from docbuilder.llm.doc_beautifier_prompts import doc_beautifier_reviewer_system
from docbuilder.llm.gemini_schema import (
    DOCX_TEMPLATE_PATCH_GEMINI_SCHEMA,
    normalize_template_patch_payload,
    sanitize_schema_for_gemini,
)
from docbuilder.llm.masking import format_masked_api_key
from docbuilder.llm.gemini_errors import summarize_google_api_error
from docbuilder.llm.rate_limit import (
    DailyQuotaExceededError,
    estimate_text_tokens,
    get_rate_limiter,
    is_rate_limit_error,
    max_attempts_for_error,
    sleep_for_retry,
)
from docbuilder.llm.usage_tracker import (
    LLMCallContext,
    llm_call_context,
    record_llm_call_complete,
    record_llm_call_start,
)
from docbuilder.llm.prompts import (
    lane_system_prompt,
    level_calibrator_builder_addon,
    level_calibrator_draft_addon,
    level_calibrator_multi_lane_addon,
)
from docbuilder.pipeline.template_guard import assert_same_resume_template
from docbuilder.template.docx_regions import (
    DocxTemplatePatch,
    DocxTemplateRegion,
    assert_patch_keys_valid,
    editable_region_ids,
    merge_region_patch,
    normalize_template_patch_updates,
)

logger = logging.getLogger(__name__)


class ModelUnavailableError(RuntimeError):
    """Raised when model is unavailable after retry budget is exhausted."""

    def __init__(
        self,
        message: str,
        *,
        cause_exc: Exception | None = None,
        attempts: int = 0,
    ) -> None:
        super().__init__(message)
        self.cause_exc = cause_exc
        self.attempts = attempts
        self.google_detail = summarize_google_api_error(cause_exc)


class MalformedModelJsonError(ValueError):
    """Gemini returned text that could not be parsed as JSON after repair attempts."""


def _default_review_model() -> str:
    # Default works on the free Developer API; override if your key/region needs another id.
    return os.environ.get("GEMINI_MODEL_REVIEW", "gemini-2.5-flash")


def _default_build_model() -> str:
    return os.environ.get("GEMINI_MODEL_BUILD", "gemini-2.5-flash")


def _default_template_patch_max_output_tokens() -> int:
    raw = os.environ.get("GEMINI_TEMPLATE_PATCH_MAX_OUTPUT_TOKENS", "16384").strip()
    try:
        return max(2048, int(raw))
    except ValueError:
        return 16384


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(0, int(raw))
    except ValueError:
        return default


# Shorter SOURCE OF TRUTH in review prompts (full KB is repeated every gauntlet call).
REVIEW_EXTRA_CONTEXT_MAX_CHARS = _env_int("DOCBUILDER_REVIEW_CONTEXT_MAX_CHARS", 12_000)
BUILD_EXTRA_CONTEXT_MAX_CHARS = _env_int("DOCBUILDER_BUILD_CONTEXT_MAX_CHARS", 32_000)


def _json_compact(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _clip_extra_context(text: str, *, max_chars: int) -> str:
    clipped = (text or "").strip()
    if max_chars <= 0 or len(clipped) <= max_chars:
        return clipped or "(none)"
    suffix = "\n[context truncated for token budget]"
    return clipped[: max_chars - len(suffix)] + suffix


def _lane_display(lane: LaneId) -> str:
    from docbuilder.pipeline.gauntlet_progress import LANE_DISPLAY

    return LANE_DISPLAY.get(lane, str(lane))


def _strip_markdown_json_fence(text: str) -> str:
    text = (text or "").strip()
    if not text:
        return text
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text, re.IGNORECASE)
    if fenced:
        return fenced.group(1).strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE).strip()
        return re.sub(r"\s*```\s*$", "", text).strip()
    return text


def _extract_first_json_object(text: str) -> str:
    """Return the first balanced ``{...}`` object, or trailing partial object if truncated."""

    text = _strip_markdown_json_fence(text)
    start = text.find("{")
    if start < 0:
        return text.strip()
    depth = 0
    in_string = False
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if escape:
            escape = False
            continue
        if ch == "\\" and in_string:
            escape = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return text[start:].strip()


def _repair_truncated_json(text: str) -> str:
    """Best-effort close for truncated JSON (common when output token limit is hit)."""

    if not text:
        return text
    chars: list[str] = []
    in_string = False
    escape = False
    stack: list[str] = []
    for ch in text:
        chars.append(ch)
        if escape:
            escape = False
            continue
        if ch == "\\" and in_string:
            escape = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch == "{":
            stack.append("}")
        elif ch == "[":
            stack.append("]")
        elif ch in "}]" and stack and stack[-1] == ch:
            stack.pop()
    repaired = "".join(chars)
    if in_string:
        repaired += '"'
    repaired = re.sub(r",\s*$", "", repaired)
    repaired += "".join(reversed(stack))
    return repaired


def _parse_json_object(text: str) -> Any:
    blob = _extract_first_json_object(text)
    if not blob:
        raise MalformedModelJsonError("Model returned empty JSON payload")
    try:
        return json.loads(blob)
    except json.JSONDecodeError as first_exc:
        try:
            return json.loads(_repair_truncated_json(blob))
        except json.JSONDecodeError as second_exc:
            snippet = blob[:240].replace("\n", " ")
            raise MalformedModelJsonError(
                f"Could not parse model JSON ({first_exc.msg} at char {first_exc.pos}). "
                f"Snippet: {snippet!r}"
            ) from second_exc


def _response_likely_truncated(resp: Any) -> bool:
    candidates = getattr(resp, "candidates", None) or []
    if not candidates:
        return False
    finish = getattr(candidates[0], "finish_reason", None)
    if finish is None:
        return False
    name = finish.name if hasattr(finish, "name") else str(finish)
    return name.upper() in {"MAX_TOKENS", "LENGTH"}


def _truthy_env(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _debug_log_api_key(api_key: str) -> None:
    """
    Opt-in only. Never log keys in production.

    - ``GEMINI_DEBUG_PRINT_KEY=1`` → stderr: masked key + length (safe).
    - ``GEMINI_DEBUG_PRINT_KEY_FULL=1`` → stderr: **full secret** (local debugging only).
    """

    if _truthy_env("GEMINI_DEBUG_PRINT_KEY_FULL"):
        print(
            "[docbuilder] WARNING: printing full API key because "
            "GEMINI_DEBUG_PRINT_KEY_FULL=1 — unset after debugging.",
            file=sys.stderr,
            flush=True,
        )
        print(f"[docbuilder] GEMINI_API_KEY (full): {api_key}", file=sys.stderr, flush=True)
        return

    if _truthy_env("GEMINI_DEBUG_PRINT_KEY"):
        line = (
            "[docbuilder] API key passed to google.genai.Client (masked): "
            + format_masked_api_key(api_key)
        )
        print(line, file=sys.stderr, flush=True)
        print(line, flush=True)


def _is_model_unavailable_error(exc: Exception) -> bool:
    code = getattr(exc, "code", None)
    if code in (429, 500, 503):
        return True
    msg = str(exc).lower()
    needles = (
        "model is overloaded",
        "model unavailable",
        "temporarily unavailable",
        "service unavailable",
        "resource exhausted",
        "quota exceeded",
    )
    return any(n in msg for n in needles)


@dataclass
class GeminiAdapter:
    """
    Session-style API: construct with the user's key (never log the key).
    Produces callables compatible with :func:`docbuilder.pipeline.orchestrator.run_gauntlet_with_hooks`.
    """

    api_key: str
    review_model: str = _default_review_model()
    build_model: str = _default_build_model()
    temperature_review: float = 0.2
    temperature_build: float = 0.3
    _client_instance: genai.Client | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        # Copy/paste often adds newlines or spaces; Google returns 400 INVALID_ARGUMENT if untrimmed.
        self.api_key = self.api_key.strip()
        _debug_log_api_key(self.api_key)

    def _client(self) -> genai.Client:
        if self._client_instance is None:
            self._client_instance = genai.Client(api_key=self.api_key)
        return self._client_instance

    def _generate_content_with_retry(
        self,
        *,
        model: str,
        contents: str,
        config: types.GenerateContentConfig,
        retries: int = 3,
        base_delay_s: float = 1.0,
    ):
        limiter = get_rate_limiter()
        system = getattr(config, "system_instruction", None) or ""
        max_out = int(getattr(config, "max_output_tokens", None) or 4096)
        prompt_tokens = estimate_text_tokens(str(system), contents)
        token_est = prompt_tokens + max_out
        last_exc: Exception | None = None
        max_attempts = retries
        attempt = 0
        call_n = record_llm_call_start(sent=prompt_tokens)
        while attempt < max_attempts:
            attempt += 1
            try:
                limiter.acquire(token_estimate=token_est)
                resp = self._client().models.generate_content(
                    model=model,
                    contents=contents,
                    config=config,
                )
                received_est = estimate_text_tokens(getattr(resp, "text", None) or "")
                record_llm_call_complete(call_n=call_n, received=received_est, sent=prompt_tokens)
                limiter.record_success(tokens=token_est)
                return resp
            except DailyQuotaExceededError:
                raise
            except Exception as e:  # noqa: BLE001
                if "client has been closed" in str(e).lower():
                    self._client_instance = None
                    last_exc = e
                    if attempt >= max_attempts:
                        break
                    time.sleep(sleep_for_retry(e, attempt, base_delay_s=base_delay_s))
                    continue
                if not _is_model_unavailable_error(e):
                    raise
                last_exc = e
                max_attempts = max(max_attempts, max_attempts_for_error(e, retries))
                if attempt >= max_attempts:
                    break
                delay = sleep_for_retry(e, attempt, base_delay_s=base_delay_s)
                if is_rate_limit_error(e):
                    logger.info(
                        "Gemini rate limit / quota error (attempt %s/%s); waited %.1fs",
                        attempt,
                        max_attempts,
                        delay,
                    )
        if last_exc is not None:
            logger.warning(
                "Gemini request failed after %s attempts: %s",
                max_attempts,
                summarize_google_api_error(last_exc),
            )
        raise ModelUnavailableError(
            f"Model is temporarily unavailable after {max_attempts} retries. "
            "Please retry; processing will resume from the last checkpoint.",
            cause_exc=last_exc,
            attempts=max_attempts,
        ) from last_exc

    def _review_schema(self) -> dict[str, Any]:
        return sanitize_schema_for_gemini(LaneReviewResult.model_json_schema())

    def _resume_schema(self) -> dict[str, Any]:
        return sanitize_schema_for_gemini(ResumeContent.model_json_schema())

    def _multi_lane_review_schema(self) -> dict[str, Any]:
        return sanitize_schema_for_gemini(MultiLaneReviewResult.model_json_schema())

    def _jd_schema(self) -> dict[str, Any]:
        return sanitize_schema_for_gemini(JDSchema.model_json_schema())

    def _docx_patch_schema(self) -> dict[str, Any]:
        return DOCX_TEMPLATE_PATCH_GEMINI_SCHEMA

    def _generate_template_patch(
        self,
        *,
        system_instruction: str,
        user: str,
        temperature: float,
        operation: str,
    ) -> DocxTemplatePatch:
        """
        Call Gemini for template region patches with schema enforcement and retries.

        Long region bodies (summary, experience bullets) often exceed default output limits;
        truncated JSON mid-string surfaces as "Expecting ',' delimiter" parse errors.
        """

        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=temperature,
            response_mime_type="application/json",
            response_schema=self._docx_patch_schema(),
            max_output_tokens=_default_template_patch_max_output_tokens(),
        )
        last_exc: Exception | None = None
        for attempt in range(1, 4):
            resp = self._generate_content_with_retry(
                model=self.build_model,
                contents=user,
                config=config,
            )
            if not resp.text:
                last_exc = RuntimeError(f"Gemini returned empty response for {operation}")
                if attempt < 3:
                    time.sleep(0.75 * attempt)
                continue
            if _response_likely_truncated(resp):
                last_exc = RuntimeError(
                    f"Gemini truncated {operation} JSON (output token limit); "
                    f"set GEMINI_TEMPLATE_PATCH_MAX_OUTPUT_TOKENS higher if needed"
                )
                if attempt < 3:
                    time.sleep(0.75 * attempt)
                continue
            try:
                data = normalize_template_patch_payload(_parse_json_object(resp.text))
                return DocxTemplatePatch.model_validate(data)
            except (MalformedModelJsonError, json.JSONDecodeError, ValueError) as exc:
                last_exc = exc
                if attempt < 3:
                    time.sleep(0.75 * attempt)
                continue
        raise MalformedModelJsonError(
            f"Could not parse structured template patch for {operation} after 3 attempts. "
            "Retry generation; if this persists, shorten template regions or raise "
            "GEMINI_TEMPLATE_PATCH_MAX_OUTPUT_TOKENS."
        ) from last_exc

    def _coerce_template_patch_updates(
        self,
        manifest: List[DocxTemplateRegion],
        patch: DocxTemplatePatch,
    ) -> Dict[str, str]:
        """Map placeholder aliases and drop non-editable region keys before applying patches."""

        editable_ids = editable_region_ids(manifest)
        coerced = normalize_template_patch_updates(manifest, patch.updates)
        assert_patch_keys_valid(editable_ids, coerced)
        return coerced

    def extract_jd_from_text(self, raw_text: str) -> JDSchema:
        """Normalize messy posting text into :class:`JDSchema` (for web ingest / URLs)."""

        system = (
            "You extract structured job requirements from job posting text (HTML stripped). "
            "Populate must_have with hard requirements; nice_to_have with preferences. "
            "Infer title_guess, seniority_guess, and emphasis when reasonable. "
            "Do not invent qualifications not implied by the text. "
            "Keep each requirement string concise (one line). Return complete valid JSON only."
        )
        clipped = raw_text.strip()
        if len(clipped) > 50_000:
            clipped = clipped[:50_000] + "\n\n[truncated]"
        user = f"Job posting text:\n{clipped}\n\nReturn a JDSchema JSON object only."
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=0.2,
            response_mime_type="application/json",
            response_schema=self._jd_schema(),
            max_output_tokens=8192,
        )
        last_exc: Exception | None = None
        for attempt in range(1, 4):
            resp = self._generate_content_with_retry(model=self.build_model, contents=user, config=config)
            if not resp.text:
                last_exc = RuntimeError("Gemini returned empty response for JD extraction")
                if attempt < 3:
                    time.sleep(0.75 * attempt)
                continue
            if _response_likely_truncated(resp):
                last_exc = RuntimeError("Gemini truncated JD extraction JSON (output token limit)")
                if attempt < 3:
                    time.sleep(0.75 * attempt)
                continue
            try:
                data = _parse_json_object(resp.text)
                return JDSchema.model_validate(data)
            except (MalformedModelJsonError, json.JSONDecodeError, ValueError) as exc:
                last_exc = exc
                if attempt < 3:
                    time.sleep(0.75 * attempt)
                    continue
                break
        raise RuntimeError(
            "Could not parse structured job requirements from the posting after 3 attempts. "
            "Retry batch resume or open this job in 1-on-1 mode."
        ) from last_exc

    def revise_from_user_feedback(
        self,
        resume: ResumeContent,
        jd: JDSchema,
        feedback: str,
    ) -> ResumeContent:
        """Apply free-form user feedback after the gauntlet (human-in-the-loop)."""

        system = (
            "You revise the resume JSON according to the user's feedback. "
            "Preserve factual truth: do not invent employers, dates, degrees, or skills. "
            "Keep the same overall template used by the current resume: preserve the same top-level "
            "sections, section order, and writing style baseline; only update the content inside those "
            "sections as needed to satisfy the job context and user feedback. "
            "Return the full updated ResumeContent JSON."
        )
        user = (
            f"Job context (JSON):\n{jd.model_dump_json()}\n\n"
            f"Current resume (JSON):\n{resume.model_dump_json()}\n\n"
            f"User feedback:\n{feedback.strip()}\n\n"
            "Return the complete updated ResumeContent JSON object."
        )
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=self.temperature_build,
            response_mime_type="application/json",
            response_schema=self._resume_schema(),
        )
        resp = self._generate_content_with_retry(model=self.build_model, contents=user, config=config)
        if not resp.text:
            raise RuntimeError("Gemini returned empty response for feedback revision")
        data = _parse_json_object(resp.text)
        updated = ResumeContent.model_validate(data)
        assert_same_resume_template(resume, updated)
        return updated

    def generate_cover_letter(
        self,
        job_description: str,
        profile_text: str,
        company_name: str,
        job_title: str,
    ) -> str:
        """Generate a one-page tailored cover letter (plain text)."""

        prompt = build_cover_letter_prompt(
            job_description,
            profile_text,
            company_name,
            job_title,
            candidate_name(),
        )
        config = types.GenerateContentConfig(
            system_instruction=COVER_LETTER_SYSTEM,
            temperature=self.temperature_build,
        )
        resp = self._generate_content_with_retry(model=self.build_model, contents=prompt, config=config)
        if not resp.text:
            raise RuntimeError("Gemini returned empty response for cover letter generation")
        return resp.text.strip()

    def revise_cover_letter_from_feedback(
        self,
        current_cover_letter: str,
        job_description: str,
        company_name: str,
        job_title: str,
        feedback: str,
    ) -> str:
        """Regenerate cover letter incorporating user feedback."""

        prompt = build_cover_letter_regenerate_prompt(
            current_cover_letter,
            job_description,
            company_name,
            job_title,
            feedback,
            candidate_name(),
        )
        config = types.GenerateContentConfig(
            system_instruction=COVER_LETTER_SYSTEM,
            temperature=self.temperature_build,
        )
        resp = self._generate_content_with_retry(model=self.build_model, contents=prompt, config=config)
        if not resp.text:
            raise RuntimeError("Gemini returned empty response for cover letter revision")
        return resp.text.strip()

    def _regions_view_json(self, manifest: List[DocxTemplateRegion], region_texts: Dict[str, str]) -> str:
        editable_ids = editable_region_ids(manifest)
        rows = []
        for r in manifest:
            t = region_texts.get(r.id)
            if t is None:
                t = r.text
            rows.append(
                {
                    "id": r.id,
                    "kind": r.kind,
                    "style_name": r.style_name,
                    "text": t,
                    "editable": r.id in editable_ids,
                    "placeholder_name": r.placeholder_name,
                    "placeholder_instructions": list(r.placeholder_instructions or []),
                    "bullet_region": bool(getattr(r, "bullet_region", False)),
                }
            )
        return _json_compact(rows)

    def review_template_lane(
        self,
        lane: LaneId,
        region_texts: Dict[str, str],
        manifest: List[DocxTemplateRegion],
        jd: JDSchema,
        attempt_number: int,
        *,
        extra_context: str = "",
    ) -> LaneReviewResult:
        """ATS/recruiter/etc. review using DOCX template regions instead of ResumeContent."""

        system = lane_system_prompt(lane)
        editable_ids = editable_region_ids(manifest)
        regions_json = self._regions_view_json(manifest, region_texts)
        display = _lane_display(lane)
        ctx_text = _clip_extra_context(extra_context, max_chars=REVIEW_EXTRA_CONTEXT_MAX_CHARS)
        with llm_call_context(
            LLMCallContext(
                label=f"{display} review attempt {attempt_number}",
                operation="review",
                lane=str(lane),
                attempt=attempt_number,
            )
        ):
            user = (
                f"Job context (JSON):\n{jd.model_dump_json()}\n\n"
                "Resume content is a DOCX template broken into ordered regions "
                "(id, kind, style_name, text, editable, placeholder metadata). Evaluate using this representation only.\n"
                "Input boundary: template regions provide style/structure only. Candidate facts must come only from "
                "SOURCE OF TRUTH content in the additional user context. Flag content that looks copied from the template, "
                "unsupported by the source of truth, or weakly tailored to this JD.\n"
                f"Regions (JSON):\n{regions_json}\n\n"
                f"Editable region ids:\n{_json_compact(sorted(editable_ids))}\n\n"
                "Strict template policy: do not propose adding/removing/reordering sections, paragraphs, rows, or other "
                "template elements. Improvements must stay within existing editable regions. If bullet_region is true, "
                "the final exported region must read as bullets, with one logical point per bullet.\n\n"
                f"Additional user context (uploaded docs / sample resume / notes):\n{ctx_text}\n\n"
                f"Reviewer attempt number for this lane: {attempt_number}.\n"
                f'Return a JSON object matching the LaneReviewResult schema; set "lane" to "{lane}" exactly.'
            )
            config = types.GenerateContentConfig(
                system_instruction=system,
                temperature=self.temperature_review,
                response_mime_type="application/json",
                response_schema=self._review_schema(),
            )
            resp = self._generate_content_with_retry(model=self.review_model, contents=user, config=config)
            if not resp.text:
                raise RuntimeError("Gemini returned empty response for template reviewer")
            data = _parse_json_object(resp.text)
            result = LaneReviewResult.model_validate(data)
            if result.lane != lane:
                result = result.model_copy(update={"lane": lane})
            return result

    def revise_template_regions(
        self,
        lane: LaneId,
        region_texts: Dict[str, str],
        manifest: List[DocxTemplateRegion],
        review: LaneReviewResult,
        *,
        extra_context: str = "",
    ) -> Dict[str, str]:
        """Return validated region id -> new text updates only."""

        system = (
            "You revise resume content for a DOCX template represented as regions. "
            "Return JSON matching DocxTemplatePatch: an object with key \"updates\" mapping "
            "region_id to the full replacement text for that region. "
            "Only use existing editable region ids from the input; omit unchanged regions. "
            "Do not add or remove regions, sections, or template elements. Preserve factual truth; do not invent employers, dates, "
            "degrees, or credentials. Template text is never a source of truth; it only provides style and structure. "
            "Candidate facts must come from SOURCE OF TRUTH content in the additional user context. Replace copied sample "
            "bullets with grounded, JD-tailored content. When a region should contain multiple bullets, return one "
            "bullet per line starting with '- '. If bullet_region is true, always return bullet lines; keep related "
            "cause/result/context for the same achievement in one bullet rather than splitting it. Address reviewer "
            "findings where reasonably possible."
        )
        regions_json = self._regions_view_json(manifest, region_texts)
        editable_ids = editable_region_ids(manifest)
        display = _lane_display(lane)
        ctx_text = _clip_extra_context(extra_context, max_chars=BUILD_EXTRA_CONTEXT_MAX_CHARS)
        with llm_call_context(
            LLMCallContext(
                label=f"{display} revision",
                operation="builder",
                lane=str(lane),
            )
        ):
            user = (
                f"Lane: {lane}\n"
                f"Current regions (JSON):\n{regions_json}\n\n"
                f"Editable region ids (hard constraint):\n{_json_compact(sorted(editable_ids))}\n\n"
                "For regions with placeholder instructions, follow those instructions first.\n\n"
                f"Review output (JSON):\n{review.model_dump_json()}\n\n"
                f"Additional user context (SOURCE OF TRUTH docs/notes plus instructions):\n{ctx_text}\n\n"
                'Return {"updates": { ... }} only.'
            )
            patch = self._generate_template_patch(
                system_instruction=system,
                user=user,
                temperature=self.temperature_build,
                operation="template lane revision",
            )
            return self._coerce_template_patch_updates(manifest, patch)

    def draft_template_regions(
        self,
        jd: JDSchema,
        manifest: List[DocxTemplateRegion],
        *,
        extra_context: str = "",
    ) -> Dict[str, str]:
        """Create the first tailored region map for DOCX template mode.

        The template text is layout/sample content, not candidate evidence. This
        pre-pass prevents the review gauntlet from starting with a copied sample
        resume that may accidentally pass with minimal edits.
        """

        base_texts = {r.id: r.text for r in manifest}
        editable_ids = editable_region_ids(manifest)
        regions_json = self._regions_view_json(manifest, base_texts)
        system = (
            "You create the initial tailored resume content for a DOCX template represented as regions. "
            "The existing DOCX text is layout/sample text only; it is not evidence about the candidate. "
            "Do not copy sample employers, sample achievements, sample tools, sample metrics, or generic "
            "sample bullets unless they are clearly supported by the user's knowledge repository or notes. "
            "Use the template only for style, section order, labels, placeholders, and visual structure. "
            'Return JSON {"updates": {region_id: full replacement text}} only. '
            "Use existing editable region ids only; omit unchanged static labels such as section headers. "
            "Tailor the editable content to the target job using only grounded candidate facts from SOURCE OF TRUTH "
            "docs/notes/structured profile. Every summary, skills, and experience region should visibly map to the "
            "JD's must-have requirements when the source supports it; generic resume wording is a defect. "
            "Prefer concrete JD-relevant achievements, tools, domain words, scope, and measurable outcomes over "
            "copying source text verbatim. "
            "When a region should contain multiple bullets, return one bullet per line starting with '- ' so the "
            "exporter can create real Word bullet paragraphs. If bullet_region is true, always return bullet lines; "
            "keep one logical achievement/responsibility per bullet and do not split one topic across two bullets. "
            "If a personal fact is missing, use concise placeholders such as [Email], [Phone], [LinkedIn], "
            "or [Add metric] instead of inventing."
            + level_calibrator_draft_addon(jd)
        )
        ctx_text = _clip_extra_context(extra_context, max_chars=BUILD_EXTRA_CONTEXT_MAX_CHARS)
        with llm_call_context(
            LLMCallContext(label="Initial template draft", operation="draft")
        ):
            user = (
                f"Target job (JSON):\n{jd.model_dump_json()}\n\n"
                "TEMPLATE LAYOUT/STRUCTURE ONLY - DOCX template regions (JSON). Text values are not source facts:\n"
                f"{regions_json}\n\n"
                f"Editable region ids (hard constraint):\n{_json_compact(sorted(editable_ids))}\n\n"
                "For regions with placeholder instructions, follow those instructions first. For non-placeholder "
                "legacy templates, replace sample-specific content with candidate-specific, JD-tailored content; "
                "keep stable section heading labels when appropriate. Explicitly cover supported JD must-haves across "
                "summary/skills/experience; if a must-have is unsupported by source facts, do not invent it.\n\n"
                f"SOURCE OF TRUTH candidate content and user instructions:\n{ctx_text}\n\n"
                'Return {"updates": { ... }} only.'
            )
            patch = self._generate_template_patch(
                system_instruction=system,
                user=user,
                temperature=self.temperature_build,
                operation="template initial draft",
            )
            updates = self._coerce_template_patch_updates(manifest, patch)
            return merge_region_patch(base_texts, updates, frozenset(base_texts.keys()))

    def review_doc_beautifier_classic(
        self,
        *,
        resume: ResumeContent,
        jd: JDSchema,
        kb_context: str,
        seed_resume_json: str,
        checklist_text: str,
    ) -> DocBeautifierReviewOutput:
        system = doc_beautifier_reviewer_system(checklist_text)
        kb = (kb_context or "").strip()
        if len(kb) > 45_000:
            kb = kb[:45_000] + "\n\n[truncated]"
        seed = (seed_resume_json or "").strip()
        if len(seed) > 80_000:
            seed = seed[:80_000] + "\n\n[truncated]"
        user = (
            f"Job context (JSON):\n{jd.model_dump_json()}\n\n"
            f"Knowledge repository (base documents):\n{kb or '(none)'}\n\n"
            f"Seed / sample resume JSON or excerpt:\n{seed or '(none)'}\n\n"
            f"Resume after gauntlet (JSON):\n{resume.model_dump_json()}\n\n"
            'Return JSON matching DocBeautifierReviewOutput: lane "formatter", findings, planned_changes.'
        )
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=self.temperature_review,
            response_mime_type="application/json",
        )
        resp = self._generate_content_with_retry(model=self.review_model, contents=user, config=config)
        if not resp.text:
            raise RuntimeError("Gemini returned empty response for DocBeautifier reviewer")
        data = _parse_json_object(resp.text)
        return DocBeautifierReviewOutput.model_validate(data)

    def review_doc_beautifier_template(
        self,
        *,
        region_texts: Dict[str, str],
        manifest: List[DocxTemplateRegion],
        jd: JDSchema,
        kb_context: str,
        seed_resume_json: str,
        extra_context: str,
        checklist_text: str,
    ) -> DocBeautifierReviewOutput:
        system = doc_beautifier_reviewer_system(checklist_text)
        regions_json = self._regions_view_json(manifest, region_texts)
        kb = (kb_context or "").strip()
        if len(kb) > 45_000:
            kb = kb[:45_000] + "\n\n[truncated]"
        seed = (seed_resume_json or "").strip()
        if len(seed) > 80_000:
            seed = seed[:80_000] + "\n\n[truncated]"
        user = (
            f"Job context (JSON):\n{jd.model_dump_json()}\n\n"
            f"DOCX template regions (JSON):\n{regions_json}\n\n"
            f"Knowledge repository:\n{kb or '(none)'}\n\n"
            f"Seed resume JSON:\n{seed or '(none)'}\n\n"
            f"Additional context:\n{(extra_context or '(none)').strip()}\n\n"
            'Return JSON matching DocBeautifierReviewOutput: lane "formatter", findings, planned_changes.'
        )
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=self.temperature_review,
            response_mime_type="application/json",
        )
        resp = self._generate_content_with_retry(model=self.review_model, contents=user, config=config)
        if not resp.text:
            raise RuntimeError("Gemini returned empty response for DocBeautifier template reviewer")
        data = _parse_json_object(resp.text)
        return DocBeautifierReviewOutput.model_validate(data)

    def revise_resume_for_doc_beautifier(
        self,
        *,
        resume: ResumeContent,
        review: LaneReviewResult,
        kb_context: str,
        checklist_text: str,
    ) -> ResumeContent:
        checklist_clip = checklist_text.strip()
        if len(checklist_clip) > 8_000:
            checklist_clip = checklist_clip[:8_000] + "\n\n[truncated]"
        system = (
            "You are the DocBeautifier builder. Apply DocBeautifier findings to the ResumeContent JSON. "
            "Ground personal/contact facts strictly in the knowledge repository; use placeholders such as "
            "[Email], [Phone], [LinkedIn] when not evidenced in sources. "
            "Resolve contradictory metrics (team size, percentages, dates) across sections. "
            "Tighten wording when checklist implies length/page efficiency; do not invent employers, degrees, "
            "or credentials. Preserve section order and schema keys (summary, skills, experience).\n\n"
            f"Checklist:\n{checklist_clip}"
        )
        kb = (kb_context or "").strip()
        if len(kb) > 45_000:
            kb = kb[:45_000] + "\n\n[truncated]"
        user = (
            f"Knowledge repository:\n{kb or '(none)'}\n\n"
            f"Current resume:\n{resume.model_dump_json()}\n\n"
            f"DocBeautifier review:\n{review.model_dump_json()}\n\n"
            "Return the complete updated ResumeContent JSON object."
        )
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=self.temperature_build,
            response_mime_type="application/json",
            response_schema=self._resume_schema(),
        )
        resp = self._generate_content_with_retry(model=self.build_model, contents=user, config=config)
        if not resp.text:
            raise RuntimeError("Gemini returned empty response for DocBeautifier builder")
        data = _parse_json_object(resp.text)
        updated = ResumeContent.model_validate(data)
        assert_same_resume_template(resume, updated)
        return updated

    def revise_template_regions_for_doc_beautifier(
        self,
        *,
        region_texts: Dict[str, str],
        manifest: List[DocxTemplateRegion],
        review: LaneReviewResult,
        kb_context: str,
        extra_context: str,
        checklist_text: str,
    ) -> Dict[str, str]:
        checklist_clip = checklist_text.strip()
        if len(checklist_clip) > 8_000:
            checklist_clip = checklist_clip[:8_000] + "\n\n[truncated]"
        system = (
            "You revise DOCX template regions after DocBeautifier review. "
            'Return JSON {"updates": {region_id: full replacement text}} only. '
            "Use existing editable region ids only; omit unchanged regions. "
            "Ground personal/contact facts in the knowledge repository; use placeholders when absent. "
            "Fix contradictory metrics and tighten wording per checklist. "
            "Do not invent employers, dates, or degrees. Template text is style/structure only; do not preserve copied "
            "sample content unless grounded in SOURCE OF TRUTH docs/notes. For multiple bullets in one region, return "
            "one bullet per line starting with '- '. If bullet_region is true, preserve bullet-list intent and do not "
            "split one logical topic across multiple bullets. Do not create new sections or template elements.\n\n"
            f"Checklist:\n{checklist_clip}"
        )
        regions_json = self._regions_view_json(manifest, region_texts)
        editable_ids = editable_region_ids(manifest)
        kb = (kb_context or "").strip()
        if len(kb) > 45_000:
            kb = kb[:45_000] + "\n\n[truncated]"
        user = (
            f"Knowledge repository:\n{kb or '(none)'}\n\n"
            f"Current regions:\n{regions_json}\n\n"
            f"Editable region ids (hard constraint):\n{_json_compact(sorted(editable_ids))}\n\n"
            "Follow placeholder-level instructions when present.\n\n"
            f"DocBeautifier review:\n{review.model_dump_json()}\n\n"
            f"Additional context:\n{(extra_context or '(none)').strip()}\n\n"
            'Return {"updates": { ... }} only.'
        )
        patch = self._generate_template_patch(
            system_instruction=system,
            user=user,
            temperature=self.temperature_build,
            operation="DocBeautifier template revision",
        )
        return self._coerce_template_patch_updates(manifest, patch)

    def synthesize_resume_from_sources(
        self,
        jd: JDSchema,
        *,
        kb_context: str,
        user_background: str,
    ) -> ResumeContent:
        """
        Build initial :class:`ResumeContent` from job context plus repository text and notes.

        Facts should come from ``kb_context`` and ``user_background`` only; use explicit
        placeholders rather than inventing employers, dates, or credentials.
        """

        system = (
            "You produce resume content as structured JSON for a specific job opening. "
            "Ground every claim in the knowledge repository text and/or the user's notes. "
            "If the repository includes an existing resume/template, preserve that same section structure, "
            "section order, and style conventions; tailor only the content within each section for this JD. "
            "If something is unknown, use short honest placeholders such as "
            "'[Company name]' or '[Add metric]' — never fabricate employers, degrees, dates, or skills. "
            "Mirror the job's must-have language where it matches the supplied facts. "
            "Return one complete ResumeContent object."
            + level_calibrator_draft_addon(jd)
        )
        kb = (kb_context or "").strip()
        if len(kb) > 45_000:
            kb = kb[:45_000] + "\n\n[repository truncated]"
        notes = (user_background or "").strip()
        user = (
            f"Target job (JSON):\n{jd.model_dump_json()}\n\n"
            f"Knowledge repository (from the user's uploaded documents):\n{kb or '(no documents provided)'}\n\n"
            f"Additional notes from the user:\n{notes or '(none)'}\n\n"
            "Return the complete ResumeContent JSON object with summary, skills, and experience."
        )
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=self.temperature_build,
            response_mime_type="application/json",
            response_schema=self._resume_schema(),
        )
        resp = self._generate_content_with_retry(model=self.build_model, contents=user, config=config)
        if not resp.text:
            raise RuntimeError("Gemini returned empty response for resume synthesis")
        data = _parse_json_object(resp.text)
        return ResumeContent.model_validate(data)

    def review_lane(
        self,
        lane: LaneId,
        resume: ResumeContent,
        jd: JDSchema,
        attempt_number: int,
    ) -> LaneReviewResult:
        system = lane_system_prompt(lane)
        display = _lane_display(lane)
        with llm_call_context(
            LLMCallContext(
                label=f"{display} review attempt {attempt_number}",
                operation="review",
                lane=str(lane),
                attempt=attempt_number,
            )
        ):
            user = (
                f"Job context (JSON):\n{jd.model_dump_json()}\n\n"
                f"Resume content (JSON):\n{resume.model_dump_json()}\n\n"
                f"Reviewer attempt number for this lane: {attempt_number}.\n"
                f'Return a JSON object matching the schema; set "lane" to "{lane}" exactly.'
            )
            config = types.GenerateContentConfig(
                system_instruction=system,
                temperature=self.temperature_review,
                response_mime_type="application/json",
                response_schema=self._review_schema(),
            )
            resp = self._generate_content_with_retry(model=self.review_model, contents=user, config=config)
            if not resp.text:
                raise RuntimeError("Gemini returned empty response for reviewer")
            data = _parse_json_object(resp.text)
            result = LaneReviewResult.model_validate(data)
            if result.lane != lane:
                result = result.model_copy(update={"lane": lane})
            return result

    def revise_resume(
        self,
        lane: LaneId,
        resume: ResumeContent,
        review: LaneReviewResult,
    ) -> ResumeContent:
        system = (
            "You are the resume builder. Revise the resume JSON to address every reviewer finding "
            "where reasonably possible. Work through findings in severity order (P0, then P1, then P2). "
            "Treat the current resume as the canonical template: preserve the same section set, section "
            "order, and style conventions; modify only section content needed for JD alignment and "
            "reviewer fixes. "
            "For ATS or JD-alignment findings about missing keywords or tools (e.g. collaboration stack): "
            "add skills or bullet phrasing that mirrors the job when it is consistent with the user's "
            "stated experience; prefer integrating JD terms into existing bullets rather than ignoring "
            "the finding. Do not invent employers, degrees, or dated roles. "
            "If a finding asks for a capability that is only weakly supported, add cautious wording "
            "(e.g. enterprise email/chat collaboration) rather than leaving the gap untouched. "
            "Return the full updated resume as JSON only."
        )
        display = _lane_display(lane)
        with llm_call_context(
            LLMCallContext(
                label=f"{display} revision",
                operation="builder",
                lane=str(lane),
            )
        ):
            user = (
                f"Lane: {lane}\n"
                f"Current resume (JSON):\n{resume.model_dump_json()}\n\n"
                f"Review output (JSON):\n{review.model_dump_json()}\n\n"
                "Apply the findings above to the resume. Return the complete updated ResumeContent JSON object."
            )
            config = types.GenerateContentConfig(
                system_instruction=system,
                temperature=self.temperature_build,
                response_mime_type="application/json",
                response_schema=self._resume_schema(),
            )
            resp = self._generate_content_with_retry(model=self.build_model, contents=user, config=config)
            if not resp.text:
                raise RuntimeError("Gemini returned empty response for builder")
            data = _parse_json_object(resp.text)
            updated = ResumeContent.model_validate(data)
            assert_same_resume_template(resume, updated)
            return updated

    def review_resume_multi_lane(
        self,
        lanes: Sequence[LaneId],
        resume: ResumeContent,
        jd: JDSchema,
        phase: str,
    ) -> List[LaneReviewResult]:
        lanes_list = list(lanes)
        lane_desc = ", ".join(lanes_list)
        system = (
            "You are a panel of independent resume reviewers. Produce separate structured findings for each "
            "requested lane, preserving each lane's perspective: ATS checks keyword/parsability and must-have "
            "coverage; recruiter checks fast screen clarity and targeting; hiring_manager checks depth, proof, "
            "scope, and differentiators; level_calibrator checks seniority fit; formatter checks structure and "
            "readability. Be strict: if the resume could apply to many jobs with little change, or does not visibly "
            "map supported experience to the JD's must-have requirements, emit P0/P1 findings. Do not merge lanes "
            "together. Return JSON matching MultiLaneReviewResult."
            + level_calibrator_multi_lane_addon(lanes_list, jd)
        )
        with llm_call_context(
            LLMCallContext(label=f"Multi-lane review ({phase})", operation="multi_review")
        ):
            user = (
                f"Review phase: {phase}\n"
                f"Requested lanes exactly:\n{_json_compact(lanes_list)}\n\n"
                f"Job context (JSON):\n{jd.model_dump_json()}\n\n"
                f"Resume content (JSON):\n{resume.model_dump_json()}\n\n"
                "Return one LaneReviewResult per requested lane. Use severity P0/P1/P2. "
                "If a lane has no issues, return it with an empty findings array."
            )
            config = types.GenerateContentConfig(
                system_instruction=system,
                temperature=self.temperature_review,
                response_mime_type="application/json",
                response_schema=self._multi_lane_review_schema(),
            )
            resp = self._generate_content_with_retry(model=self.review_model, contents=user, config=config)
            if not resp.text:
                raise RuntimeError("Gemini returned empty response for multi-lane reviewer")
            data = _parse_json_object(resp.text)
            parsed = MultiLaneReviewResult.model_validate(data)
            by_lane = {r.lane: r for r in parsed.reviews if r.lane in lanes_list}
            return [by_lane.get(lane) or LaneReviewResult(lane=lane, findings=[]) for lane in lanes_list]

    def revise_resume_from_reviews(
        self,
        resume: ResumeContent,
        jd: JDSchema,
        reviews: List[LaneReviewResult],
        phase: str,
    ) -> ResumeContent:
        system = (
            "You are the resume builder applying consolidated feedback from ATS, recruiter, hiring manager, "
            "and optional level/formatter checks. Apply P0 first, then P1, then useful P2. Preserve factual truth "
            "and the existing section structure; do not invent employers, dates, degrees, or unsupported metrics. "
            "Integrate JD language only when it is consistent with supplied resume facts. Make the summary, skills, "
            "and bullets visibly tailored to the JD must-haves; generic wording should be replaced with grounded "
            "JD-relevant phrasing. Return the full updated ResumeContent JSON."
            + level_calibrator_builder_addon(jd, reviews)
        )
        with llm_call_context(
            LLMCallContext(label=f"Multi-lane revision ({phase})", operation="builder")
        ):
            user = (
                f"Revision phase: {phase}\n"
                f"Job context (JSON):\n{jd.model_dump_json()}\n\n"
                f"Current resume (JSON):\n{resume.model_dump_json()}\n\n"
                f"Consolidated review outputs (JSON):\n{_json_compact([r.model_dump(mode='json') for r in reviews])}\n\n"
                "Return the complete updated ResumeContent JSON object."
            )
            config = types.GenerateContentConfig(
                system_instruction=system,
                temperature=self.temperature_build,
                response_mime_type="application/json",
                response_schema=self._resume_schema(),
            )
            resp = self._generate_content_with_retry(model=self.build_model, contents=user, config=config)
            if not resp.text:
                raise RuntimeError("Gemini returned empty response for consolidated builder")
            data = _parse_json_object(resp.text)
            updated = ResumeContent.model_validate(data)
            assert_same_resume_template(resume, updated)
            return updated

    def review_template_multi_lane(
        self,
        lanes: Sequence[LaneId],
        region_texts: Dict[str, str],
        manifest: List[DocxTemplateRegion],
        jd: JDSchema,
        phase: str,
        *,
        extra_context: str = "",
    ) -> List[LaneReviewResult]:
        lanes_list = list(lanes)
        regions_json = self._regions_view_json(manifest, region_texts)
        editable_ids = editable_region_ids(manifest)
        system = (
            "You are a panel of independent resume reviewers evaluating DOCX template regions. Produce separate "
            "LaneReviewResult objects for each requested lane. Template regions provide style/structure only; "
            "candidate facts must come from SOURCE OF TRUTH context. For bullet_region=true, verify the content "
            "will read as logical bullets. Be strict: if regions are generic, mostly copied from source/template, "
            "or do not visibly map supported source facts to the JD's must-have requirements, emit P0/P1 findings. "
            "Return JSON matching MultiLaneReviewResult."
            + level_calibrator_multi_lane_addon(lanes_list, jd)
        )
        ctx_text = _clip_extra_context(extra_context, max_chars=REVIEW_EXTRA_CONTEXT_MAX_CHARS)
        with llm_call_context(
            LLMCallContext(label=f"Multi-lane template review ({phase})", operation="multi_review")
        ):
            user = (
                f"Review phase: {phase}\n"
                f"Requested lanes exactly:\n{_json_compact(lanes_list)}\n\n"
                f"Job context (JSON):\n{jd.model_dump_json()}\n\n"
                f"DOCX regions (JSON):\n{regions_json}\n\n"
                f"Editable region ids:\n{_json_compact(sorted(editable_ids))}\n\n"
                f"SOURCE OF TRUTH / user instructions:\n{ctx_text}\n\n"
                "Return one LaneReviewResult per requested lane. If a lane has no issues, return empty findings."
            )
            config = types.GenerateContentConfig(
                system_instruction=system,
                temperature=self.temperature_review,
                response_mime_type="application/json",
                response_schema=self._multi_lane_review_schema(),
            )
            resp = self._generate_content_with_retry(model=self.review_model, contents=user, config=config)
            if not resp.text:
                raise RuntimeError("Gemini returned empty response for template multi-lane reviewer")
            data = _parse_json_object(resp.text)
            parsed = MultiLaneReviewResult.model_validate(data)
            by_lane = {r.lane: r for r in parsed.reviews if r.lane in lanes_list}
            return [by_lane.get(lane) or LaneReviewResult(lane=lane, findings=[]) for lane in lanes_list]

    def revise_template_regions_from_reviews(
        self,
        region_texts: Dict[str, str],
        manifest: List[DocxTemplateRegion],
        jd: JDSchema,
        reviews: List[LaneReviewResult],
        phase: str,
        *,
        extra_context: str = "",
    ) -> Dict[str, str]:
        regions_json = self._regions_view_json(manifest, region_texts)
        editable_ids = editable_region_ids(manifest)
        system = (
            'You revise DOCX template regions from consolidated reviewer feedback. Return JSON {"updates": '
            "{region_id: full replacement text}} only. Use existing editable region ids only; omit unchanged regions. "
            "Template text is style/structure only; candidate facts must come from SOURCE OF TRUTH context. "
            "Make each editable content region visibly tailored to the JD's supported must-haves; generic wording is "
            "not acceptable. "
            "If bullet_region=true or a region should contain bullets, return one logical point per line beginning "
            "with '- '. Do not split one achievement/context/result across multiple bullets."
            + level_calibrator_builder_addon(jd, reviews)
        )
        ctx_text = _clip_extra_context(extra_context, max_chars=BUILD_EXTRA_CONTEXT_MAX_CHARS)
        with llm_call_context(
            LLMCallContext(label=f"Multi-lane template revision ({phase})", operation="builder")
        ):
            user = (
                f"Revision phase: {phase}\n"
                f"Job context (JSON):\n{jd.model_dump_json()}\n\n"
                f"Current regions (JSON):\n{regions_json}\n\n"
                f"Editable region ids:\n{_json_compact(sorted(editable_ids))}\n\n"
                f"Consolidated review outputs (JSON):\n{_json_compact([r.model_dump(mode='json') for r in reviews])}\n\n"
                f"SOURCE OF TRUTH / user instructions:\n{ctx_text}\n\n"
                'Return {"updates": [{"region_id": "...", "text": "..."}, ...]} only.'
            )
            patch = self._generate_template_patch(
                system_instruction=system,
                user=user,
                temperature=self.temperature_build,
                operation="consolidated template revision",
            )
            return self._coerce_template_patch_updates(manifest, patch)

    def revise_template_regions_from_user_feedback(
        self,
        region_texts: Dict[str, str],
        manifest: List[DocxTemplateRegion],
        jd: JDSchema,
        feedback: str,
        *,
        extra_context: str = "",
    ) -> Dict[str, str]:
        regions_json = self._regions_view_json(manifest, region_texts)
        editable_ids = editable_region_ids(manifest)
        system = (
            'You revise DOCX template regions from direct user feedback. Return JSON {"updates": '
            "{region_id: full replacement text}} only. Use existing editable region ids only; omit unchanged regions. "
            "Template text is style/structure only; candidate facts must come from SOURCE OF TRUTH context or the "
            "current generated regions. Preserve factual truth. If bullet_region=true, return one logical point per "
            "line starting with '- ' and do not split one topic across multiple bullets."
        )
        user = (
            f"Job context (JSON):\n{jd.model_dump_json()}\n\n"
            f"Current regions (JSON):\n{regions_json}\n\n"
            f"Editable region ids:\n{_json_compact(sorted(editable_ids))}\n\n"
            f"User feedback:\n{feedback.strip()}\n\n"
            f"SOURCE OF TRUTH / user instructions:\n{(extra_context or '(none)').strip()}\n\n"
            'Return {"updates": { ... }} only.'
        )
        patch = self._generate_template_patch(
            system_instruction=system,
            user=user,
            temperature=self.temperature_build,
            operation="template feedback revision",
        )
        return self._coerce_template_patch_updates(manifest, patch)

    def as_reviewer(self):
        def _review(
            lane: LaneId,
            resume: ResumeContent,
            jd: JDSchema,
            attempt_number: int,
        ) -> LaneReviewResult:
            return self.review_lane(lane, resume, jd, attempt_number)

        return _review

    def as_builder(self):
        def _build(
            lane: LaneId,
            resume: ResumeContent,
            review: LaneReviewResult,
        ) -> ResumeContent:
            return self.revise_resume(lane, resume, review)

        return _build

    def as_template_reviewer(self, *, extra_context: str = ""):
        def _review(
            lane: LaneId,
            region_texts: Dict[str, str],
            manifest: List[DocxTemplateRegion],
            jd: JDSchema,
            attempt_number: int,
        ) -> LaneReviewResult:
            return self.review_template_lane(
                lane,
                region_texts,
                manifest,
                jd,
                attempt_number,
                extra_context=extra_context,
            )

        return _review

    def as_template_builder(self, *, extra_context: str = ""):
        def _build(
            lane: LaneId,
            region_texts: Dict[str, str],
            manifest: List[DocxTemplateRegion],
            review: LaneReviewResult,
        ) -> Dict[str, str]:
            return self.revise_template_regions(
                lane,
                region_texts,
                manifest,
                review,
                extra_context=extra_context,
            )

        return _build


__all__ = [
    "GeminiAdapter",
    "MalformedModelJsonError",
    "ModelUnavailableError",
    "format_masked_api_key",
]  # format_masked re-exported from masking
