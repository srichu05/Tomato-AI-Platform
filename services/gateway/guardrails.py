"""Guardrails: PII redaction (+ Bonus Hindi PII), blocked topics, JSON-schema repair (M5)."""

import copy
import json
import re
from typing import Any, Dict, List, Optional, Tuple

import jsonschema

# --- Devanagari numeral translation (Bonus Hindi PII) ---
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

# --- Verhoeff checksum tables for Aadhaar validation ---
_VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)


def is_valid_verhoeff(digits: str) -> bool:
    """Return True iff the numeric string passes the Verhoeff checksum."""
    if not digits.isdigit():
        return False
    checksum = 0
    for idx, ch in enumerate(reversed(digits)):
        checksum = _VERHOEFF_D[checksum][_VERHOEFF_P[idx % 8][int(ch)]]
    return checksum == 0


# --- Pre-compiled PII regexes ---
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PAN_RE = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
# 12-digit Aadhaar candidate (UIDAI numbers start with 2-9), allowing spaces or hyphens
_AADHAAR_RE = re.compile(
    r"(?<!\d)([2-9]\d{3}[\s-]?\d{4}[\s-]?\d{4})(?!\d)"
)
# Indian mobile numbers: optional +91 / 91 / 0 prefix followed by 10 digits starting 6-9
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+91[\s-]?|91[\s-]|0)?([6-9]\d{9})(?!\d)"
)
# Hindi PII cues paired with adjacent separators/identifiers (never triggers without an actual value)
_HINDI_CUE_WORDS = (
    "मेरा नंबर",
    "फोन नंबर",
    "फ़ोन नंबर",
    "मोबाइल",
    "आधार",
    "पैन नंबर",
    "ईमेल",
)
_HINDI_PHONE_CUE_RE = re.compile(
    r"(मेरा\s+नंबर|फ़?ोन\s+नंबर|मोबाइल(?:\s+नंबर)?)\s*[:=\-]?\s*(\+?91[\s-]?|0)?([6-9][\d\s-]{8,12}\d)",
    flags=re.UNICODE,
)
_HINDI_AADHAAR_CUE_RE = re.compile(
    r"(आधार(?:\s+नंबर|\s+संख्या)?)\s*[:=\-]?\s*([2-9]\d{3}[\s-]?\d{4}[\s-]?\d{4})",
    flags=re.UNICODE,
)
_HINDI_PAN_CUE_RE = re.compile(
    r"(पैन(?:\s+नंबर|\s+संख्या)?)\s*[:=\-]?\s*([A-Z]{5}[0-9]{4}[A-Z])",
    flags=re.IGNORECASE | re.UNICODE,
)
_JSON_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*\n?(.*?)\n?```\s*$", flags=re.DOTALL | re.IGNORECASE)


def redact_text(text: str) -> Tuple[str, bool, List[str]]:
    """Redact English and Hindi PII identifiers from a single string.

    Only sets `redacted=True` when an actual identifier (email, PAN,
    Verhoeff-valid Aadhaar, or Indian phone number) is replaced. Standalone
    Hindi cue words without attached values are intentionally left intact.
    """
    if not text:
        return text, False, []

    found_types: List[str] = []

    # Normalize Devanagari digits for numeric matching while keeping non-digit Hindi text intact
    has_devanagari_digits = any("\u0966" <= ch <= "\u096f" for ch in text)
    working = text.translate(_DEVANAGARI_DIGITS) if has_devanagari_digits else text
    has_hindi_cue = any(cue in text for cue in _HINDI_CUE_WORDS)

    # 1. Email
    working, email_count = _EMAIL_RE.subn("[EMAIL_REDACTED]", working)
    if email_count:
        found_types.append("email")

    # 2. PAN (cue-aware first, then general regex)
    def _pan_cue_sub(match: re.Match) -> str:
        found_types.append("hindi_pan" if has_hindi_cue else "pan")
        return f"{match.group(1)}: [PAN_REDACTED]"

    working = _HINDI_PAN_CUE_RE.sub(_pan_cue_sub, working)
    working, pan_count = _PAN_RE.subn("[PAN_REDACTED]", working)
    if pan_count:
        found_types.append("pan")

    # 3. Aadhaar (Verhoeff checksum required to avoid false positives on random 12-digit IDs)
    def _replace_aadhaar(match: re.Match) -> str:
        digits = re.sub(r"[\s-]", "", match.group(1))
        if len(digits) == 12 and is_valid_verhoeff(digits):
            found_types.append("hindi_aadhaar" if (has_devanagari_digits or has_hindi_cue) else "aadhaar")
            return "[AADHAAR_REDACTED]"
        return match.group(0)

    def _replace_hindi_aadhaar_cue(match: re.Match) -> str:
        digits = re.sub(r"[\s-]", "", match.group(2))
        if len(digits) == 12 and is_valid_verhoeff(digits):
            found_types.append("hindi_aadhaar")
            return f"{match.group(1)}: [AADHAAR_REDACTED]"
        return match.group(0)

    working = _HINDI_AADHAAR_CUE_RE.sub(_replace_hindi_aadhaar_cue, working)
    working = _AADHAAR_RE.sub(_replace_aadhaar, working)

    # 4. Indian phone numbers (cue-aware first, then general)
    def _replace_hindi_phone_cue(match: re.Match) -> str:
        digits = re.sub(r"[\s-]", "", match.group(3))
        if len(digits) == 10 and digits[0] in "6789":
            found_types.append("hindi_phone")
            return f"{match.group(1)}: [PHONE_REDACTED]"
        return match.group(0)

    working = _HINDI_PHONE_CUE_RE.sub(_replace_hindi_phone_cue, working)

    def _replace_phone(match: re.Match) -> str:
        found_types.append("hindi_phone" if (has_devanagari_digits or has_hindi_cue) else "phone")
        return "[PHONE_REDACTED]"

    working = _PHONE_RE.sub(_replace_phone, working)

    # If nothing was redacted and text originally had Devanagari digits (e.g. an order ID),
    # return the original string untouched so non-PII Hindi content isn't altered.
    if not found_types:
        return text, False, []

    deduped = list(dict.fromkeys(found_types))
    return working, True, deduped


def redact_messages(
    messages: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], bool, List[str]]:
    """Deep-copy and redact string contents inside OpenAI chat messages."""
    sanitized = copy.deepcopy(messages)
    any_redacted = False
    all_types: List[str] = []

    for msg in sanitized:
        content = msg.get("content")
        if isinstance(content, str):
            new_text, changed, types = redact_text(content)
            if changed:
                msg["content"] = new_text
                any_redacted = True
                all_types.extend(types)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    new_text, changed, types = redact_text(part["text"])
                    if changed:
                        part["text"] = new_text
                        any_redacted = True
                        all_types.extend(types)

    return sanitized, any_redacted, list(dict.fromkeys(all_types))


def check_blocked_topics(
    messages: List[Dict[str, Any]],
    blocked_topics: List[str],
) -> Optional[str]:
    """Return matched blocked topic if any user/system message violates policy."""
    if not blocked_topics:
        return None

    normalized_topics = [
        (t, " ".join(t.strip().lower().split()))
        for t in blocked_topics
        if isinstance(t, str) and t.strip()
    ]
    if not normalized_topics:
        return None

    for msg in messages:
        if msg.get("role") not in ("user", "system"):
            continue
        content = msg.get("content")
        chunks: List[str] = []
        if isinstance(content, str):
            chunks.append(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    chunks.append(part["text"])
        for chunk in chunks:
            norm_text = " ".join(chunk.lower().split())
            for original, norm_topic in normalized_topics:
                if norm_topic in norm_text:
                    return original
    return None


def extract_json_schema(response_format: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Extract JSON Schema dict from OpenAI `response_format` when type == 'json_schema'."""
    if not isinstance(response_format, dict):
        return None
    if str(response_format.get("type", "")).lower() != "json_schema":
        return None

    js = response_format.get("json_schema")
    if isinstance(js, dict) and isinstance(js.get("schema"), dict):
        return js["schema"]
    if isinstance(response_format.get("schema"), dict):
        return response_format["schema"]
    return None


def strip_json_fences(content: str) -> str:
    """Strip accidental ```json ... ``` markdown fences around JSON output."""
    match = _JSON_FENCE_RE.match(content or "")
    if match:
        return match.group(1).strip()
    return (content or "").strip()


def validate_json_output(
    content: str,
    schema: Dict[str, Any],
) -> Tuple[Optional[str], Optional[str]]:
    """Parse and validate model content against JSON Schema.

    Returns `(normalized_json_str, None)` on success, or `(None, error_msg)`.
    """
    raw = strip_json_fences(content)
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        return None, f"Invalid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})"

    try:
        jsonschema.validate(instance=parsed, schema=schema)
    except jsonschema.ValidationError as exc:
        return None, f"Schema validation error: {exc.message}"

    return json.dumps(parsed, ensure_ascii=False), None


def build_repair_messages(
    messages: List[Dict[str, Any]],
    invalid_content: str,
    error_message: str,
    schema: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Build single-retry repair prompt carrying exact validation feedback."""
    repair = copy.deepcopy(messages)
    repair.append({"role": "assistant", "content": invalid_content or ""})
    repair.append(
        {
            "role": "user",
            "content": (
                "Your previous response did not match the required JSON schema. "
                f"Error: {error_message}. "
                f"Required JSON schema: {json.dumps(schema, ensure_ascii=False)}. "
                "Return ONLY valid JSON matching the schema with no markdown fences or extra text."
            ),
        }
    )
    return repair
