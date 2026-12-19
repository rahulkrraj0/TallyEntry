"""SSRF protection, input/output sanitization, secret scrubbing, and prompt-injection delimiters."""

from __future__ import annotations

import ipaddress
import re
import socket
from urllib.parse import urlparse

DEFAULT_OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
_ALLOWED_HOSTS = {"openrouter.ai", "api.openrouter.ai", "api.openai.com", "generativelanguage.googleapis.com"}
_BLOCKED_HOSTNAMES = {"localhost", "metadata.google.internal", "metadata.internal"}
_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{1,159}$")

# Strip ASCII control chars (except \n, \t) and zero-width / bidi override chars used in prompt-injection attacks.
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
_SECRET_PATTERNS = (
    re.compile(r"\bsk-(?:or-)?[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\bgsk_[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bxai-[A-Za-z0-9]{16,}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._-]{16,}\b"),
)


def _is_non_public_ip(addr: str) -> bool:
    ip = ipaddress.ip_address(addr)
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_base_url(base_url: str, *, provider: str, resolve_dns: bool = True) -> str:
    """Validate an AI API base URL: HTTPS only, standard port 443, no query/fragment/creds, public hosts only."""
    cleaned = (base_url or DEFAULT_OPENROUTER_BASE_URL).strip().rstrip("/")
    if provider == "openrouter" and not (base_url or "").strip():
        return DEFAULT_OPENROUTER_BASE_URL

    parsed = urlparse(cleaned)
    if parsed.scheme != "https":
        raise ValueError("AI API base URL must use HTTPS.")
    if parsed.username or parsed.password:
        raise ValueError("Credentials must not be embedded in the API base URL.")
    if parsed.query or parsed.fragment:
        raise ValueError("AI API base URL must not contain query parameters or fragments.")
    if parsed.port not in (None, 443):
        raise ValueError("AI API base URL must use standard HTTPS port 443.")

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise ValueError("AI API base URL must include a valid hostname.")
    if hostname in _BLOCKED_HOSTNAMES or hostname.endswith(".local") or hostname.endswith(".internal"):
        raise ValueError("Internal or loopback hostnames are not allowed.")
    if provider == "openrouter" and hostname not in _ALLOWED_HOSTS:
        raise ValueError("OpenRouter keys must use https://openrouter.ai/api/v1.")

    # Reject all literal IP addresses (prevents IP obfuscation / direct internal metadata targeting).
    try:
        ipaddress.ip_address(hostname)
        raise ValueError("Direct IP addresses are not allowed for AI API endpoints; use a public HTTPS hostname.")
    except ValueError as exc:
        if "Direct IP addresses" in str(exc):
            raise

    if resolve_dns and hostname not in _ALLOWED_HOSTS:
        try:
            infos = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise ValueError(f"Could not resolve host '{hostname}'.") from exc
        if not infos:
            raise ValueError(f"Host '{hostname}' did not resolve to any address.")
        for info in infos:
            if _is_non_public_ip(info[4][0]):
                raise ValueError("Custom AI endpoint resolves to a non-public IP address.")
    return cleaned


def validate_model_id(model_id: str) -> str:
    cleaned = (model_id or "").strip()
    if not cleaned:
        return ""
    if not _MODEL_ID_RE.fullmatch(cleaned):
        raise ValueError("Model ID contains invalid characters.")
    return cleaned


def sanitize_untrusted_text(text: str, *, max_len: int | None = None) -> str:
    """Strip control, zero-width, and bidi-override characters from untrusted document text."""
    cleaned = _CONTROL_RE.sub("", str(text or ""))
    if max_len is not None:
        cleaned = cleaned[:max_len]
    return cleaned


def scrub_secrets(text: str) -> str:
    """Redact accidental API key or Bearer token patterns from model outputs and error strings."""
    cleaned = str(text or "")
    for pat in _SECRET_PATTERNS:
        cleaned = pat.sub("[REDACTED_SECRET]", cleaned)
    return cleaned


def wrap_untrusted_data(tag: str, content: str) -> str:
    """Wrap untrusted text in explicit XML-style delimiters, neutralizing any fake closing tag inside."""
    safe_tag = re.sub(r"[^a-z0-9_]", "", tag.lower()) or "untrusted_document_data"
    sanitized = sanitize_untrusted_text(content)
    # Neutralize embedded closing/opening tags matching the wrapper.
    neutralized = re.sub(rf"</?\s*{re.escape(safe_tag)}\b[^>]*>", "[tag-removed]", sanitized, flags=re.IGNORECASE)
    return f"<{safe_tag}>\n{neutralized}\n</{safe_tag}>"
