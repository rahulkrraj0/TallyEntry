"""Async OpenRouter / OpenAI-compatible HTTP client (zero logging of prompts, file contents, or keys)."""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

from app.core.config import get_settings
from app.domains.ai_assistant.security import scrub_secrets, validate_base_url

logger = logging.getLogger("tallyentry.ai_assistant.client")
_MAX_RESPONSE_BYTES = 2 * 1024 * 1024  # 2 MiB hard cap against oversized responses

# Conservative fallback USD per 1M tokens when provider omits usage.cost.
_FALLBACK_COST_PER_1M_USD: tuple[tuple[str, float, float], ...] = (
    ("flash", 0.15, 0.60),
    ("mini", 0.25, 1.00),
    ("haiku", 0.80, 4.00),
    ("deepseek", 0.27, 1.10),
    ("qwen", 0.20, 0.60),
    ("default", 0.50, 1.50),
)
_EXHAUSTED_HINTS = (
    "insufficient credits",
    "insufficient_quota",
    "quota exceeded",
    "credit balance is too low",
    "more credits",
    "payment required",
    "out of credits",
    "billing",
)


@dataclass(frozen=True)
class AIProviderResult:
    text: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    provider_cost_usd: float
    latency_ms: int


class AIProviderError(Exception):
    """Typed provider failure used by the fallback circuit breaker."""

    def __init__(
        self,
        kind: str,  # exhausted | rate_limited | invalid | transient | bad_output
        message: str,
        *,
        status_code: int | None = None,
        retry_after_seconds: int | None = None,
    ):
        super().__init__(message)
        self.kind = kind
        self.message = message[:280]
        self.status_code = status_code
        self.retry_after_seconds = retry_after_seconds


def estimate_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    lower = (model or "").strip().lower()
    if lower.endswith(":free"):
        return 0.0
    in_rate, out_rate = _FALLBACK_COST_PER_1M_USD[-1][1:]
    for token, r_in, r_out in _FALLBACK_COST_PER_1M_USD[:-1]:
        if token in lower:
            in_rate, out_rate = r_in, r_out
            break
    return (max(0, prompt_tokens) * in_rate + max(0, completion_tokens) * out_rate) / 1_000_000.0


def extract_first_json_object(raw_text: str) -> dict[str, Any]:
    """Parse JSON from a model response, tolerating optional markdown code fences."""
    trimmed = (raw_text or "").strip()
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", trimmed, re.IGNORECASE)
    candidate = fenced.group(1).strip() if fenced else trimmed
    start = candidate.find("{")
    if start == -1:
        raise AIProviderError("bad_output", "Model did not return a JSON object.")
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(candidate)):
        ch = candidate[index]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    parsed = json.loads(candidate[start : index + 1])
                except json.JSONDecodeError as exc:
                    raise AIProviderError("bad_output", "Model returned invalid JSON syntax.") from exc
                if not isinstance(parsed, dict):
                    raise AIProviderError("bad_output", "Model returned JSON that is not an object.")
                return parsed
    raise AIProviderError("bad_output", "Model returned incomplete JSON.")


def _parse_retry_after(header_value: str | None) -> int | None:
    if not header_value:
        return None
    try:
        seconds = int(float(header_value.strip()))
        return max(10, min(seconds, 3600))
    except ValueError:
        return None


def _classify_http_error(resp: httpx.Response) -> AIProviderError:
    status_code = resp.status_code
    retry_after = _parse_retry_after(resp.headers.get("retry-after"))
    body_text = ""
    try:
        payload = resp.json()
        err = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(err, dict):
            body_text = str(err.get("message") or err.get("code") or "")
        elif isinstance(err, str):
            body_text = err
    except Exception:
        body_text = resp.text[:300]
    lower = body_text.lower()

    if status_code == 402 or any(hint in lower for hint in _EXHAUSTED_HINTS):
        return AIProviderError(
            "exhausted",
            "API key credits/quota exhausted.",
            status_code=status_code,
            retry_after_seconds=3600,
        )
    if status_code in {401, 403}:
        return AIProviderError("invalid", "API key was rejected (invalid or revoked).", status_code=status_code)
    if status_code == 429:
        return AIProviderError(
            "rate_limited",
            "API key hit rate limit.",
            status_code=status_code,
            retry_after_seconds=retry_after or 60,
        )
    if status_code == 404:
        if "data policy" in lower or "data_collection" in lower or "privacy" in lower:
            return AIProviderError(
                "bad_output",
                "No endpoint matched this model under your data-collection policy (HTTP 404). Pick a ZDR-compatible model or adjust data_collection_policy in Admin -> AI & Credits.",
                status_code=404,
            )
        return AIProviderError(
            "bad_output",
            "Model ID not found or retired on provider (HTTP 404). Update Default text/vision model in Admin -> AI & Credits (e.g. google/gemini-2.5-flash).",
            status_code=404,
        )
    if status_code >= 500:
        return AIProviderError(
            "transient",
            f"Provider temporarily unavailable (HTTP {status_code}).",
            status_code=status_code,
            retry_after_seconds=120,
        )
    return AIProviderError(
        "bad_output",
        f"Provider rejected the request (HTTP {status_code}).",
        status_code=status_code,
    )


async def call_chat_completion(
    *,
    base_url: str,
    api_key: str,
    model: str,
    provider: str,
    messages: list[dict[str, Any]],
    max_tokens: int = 800,
    temperature: float = 0.0,
    json_mode: bool = True,
    data_collection_policy: str = "deny",
    timeout_seconds: int | None = None,
) -> AIProviderResult:
    settings = get_settings()
    # Re-validate at request time to defend against DNS rebinding on custom OpenAI-compatible hosts.
    try:
        safe_base_url = validate_base_url(base_url, provider=provider, resolve_dns=True)
    except ValueError as exc:
        raise AIProviderError("invalid", scrub_secrets(str(exc))) from exc

    endpoint = f"{safe_base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    if provider == "openrouter":
        headers["HTTP-Referer"] = settings.ai_site_url
        headers["X-Title"] = settings.ai_app_name

    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    if provider == "openrouter" and data_collection_policy == "deny":
        payload["provider"] = {"data_collection": "deny"}
    # Gemini OpenAI-compat models default to heavy hidden thinking; cap it to "low" for fast, token-efficient OCR/JSON.
    if "generativelanguage.googleapis.com" in safe_base_url:
        payload["reasoning_effort"] = "low"
    # OpenRouter reasoning models (e.g. nemotron-*-reasoning) burn all max_tokens thinking unless capped.
    elif provider == "openrouter" and any(
        tok in (model or "").lower() for tok in ("reasoning", "thinking", "nemotron", "r1")
    ):
        payload["reasoning"] = {"effort": "low", "exclude": True}

    started = time.monotonic()
    timeout = timeout_seconds or settings.ai_timeout_seconds
    try:
        # follow_redirects=False blocks 302 redirect SSRF into internal/metadata hosts.
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            resp = await client.post(endpoint, headers=headers, json=payload)
            # Some models reject response_format, provider.data_collection, or reasoning_effort; retry once stripped on 400.
            if resp.status_code == 400 and (
                "response_format" in payload
                or "provider" in payload
                or "reasoning_effort" in payload
                or "reasoning" in payload
            ):
                lower = resp.text.lower()
                if any(
                    k in lower
                    for k in ("response_format", "data_collection", "provider", "json_object", "reasoning_effort", "reasoning")
                ):
                    payload.pop("response_format", None)
                    payload.pop("provider", None)
                    payload.pop("reasoning_effort", None)
                    payload.pop("reasoning", None)
                    resp = await client.post(endpoint, headers=headers, json=payload)
    except httpx.TimeoutException as exc:
        raise AIProviderError("transient", "Provider request timed out.", retry_after_seconds=60) from exc
    except httpx.HTTPError as exc:
        raise AIProviderError("transient", "Network error reaching AI provider.", retry_after_seconds=60) from exc

    latency_ms = int((time.monotonic() - started) * 1000)
    if 300 <= resp.status_code < 400:
        raise AIProviderError("invalid", "AI endpoint attempted an HTTP redirect, which is blocked for safety.", status_code=resp.status_code)
    if len(resp.content) > _MAX_RESPONSE_BYTES:
        raise AIProviderError("bad_output", "AI provider response exceeded the maximum allowed size.")
    if resp.status_code >= 400:
        raise _classify_http_error(resp)

    try:
        data = resp.json()
    except ValueError as exc:
        raise AIProviderError("bad_output", "Provider returned non-JSON HTTP body.") from exc

    if isinstance(data, dict) and data.get("error"):
        err_msg = str(data["error"])
        if any(hint in err_msg.lower() for hint in _EXHAUSTED_HINTS):
            raise AIProviderError("exhausted", "API key credits/quota exhausted.", retry_after_seconds=3600)
        raise AIProviderError("transient", "Provider returned an error payload.", retry_after_seconds=60)

    choices = data.get("choices") or []
    if not choices:
        logger.warning("ai completion rejected model=%s status=200 reason=no_choices", model)
        raise AIProviderError("bad_output", "Provider returned no completion choices.")
    choice0 = choices[0] if isinstance(choices[0], dict) else {}
    finish_reason = str(choice0.get("finish_reason") or "")
    msg = choice0.get("message") or {}
    content = msg.get("content")
    if isinstance(content, list):
        text = "\n".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    else:
        text = str(content or "")
    usage = data.get("usage") or {}
    prompt_tokens = int(usage.get("prompt_tokens") or 0)
    completion_tokens = int(usage.get("completion_tokens") or 0)
    if not text.strip():
        logger.warning(
            "ai completion rejected model=%s status=200 reason=empty_content finish_reason=%s prompt_tokens=%d completion_tokens=%d",
            model,
            finish_reason,
            prompt_tokens,
            completion_tokens,
        )
        if msg.get("reasoning") or msg.get("reasoning_details") or finish_reason == "length":
            raise AIProviderError(
                "bad_output",
                "This model used all max_tokens thinking before returning an answer. Try a non-reasoning model or retry.",
            )
        raise AIProviderError("bad_output", "Provider returned an empty response.")
    raw_cost = usage.get("cost")
    if isinstance(raw_cost, (int, float)) and raw_cost >= 0:
        provider_cost_usd = float(raw_cost)
    else:
        provider_cost_usd = estimate_cost_usd(model, prompt_tokens, completion_tokens)

    used_model = str(data.get("model") or model)
    logger.info(
        "ai completion ok model=%s prompt_tokens=%d completion_tokens=%d cost_usd=%.6f latency_ms=%d",
        used_model,
        prompt_tokens,
        completion_tokens,
        provider_cost_usd,
        latency_ms,
    )
    return AIProviderResult(
        text=text,
        model=used_model,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        provider_cost_usd=provider_cost_usd,
        latency_ms=latency_ms,
    )
