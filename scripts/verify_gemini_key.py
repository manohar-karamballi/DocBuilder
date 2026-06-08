#!/usr/bin/env python3
"""
Minimal Gemini call to verify the API key (no JSON schema, no app logic).

Usage (from repo root, venv active):

  export GEMINI_API_KEY=AIzaSyAgDE4CAzkAa8AyiY2DvpF3a4t5nMjRrvU
  # or:  export GOOGLE_API_KEY=your_key
  python3 scripts/verify_gemini_key.py

Optional: GEMINI_SMOKE_MODEL (default: gemini-2.5-flash)

Stdout: progress + SUCCESS. Stderr: only missing-key errors or FAILED + troubleshooting (when Google rejects the key).
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import warnings

# Repo root on path for shared helper
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, os.path.join(_REPO_ROOT, "src"))


def _key_surface_report(key: str) -> str:
    """Non-secret hints so you can spot copy/paste mistakes."""

    lines = [
        f"Key length: {len(key)} (typical Gemini Developer keys are ~39 chars; off-by-one often means an extra space/newline)",
        f"Starts with 'AIza': {str(key.startswith('AIza')).lower()}",
        f"Contains whitespace: {str(any(ch.isspace() for ch in key)).lower()}",
        f"All ASCII printable: {str(key.isascii() and key.isprintable()).lower()}",
    ]
    # Keys from AI Studio are normally alphanumeric after the prefix; '-' inside often means bad paste.
    body = key[4:] if key.startswith("AIza") else key
    if "-" in body:
        lines.append(
            "WARNING: Character '-' seen inside the key. Standard Google API keys are usually "
            "one continuous alphanumeric string (no hyphen in the middle). Recopy from AI Studio "
            "or remove stray punctuation."
        )
    return "\n".join(lines)


def _which_env_var_supplied_key() -> str:
    g = (os.environ.get("GOOGLE_API_KEY") or "").strip()
    m = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if g and m:
        return "GOOGLE_API_KEY and GEMINI_API_KEY (using GOOGLE first, per SDK)"
    if g:
        return "GOOGLE_API_KEY only"
    if m:
        return "GEMINI_API_KEY only"
    return "none"


def _rest_generate_smoke(api_key: str, model_id: str) -> tuple[bool, str]:
    """
    Minimal ``generateContent`` via HTTPS only (stdlib).
    Same API your key must work with as ``google-genai`` for the Developer API.
    """

    path = f"v1beta/models/{model_id}:generateContent"
    q = urllib.parse.urlencode({"key": api_key})
    url = f"https://generativelanguage.googleapis.com/{path}?{q}"
    payload = json.dumps(
        {
            "contents": [
                {"role": "user", "parts": [{"text": 'Reply with exactly one word: ok'}]}
            ]
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            raw = resp.read().decode()
            data = json.loads(raw)
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code} body={e.read().decode()[:800]}"
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"

    try:
        parts = data["candidates"][0]["content"]["parts"]
        text = parts[0].get("text", "")[:200]
    except (KeyError, IndexError) as e:
        text = f"(parse note: {e}) raw keys={list(data.keys())}"
    return True, text


def _silence_third_party_stderr_noise() -> None:
    """Prime urllib3 import without LibreSSL noise; filter auth FutureWarnings on genai import."""

    warnings.filterwarnings("ignore", category=FutureWarning, module="google.auth")
    warnings.filterwarnings("ignore", category=FutureWarning, module="google.oauth2")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import urllib3  # noqa: F401
    except ImportError:
        pass


def main() -> int:
    from docbuilder.llm.env_keys import api_key_from_env

    print(f"Environment resolution: {_which_env_var_supplied_key()}\n", flush=True)

    key = api_key_from_env() or ""
    if not key:
        print(
            "No API key found. Set GEMINI_API_KEY or GOOGLE_API_KEY.\n"
            "Create a key: https://aistudio.google.com/apikey",
            file=sys.stderr,
        )
        return 1

    print(
        "Local checks (does not contact Google yet):\n" + _key_surface_report(key) + "\n",
        flush=True,
    )

    from docbuilder.llm.masking import format_masked_api_key

    print(
        "Key fingerprint passed to google.genai.Client (masked): "
        + format_masked_api_key(key)
        + "\n",
        flush=True,
    )

    model = os.environ.get("GEMINI_SMOKE_MODEL", "gemini-2.5-flash")

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            from google import genai
    except ImportError:
        print("Install deps: python3 -m pip install -e .", file=sys.stderr, flush=True)
        return 1

    sdk_err: Exception | None = None
    try:
        client = genai.Client(api_key=key)
        resp = client.models.generate_content(
            model=model,
            contents='Reply with exactly one word: "ok"',
        )
        text = (resp.text or "").strip()
        print("SUCCESS — google-genai SDK accepted the key.", flush=True)
        print(f"Model: {model}", flush=True)
        print(f"Response preview: {text[:200]}", flush=True)
        return 0
    except Exception as e:
        sdk_err = e
        print(
            f"\n--- google-genai SDK call failed ({type(e).__name__}) — trying direct HTTPS ---\n",
            flush=True,
        )
        print(f"SDK error detail: {e}\n", flush=True)

    ok, rest_msg = _rest_generate_smoke(key, model)
    if ok:
        print(
            "SUCCESS — direct HTTPS to generativelanguage.googleapis.com worked.",
            flush=True,
        )
        print(
            "Your key IS valid for the Gemini Developer API. Other apps can still work "
            "while this SDK fails (client version, proxy, or TLS difference).",
            flush=True,
        )
        print(f"Model: {model}", flush=True)
        print(f"REST response preview: {rest_msg}", flush=True)
        return 0

    print(f"FAILED — REST fallback: {rest_msg}", file=sys.stderr, flush=True)
    if sdk_err is not None:
        print(f"(Earlier SDK error was: {sdk_err})", file=sys.stderr, flush=True)
    print(
        "\nBoth the Python SDK and raw HTTPS were rejected for this key on "
        "generativelanguage.googleapis.com.\n"
        "Other “working” apps often use **Vertex AI** (project + region + different auth), "
        "**OAuth**, or a **different env var** than the one this shell exports.\n"
        "\nIf you see API_KEY_INVALID:\n"
        "  1) New key: https://aistudio.google.com/apikey\n"
        "  2) GCP key restrictions / enable Generative Language API — see README.\n"
        "  3) Another model: GEMINI_SMOKE_MODEL=gemini-2.0-flash …\n",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    _silence_third_party_stderr_noise()
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
