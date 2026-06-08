"""JSON schemas compatible with the Gemini Developer API (google-genai)."""

from __future__ import annotations

from typing import Any, Dict


# Dict[str, str] in Pydantic becomes additionalProperties, which Gemini rejects.
DOCX_TEMPLATE_PATCH_GEMINI_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "updates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "region_id": {"type": "string"},
                    "text": {"type": "string"},
                },
                "required": ["region_id", "text"],
            },
        }
    },
    "required": ["updates"],
}


def sanitize_schema_for_gemini(schema: Any) -> Any:
    """Remove fields the Gemini Developer API rejects (e.g. additionalProperties)."""

    if isinstance(schema, dict):
        cleaned: dict[str, Any] = {}
        for key, value in schema.items():
            if key in ("additionalProperties", "additional_properties"):
                continue
            cleaned[key] = sanitize_schema_for_gemini(value)
        return cleaned
    if isinstance(schema, list):
        return [sanitize_schema_for_gemini(item) for item in schema]
    return schema


def normalize_template_patch_payload(data: Any) -> Dict[str, Any]:
    """
    Accept Gemini patch JSON (updates as array) or legacy dict maps for validation.
    """

    if not isinstance(data, dict):
        return data  # type: ignore[return-value]
    updates = data.get("updates")
    if not isinstance(updates, list):
        return data
    mapped: dict[str, str] = {}
    for item in updates:
        if not isinstance(item, dict):
            continue
        region_id = item.get("region_id") or item.get("id")
        text = item.get("text")
        if region_id is None or text is None:
            continue
        mapped[str(region_id)] = str(text)
    return {**data, "updates": mapped}
