"""Groq LLM adapter — same surface as :class:`GeminiAdapter`, OpenAI-compatible API."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import httpx

from docbuilder.llm.gemini import GeminiAdapter, ModelUnavailableError
from docbuilder.llm.gemini_errors import summarize_google_api_error
from docbuilder.llm.model_catalog import groq_limits_for_api_model
from docbuilder.llm.rate_limit import (
    DailyQuotaExceededError,
    estimate_text_tokens,
    get_rate_limiter,
    is_rate_limit_error,
    max_attempts_for_error,
    sleep_for_retry,
)
from docbuilder.llm.usage_tracker import record_llm_call_complete, record_llm_call_start

logger = logging.getLogger(__name__)

GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"

GROQ_DEFAULT_MAX_OUTPUT = 4096
GROQ_MIN_OUTPUT = 512
GROQ_CONTEXT_MARGIN = 384


def _estimate_message_tokens(messages: list[dict[str, str]]) -> int:
    return sum(max(1, len(m.get("content", "")) // 4) for m in messages)


def _context_window_for_model(model: str) -> int:
    ctx, _ = groq_limits_for_api_model(model)
    return ctx


def _max_completion_for_model(model: str) -> int:
    _, max_out = groq_limits_for_api_model(model)
    return max_out


def _cap_groq_max_tokens(
    *,
    model: str,
    messages: list[dict[str, str]],
    requested: int | None,
) -> int:
    """Keep ``max_tokens`` within Groq context and per-model completion limits."""

    ctx = _context_window_for_model(model)
    max_completion = _max_completion_for_model(model)
    input_est = _estimate_message_tokens(messages)
    available = ctx - input_est - GROQ_CONTEXT_MARGIN
    if available < GROQ_MIN_OUTPUT:
        raise RuntimeError(
            f"Prompt too large for Groq model {model!r} (~{input_est:,} estimated input tokens, "
            f"{ctx:,} token context). Shorten inputs or pick a model with a larger context window."
        )
    default_out = min(GROQ_DEFAULT_MAX_OUTPUT, max_completion)
    want = min(int(requested or default_out), max_completion)
    return max(GROQ_MIN_OUTPUT, min(want, available))


def _groq_http_error(resp: httpx.Response) -> RuntimeError:
    body = resp.text.strip()
    message = body
    try:
        payload = resp.json()
        err = payload.get("error")
        if isinstance(err, dict) and err.get("message"):
            message = str(err["message"])
    except (json.JSONDecodeError, ValueError, AttributeError, TypeError):
        pass
    exc = RuntimeError(message or f"Groq HTTP {resp.status_code}")
    exc.code = resp.status_code  # type: ignore[attr-defined]
    return exc


@dataclass
class GroqAdapter(GeminiAdapter):
    """
    Structured resume pipeline adapter backed by Groq chat completions.

    Inherits prompt/orchestration methods from :class:`GeminiAdapter` but replaces
    the transport with Groq's OpenAI-compatible HTTP API.
    """

    _http_client: httpx.Client | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self.api_key = self.api_key.strip()

    def _http(self) -> httpx.Client:
        if self._http_client is None:
            self._http_client = httpx.Client(timeout=120.0)
        return self._http_client

    @staticmethod
    def _finish_reason(resp_json: dict[str, Any]) -> str:
        try:
            choice = resp_json["choices"][0]
            reason = choice.get("finish_reason") or "stop"
            return str(reason).upper()
        except (KeyError, IndexError, TypeError):
            return "STOP"

    @staticmethod
    def _build_messages(*, system: str, user: str, json_mode: bool, schema: Any | None) -> list[dict[str, str]]:
        sys_text = (system or "").strip()
        if json_mode:
            sys_text = (
                f"{sys_text}\n\nRespond with a single valid JSON object only. "
                "No markdown fences or commentary."
            ).strip()
            if schema is not None:
                schema_blob = json.dumps(schema, ensure_ascii=False)
                if len(schema_blob) > 12_000:
                    schema_blob = schema_blob[:12_000] + "…"
                sys_text += f"\n\nMatch this JSON schema:\n{schema_blob}"
        return [
            {"role": "system", "content": sys_text or "You are a helpful assistant."},
            {"role": "user", "content": user},
        ]

    def _generate_content_with_retry(
        self,
        *,
        model: str,
        contents: str,
        config: Any,
        retries: int = 3,
        base_delay_s: float = 1.0,
    ):
        limiter = get_rate_limiter()
        system = getattr(config, "system_instruction", None) or ""
        temperature = getattr(config, "temperature", None)
        if temperature is None:
            temperature = 0.3
        response_mime = getattr(config, "response_mime_type", None)
        response_schema = getattr(config, "response_schema", None)
        json_mode = response_mime == "application/json" or response_schema is not None
        messages = self._build_messages(
            system=str(system),
            user=contents,
            json_mode=json_mode,
            schema=response_schema,
        )
        requested_out = getattr(config, "max_output_tokens", None)
        max_tokens = _cap_groq_max_tokens(model=model, messages=messages, requested=requested_out)

        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": float(temperature),
            "max_tokens": int(max_tokens),
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        prompt_text = "\n".join(m.get("content", "") for m in messages)
        prompt_tokens = estimate_text_tokens(prompt_text)
        token_est = prompt_tokens + int(max_tokens)

        last_exc: Exception | None = None
        max_attempts = retries
        attempt = 0
        call_n = record_llm_call_start(sent=prompt_tokens)
        while attempt < max_attempts:
            attempt += 1
            try:
                limiter.acquire(token_estimate=token_est)
                resp = self._http().post(GROQ_CHAT_URL, headers=headers, json=payload)
                if resp.status_code >= 400:
                    raise _groq_http_error(resp)
                data = resp.json()
                text = str(data["choices"][0]["message"]["content"] or "")
                received_est = estimate_text_tokens(text)
                record_llm_call_complete(call_n=call_n, received=received_est, sent=prompt_tokens)
                limiter.record_success(tokens=token_est)
                finish = self._finish_reason(data)
                truncated = finish in {"LENGTH", "MAX_TOKENS"}
                return SimpleNamespace(
                    text=text,
                    candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name=finish))],
                    _groq_truncated=truncated,
                )
            except DailyQuotaExceededError:
                raise
            except Exception as e:  # noqa: BLE001
                if not is_rate_limit_error(e) and getattr(e, "code", None) not in (429, 500, 503):
                    raise
                last_exc = e
                max_attempts = max(max_attempts, max_attempts_for_error(e, retries))
                if attempt >= max_attempts:
                    break
                delay = sleep_for_retry(e, attempt, base_delay_s=base_delay_s)
                if is_rate_limit_error(e):
                    logger.info(
                        "Groq rate limit (attempt %s/%s); waited %.1fs — %s",
                        attempt,
                        max_attempts,
                        delay,
                        summarize_google_api_error(e),
                    )

        if last_exc is not None:
            logger.warning(
                "Groq request failed after %s attempts: %s",
                max_attempts,
                summarize_google_api_error(last_exc),
            )
        raise ModelUnavailableError(
            f"Model is temporarily unavailable after {max_attempts} retries. "
            "Please retry; processing will resume from the last checkpoint.",
            cause_exc=last_exc,
            attempts=max_attempts,
        ) from last_exc


__all__ = ["GroqAdapter", "GROQ_CHAT_URL"]
