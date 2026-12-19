"""Token-saving sample compaction, PII masking, stable cache fingerprinting, and image checks."""

from __future__ import annotations

import base64
import hashlib
import json
import re

from app.domains.ai_assistant.security import sanitize_untrusted_text

_GSTIN_RE = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b")
_LONG_DIGITS_RE = re.compile(r"\b\d{7,}\b")
_DATA_URL_RE = re.compile(r"^data:(image/(?:jpeg|jpg|png|webp));base64,([A-Za-z0-9+/=\s]+)$", re.IGNORECASE)


def redact_sample_cell(value: str, *, max_len: int = 80) -> str:
    """Keep structural shape while masking long numbers (account/phone) and GSTINs before LLM calls."""
    text = " ".join(sanitize_untrusted_text(value).split())[:max_len]
    if not text:
        return ""
    text = _GSTIN_RE.sub(lambda m: m.group(0)[:2] + "XXXXX0000X0Z0", text)
    text = _LONG_DIGITS_RE.sub(lambda m: ("X" * max(0, len(m.group(0)) - 3)) + m.group(0)[-3:], text)
    return text


def compact_spreadsheet_sample(
    columns: list[str],
    sample_rows: list[list[str]],
    *,
    max_cols: int = 60,
    max_rows: int = 3,
) -> tuple[list[str], list[list[str]]]:
    clean_cols = [str(c or "").strip()[:80] for c in columns[:max_cols]]
    # Skip header row if it's duplicated in sample_rows[0]
    norm_header = [c.casefold() for c in clean_cols if c]
    rows: list[list[str]] = []
    for raw in sample_rows:
        trimmed = [redact_sample_cell(cell, max_len=80) for cell in raw[:max_cols]]
        if not any(trimmed):
            continue
        if norm_header and [c.casefold() for c in trimmed if c][: len(norm_header)] == norm_header:
            continue
        rows.append(trimmed)
        if len(rows) >= max_rows:
            break
    return clean_cols, rows


def compact_pdf_lines(
    lines: list[str],
    *,
    head: int = 45,
    tail: int = 25,
    max_chars: int = 3500,
) -> list[str]:
    """Deduplicate consecutive lines and keep header + footer lines within a strict token budget."""
    deduped: list[str] = []
    prev = None
    for raw in lines:
        cleaned = " ".join(str(raw or "").split())[:180]
        if not cleaned or cleaned == "... (middle lines omitted) ...":
            continue
        if cleaned.casefold() == prev:
            continue
        prev = cleaned.casefold()
        deduped.append(cleaned)

    selected = deduped if len(deduped) <= head + tail else [*deduped[:head], "... (omitted) ...", *deduped[-tail:]]
    out: list[str] = []
    total = 0
    for line in selected:
        if total + len(line) + 1 > max_chars:
            break
        out.append(line)
        total += len(line) + 1
    return out


def template_cache_key(
    *,
    kind: str,
    file_format: str,
    columns: list[str],
    text_lines: list[str],
) -> str:
    """Stable SHA-256 based on headers (spreadsheets) or compacted label structure (PDFs)."""
    payload = {
        "kind": kind,
        "file_format": file_format,
        "columns": [c.strip().casefold() for c in columns] if file_format == "spreadsheet" else [],
        "lines": [line.strip().casefold()[:80] for line in text_lines[:60]] if file_format == "pdf" else [],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def bytes_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _matches_image_magic(mime: str, raw_bytes: bytes) -> bool:
    if mime == "image/png":
        return raw_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    if mime == "image/jpeg":
        return raw_bytes.startswith(b"\xff\xd8\xff")
    if mime == "image/webp":
        return len(raw_bytes) >= 12 and raw_bytes.startswith(b"RIFF") and raw_bytes[8:12] == b"WEBP"
    return False


def validate_image_data_url(data_url: str, *, max_bytes: int) -> tuple[str, bytes]:
    match = _DATA_URL_RE.match((data_url or "").strip())
    if not match:
        raise ValueError("Invalid image data URL. Send a compressed JPEG, PNG, or WebP image.")
    mime = match.group(1).lower()
    if mime == "image/jpg":
        mime = "image/jpeg"
    raw_b64 = match.group(2)
    try:
        raw_bytes = base64.b64decode(raw_b64, validate=True)
    except Exception as exc:
        raise ValueError("Image base64 payload could not be decoded.") from exc
    if not raw_bytes:
        raise ValueError("Compressed image payload is empty.")
    if len(raw_bytes) > max_bytes:
        raise ValueError(
            f"Compressed image exceeds the {max_bytes // 1024} KB limit. Resize/compress it before calling AI OCR."
        )
    if not _matches_image_magic(mime, raw_bytes):
        raise ValueError(f"Image payload bytes do not match declared type '{mime}'.")
    return f"data:{mime};base64,{base64.b64encode(raw_bytes).decode('ascii')}", raw_bytes
