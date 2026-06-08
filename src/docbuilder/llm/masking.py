"""Masked API key fingerprints — no google imports."""

from __future__ import annotations


def format_masked_api_key(api_key: str) -> str:
    """Non-secret fingerprint for debugging (first 8 + last 4 + length)."""

    k = api_key.strip()
    if len(k) >= 12:
        return f"{k[:8]}…{k[-4:]} (length={len(k)})"
    if len(k) >= 8:
        return f"{k[:4]}…{k[-2:]} (length={len(k)})"
    return f"(unexpected length {len(k)} — check copy/paste)"
