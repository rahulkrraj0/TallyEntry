"""Unified multi-key fallback loop for User BYOK keys -> Wallet Reserve -> Admin Platform keys."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.domains.ai_assistant.client import AIProviderError, AIProviderResult, call_chat_completion
from app.domains.ai_assistant.crypto import decrypt_api_key
from app.domains.ai_assistant.models import AIAPIKey, AISettings, AIUsageLog
from app.domains.ai_assistant.wallet import (
    credits_for_usage,
    ensure_settings,
    ensure_wallet,
    refund_reservation,
    reserve_credits,
    settle_reserved_credits,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


@dataclass
class AttemptFailure:
    owner_type: str
    label: str
    status: str
    message: str


@dataclass
class FallbackOutcome:
    result: AIProviderResult
    key_owner_type: str  # byok | platform | env
    key_id: uuid.UUID | None
    credits_charged: int


class AllKeysExhaustedError(Exception):
    """Raised when every available BYOK and/or platform key fails or balance is insufficient."""

    def __init__(self, status_code: int, message: str, failures: list[AttemptFailure] = field(default_factory=list)):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.failures = failures


async def _record_key_health(
    key_id: uuid.UUID,
    *,
    status: str,
    cooldown_seconds: int | None,
    error_code: str | None,
    error_message: str | None,
) -> None:
    """Persist key status in a fresh session so circuit-breaker state survives request rollbacks."""
    async with SessionLocal() as s:
        row = await s.get(AIAPIKey, key_id)
        if row is None:
            return
        now = _utcnow()
        row.status = status
        if status == "active":
            row.cooldown_until = None
            row.last_error_code = None
            row.last_error_message = None
            row.last_used_at = now
        else:
            row.cooldown_until = now + timedelta(seconds=cooldown_seconds) if cooldown_seconds else None
            row.last_error_code = (error_code or status)[:32]
            row.last_error_message = (error_message or "")[:300]
        row.updated_at = now
        await s.commit()


async def _log_usage(
    *,
    organization_id: uuid.UUID,
    company_id: uuid.UUID | None,
    user_id: str | None,
    task: str,
    key_owner_type: str,
    key_id: uuid.UUID | None,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    provider_cost_usd: float,
    credits_charged: int,
    cached: bool,
    status: str,
    latency_ms: int,
) -> None:
    async with SessionLocal() as s:
        s.add(
            AIUsageLog(
                organization_id=organization_id,
                company_id=company_id,
                user_id=user_id,
                task=task,
                key_owner_type=key_owner_type,
                key_id=key_id,
                model=model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                provider_cost_usd=provider_cost_usd,
                credits_charged=credits_charged,
                cached=cached,
                status=status,
                latency_ms=latency_ms,
            )
        )
        await s.commit()


def _resolve_model(key: AIAPIKey, settings_row: AISettings, *, is_vision: bool) -> str:
    if is_vision:
        return (key.vision_model or settings_row.default_vision_model or settings_row.default_text_model).strip()
    return (key.text_model or settings_row.default_text_model).strip()


def _key_is_cooling_down(key: AIAPIKey, now: datetime) -> bool:
    if key.status == "invalid":
        return True
    cd = _as_utc(key.cooldown_until)
    if cd is not None and cd > now:
        return True
    return False


async def _try_pool(
    keys: list[AIAPIKey],
    *,
    owner_label: str,
    settings_row: AISettings,
    is_vision: bool,
    messages: list[dict[str, Any]],
    max_tokens: int,
    failures: list[AttemptFailure],
) -> tuple[AIProviderResult, AIAPIKey] | None:
    now = _utcnow()
    for key in keys:
        if not key.is_enabled:
            continue
        if _key_is_cooling_down(key, now):
            msg = key.last_error_message or (
                "Key is marked invalid — update or retest it."
                if key.status == "invalid"
                else f"Key temporarily paused ({key.status})."
            )
            failures.append(AttemptFailure(owner_label, key.label, key.status, msg))
            continue

        secret = decrypt_api_key(key.api_key_encrypted)
        if not secret:
            await _record_key_health(
                key.id,
                status="invalid",
                cooldown_seconds=None,
                error_code="decrypt_failed",
                error_message="Stored key could not be decrypted. Re-enter this key.",
            )
            failures.append(AttemptFailure(owner_label, key.label, "invalid", "Stored key could not be decrypted."))
            continue

        model = _resolve_model(key, settings_row, is_vision=is_vision)
        try:
            result = await call_chat_completion(
                base_url=key.base_url,
                api_key=secret,
                model=model,
                provider=key.provider,
                messages=messages,
                max_tokens=max_tokens,
                json_mode=True,
                data_collection_policy=settings_row.data_collection_policy,
            )
            await _record_key_health(key.id, status="active", cooldown_seconds=None, error_code=None, error_message=None)
            return result, key
        except AIProviderError as exc:
            # On bad_output (400 / invalid JSON), try default fallback model once on SAME key before giving up.
            if exc.kind == "bad_output" and settings_row.default_fallback_model and settings_row.default_fallback_model != model:
                try:
                    result = await call_chat_completion(
                        base_url=key.base_url,
                        api_key=secret,
                        model=settings_row.default_fallback_model,
                        provider=key.provider,
                        messages=messages,
                        max_tokens=max_tokens,
                        json_mode=True,
                        data_collection_policy=settings_row.data_collection_policy,
                    )
                    await _record_key_health(key.id, status="active", cooldown_seconds=None, error_code=None, error_message=None)
                    return result, key
                except AIProviderError as retry_exc:
                    exc = retry_exc

            if exc.kind == "exhausted":
                await _record_key_health(
                    key.id,
                    status="exhausted",
                    cooldown_seconds=exc.retry_after_seconds or 3600,
                    error_code=str(exc.status_code or "402"),
                    error_message=exc.message,
                )
            elif exc.kind == "rate_limited":
                await _record_key_health(
                    key.id,
                    status="rate_limited",
                    cooldown_seconds=exc.retry_after_seconds or 60,
                    error_code="429",
                    error_message=exc.message,
                )
            elif exc.kind == "invalid":
                await _record_key_health(
                    key.id,
                    status="invalid",
                    cooldown_seconds=None,
                    error_code=str(exc.status_code or "401"),
                    error_message=exc.message,
                )
            elif exc.kind == "transient":
                await _record_key_health(
                    key.id,
                    status="rate_limited",
                    cooldown_seconds=exc.retry_after_seconds or 60,
                    error_code=str(exc.status_code or "5xx"),
                    error_message=exc.message,
                )

            failures.append(AttemptFailure(owner_label, key.label, exc.kind, exc.message))
            if exc.kind == "bad_output" and exc.status_code != 404:
                # Do not burn all other keys on a malformed request (but DO fail over on provider/model 404).
                break
    return None


def _format_exhausted_message(failures: list[AttemptFailure], *, wallet_empty: bool, has_byok: bool) -> str:
    parts = []
    for f in failures[:5]:
        tag = "Your key" if f.owner_type == "byok" else "Platform key"
        parts.append(f"{tag} '{f.label}': {f.status} ({f.message})")
    detail = "; ".join(parts)
    if has_byok and wallet_empty:
        return f"All your API keys are exhausted or unavailable, and your TallyEntry AI credit balance is too low. Add/update an API key or recharge credits. Details: {detail}"
    if wallet_empty:
        return "Your TallyEntry AI credit balance is too low. Recharge credits or add your own OpenRouter API key in Settings -> AI & Credits."
    if parts:
        return f"All configured AI API keys failed or ran out of quota. {detail}"
    return "No AI API key is configured. Add your own OpenRouter key in Settings -> AI & Credits or ask an administrator to configure platform keys."


async def execute_with_fallback(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    company_id: uuid.UUID | None,
    user_id: str | None,
    has_active_subscription: bool,
    task: str,
    messages: list[dict[str, Any]],
    is_vision: bool = False,
    max_tokens: int = 800,
    estimated_reserve_credits: int = 50,
) -> FallbackOutcome:
    """Execute an AI call through User BYOK fallback chain, then prepaid wallet + Admin platform loop."""
    settings_row = await ensure_settings(session)
    wallet = await ensure_wallet(session, organization_id)
    # Commit any newly-created settings/wallet row so helper sessions recording key health/usage never hold SQLite locks.
    await session.commit()
    cfg = get_settings()
    day_start = _utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    calls_today = int(
        (
            await session.execute(
                select(func.count(AIUsageLog.id)).where(
                    AIUsageLog.organization_id == organization_id,
                    AIUsageLog.cached.is_(False),
                    AIUsageLog.created_at >= day_start,
                )
            )
        ).scalar_one()
    )
    if calls_today >= cfg.ai_daily_org_call_limit:
        raise AllKeysExhaustedError(
            429,
            f"Daily AI request limit reached ({cfg.ai_daily_org_call_limit} calls/day). Try again tomorrow or contact support.",
        )
    failures: list[AttemptFailure] = []

    # 1. Organization BYOK fallback chain (0 platform credits charged).
    byok_allowed = has_active_subscription or not settings_row.byok_requires_active_subscription
    byok_keys: list[AIAPIKey] = []
    if byok_allowed:
        byok_keys = list(
            (
                await session.execute(
                    select(AIAPIKey)
                    .where(
                        AIAPIKey.owner_type == "organization",
                        AIAPIKey.organization_id == organization_id,
                        AIAPIKey.is_enabled.is_(True),
                    )
                    .order_by(AIAPIKey.priority.asc(), AIAPIKey.created_at.asc())
                )
            ).scalars().all()
        )
        if byok_keys:
            hit = await _try_pool(
                byok_keys,
                owner_label="byok",
                settings_row=settings_row,
                is_vision=is_vision,
                messages=messages,
                max_tokens=max_tokens,
                failures=failures,
            )
            if hit is not None:
                result, used_key = hit
                await _log_usage(
                    organization_id=organization_id,
                    company_id=company_id,
                    user_id=user_id,
                    task=task,
                    key_owner_type="byok",
                    key_id=used_key.id,
                    model=result.model,
                    prompt_tokens=result.prompt_tokens,
                    completion_tokens=result.completion_tokens,
                    provider_cost_usd=result.provider_cost_usd,
                    credits_charged=0,
                    cached=False,
                    status="succeeded",
                    latency_ms=result.latency_ms,
                )
                return FallbackOutcome(result=result, key_owner_type="byok", key_id=used_key.id, credits_charged=0)

    # Stop here if user has BYOK keys configured and explicitly disabled falling back to platform credits.
    if byok_keys and not wallet.allow_platform_fallback_after_byok:
        await _log_usage(
            organization_id=organization_id,
            company_id=company_id,
            user_id=user_id,
            task=task,
            key_owner_type="byok",
            key_id=None,
            model="",
            prompt_tokens=0,
            completion_tokens=0,
            provider_cost_usd=0.0,
            credits_charged=0,
            cached=False,
            status="all_exhausted",
            latency_ms=0,
        )
        raise AllKeysExhaustedError(
            402,
            _format_exhausted_message(failures, wallet_empty=False, has_byok=True),
            failures,
        )

    # 2. Platform fallback loop (requires configured platform keys or .env bootstrap key).
    platform_keys = list(
        (
            await session.execute(
                select(AIAPIKey)
                .where(AIAPIKey.owner_type == "platform", AIAPIKey.is_enabled.is_(True))
                .order_by(AIAPIKey.priority.asc(), AIAPIKey.created_at.asc())
            )
        ).scalars().all()
    )
    env_key = get_settings().openrouter_api_key.strip()
    if not platform_keys and not env_key:
        raise AllKeysExhaustedError(
            402 if failures else 503,
            _format_exhausted_message(failures, wallet_empty=False, has_byok=bool(byok_keys)),
            failures,
        )

    # 3. Enforce daily org platform-credit cap before reserving.
    credits_today = int(
        (
            await session.execute(
                select(func.coalesce(func.sum(AIUsageLog.credits_charged), 0)).where(
                    AIUsageLog.organization_id == organization_id,
                    AIUsageLog.key_owner_type.in_(["platform", "env"]),
                    AIUsageLog.created_at >= day_start,
                )
            )
        ).scalar_one()
    )
    if credits_today >= cfg.ai_daily_org_credit_limit:
        raise AllKeysExhaustedError(
            429,
            f"Daily AI credit spend cap reached ({cfg.ai_daily_org_credit_limit} credits/day) for safety. Use your own API key or try again tomorrow.",
            failures,
        )

    # 4. Atomic credit reservation before calling platform keys.
    reserve_ref = f"ai-{uuid.uuid4().hex[:16]}"
    reserved = await reserve_credits(
        session,
        organization_id=organization_id,
        user_id=user_id,
        amount=estimated_reserve_credits,
        reference_id=reserve_ref,
        note=f"AI {task}",
    )
    if not reserved:
        raise AllKeysExhaustedError(
            402,
            _format_exhausted_message(failures, wallet_empty=True, has_byok=bool(byok_keys)),
            failures,
        )

    try:
        hit = await _try_pool(
            platform_keys,
            owner_label="platform",
            settings_row=settings_row,
            is_vision=is_vision,
            messages=messages,
            max_tokens=max_tokens,
            failures=failures,
        )
        if hit is not None:
            result, used_key = hit
            actual_credits = credits_for_usage(settings_row, provider_cost_usd=result.provider_cost_usd)
            charged = await settle_reserved_credits(
                session,
                organization_id=organization_id,
                user_id=user_id,
                reserved=estimated_reserve_credits,
                actual=actual_credits,
                reference_id=reserve_ref,
                note=task,
            )
            await _log_usage(
                organization_id=organization_id,
                company_id=company_id,
                user_id=user_id,
                task=task,
                key_owner_type="platform",
                key_id=used_key.id,
                model=result.model,
                prompt_tokens=result.prompt_tokens,
                completion_tokens=result.completion_tokens,
                provider_cost_usd=result.provider_cost_usd,
                credits_charged=charged,
                cached=False,
                status="succeeded",
                latency_ms=result.latency_ms,
            )
            return FallbackOutcome(result=result, key_owner_type="platform", key_id=used_key.id, credits_charged=charged)

        # Optional .env bootstrap key when no DB platform keys are configured.
        if not platform_keys and env_key:
            cfg = get_settings()
            model = (
                settings_row.default_vision_model if is_vision else settings_row.default_text_model
            ).strip()
            try:
                result = await call_chat_completion(
                    base_url=cfg.openrouter_base_url,
                    api_key=env_key,
                    model=model,
                    provider="openrouter",
                    messages=messages,
                    max_tokens=max_tokens,
                    json_mode=True,
                    data_collection_policy=settings_row.data_collection_policy,
                )
                actual_credits = credits_for_usage(settings_row, provider_cost_usd=result.provider_cost_usd)
                charged = await settle_reserved_credits(
                    session,
                    organization_id=organization_id,
                    user_id=user_id,
                    reserved=estimated_reserve_credits,
                    actual=actual_credits,
                    reference_id=reserve_ref,
                    note=task,
                )
                await _log_usage(
                    organization_id=organization_id,
                    company_id=company_id,
                    user_id=user_id,
                    task=task,
                    key_owner_type="env",
                    key_id=None,
                    model=result.model,
                    prompt_tokens=result.prompt_tokens,
                    completion_tokens=result.completion_tokens,
                    provider_cost_usd=result.provider_cost_usd,
                    credits_charged=charged,
                    cached=False,
                    status="succeeded",
                    latency_ms=result.latency_ms,
                )
                return FallbackOutcome(result=result, key_owner_type="env", key_id=None, credits_charged=charged)
            except AIProviderError as exc:
                failures.append(AttemptFailure("platform", "ENV Default Key", exc.kind, exc.message))

        # Everything failed -> refund 100% of reserve!
        await refund_reservation(
            session,
            organization_id=organization_id,
            user_id=user_id,
            reserved=estimated_reserve_credits,
            reference_id=reserve_ref,
            note=f"Refund: all AI keys failed ({task})",
        )
        await _log_usage(
            organization_id=organization_id,
            company_id=company_id,
            user_id=user_id,
            task=task,
            key_owner_type="platform",
            key_id=None,
            model="",
            prompt_tokens=0,
            completion_tokens=0,
            provider_cost_usd=0.0,
            credits_charged=0,
            cached=False,
            status="all_exhausted",
            latency_ms=0,
        )
        raise AllKeysExhaustedError(
            402
            if any(f.status == "exhausted" for f in failures)
            else 502
            if any(f.status == "bad_output" for f in failures)
            else 503,
            _format_exhausted_message(failures, wallet_empty=False, has_byok=bool(byok_keys)),
            failures,
        )
    except AllKeysExhaustedError:
        raise
    except Exception:
        await refund_reservation(
            session,
            organization_id=organization_id,
            user_id=user_id,
            reserved=estimated_reserve_credits,
            reference_id=reserve_ref,
            note=f"Refund: unexpected AI error ({task})",
        )
        raise
