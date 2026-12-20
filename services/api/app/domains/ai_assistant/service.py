"""Orchestration for AI key pools, wallet/recharges, caching, auto-template mapping, handwritten OCR, and draft extraction."""

from __future__ import annotations

import base64
import mimetypes
import uuid
from datetime import date as dt_date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.dependencies import CompanyContext, _check_active_subscription
from app.core.security import CurrentUser
from app.domains.ai_assistant import preprocess, prompts, schemas as s
from app.domains.ai_assistant.client import AIProviderError, call_chat_completion, extract_first_json_object
from app.domains.ai_assistant.crypto import decrypt_api_key, encrypt_api_key, mask_api_key
from app.domains.ai_assistant.fallback import AllKeysExhaustedError, execute_with_fallback
from app.domains.ai_assistant.models import (
    AIAPIKey,
    AICache,
    AIRechargePack,
    AIRechargeRequest,
    AISettings,
    AIUsageLog,
    AIWallet,
    AIWalletTransaction,
)
from app.domains.ai_assistant.security import sanitize_untrusted_text, scrub_secrets, validate_base_url
from app.domains.ai_assistant.wallet import (
    claim_free_starter_credits,
    credit_wallet,
    ensure_default_packs,
    ensure_settings,
    ensure_wallet,
)
from app.domains.auth.models import Organization
from app.domains.billing.models import PlatformAdminAudit
from app.domains.documents import parsers, service as documents_service
from app.domains.import_templates import (
    BANK_FIELDS,
    INVOICE_FIELDS,
    PDF_INVOICE_FIELDS,
    ImportTemplate,
    TemplateCreate,
    _normalized_mapping,
    inspect_bytes,
    validate_mapping,
)

_ESTIMATE_TEMPLATE_CREDITS = 30
_ESTIMATE_OCR_CREDITS_PER_PAGE = 60
_ESTIMATE_DRAFT_CREDITS = 50
_ALLOWED_VOUCHER_TYPES = {
    "purchase": "Purchase",
    "sales": "Sales",
    "payment": "Payment",
    "receipt": "Receipt",
    "journal": "Journal",
    "contra": "Contra",
    "credit note": "Credit Note",
    "debit note": "Debit Note",
}
_GSTIN_STRICT_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
_MAX_DRAFT_AMOUNT = Decimal("1000000000000.00")
_MAX_OCR_PAGE_CHARS = 50_000


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _key_out(row: AIAPIKey) -> s.AIKeyOut:
    return s.AIKeyOut.model_validate(row)


# ===================================================================== cache helpers


async def _cache_get(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    cache_key: str,
    task: str,
) -> AICache | None:
    return (
        await session.execute(
            select(AICache).where(
                AICache.organization_id == organization_id,
                AICache.cache_key == cache_key,
                AICache.task == task,
                AICache.prompt_version == prompts.PROMPT_VERSION,
            )
        )
    ).scalar_one_or_none()


async def _cache_set(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    cache_key: str,
    task: str,
    model: str,
    response_json: dict[str, Any],
) -> None:
    existing = await _cache_get(session, organization_id=organization_id, cache_key=cache_key, task=task)
    if existing is not None:
        existing.model = model
        existing.response_json = response_json
        await session.commit()
        return
    session.add(
        AICache(
            organization_id=organization_id,
            cache_key=cache_key,
            task=task,
            prompt_version=prompts.PROMPT_VERSION,
            model=model,
            response_json=response_json,
        )
    )
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()


async def _record_cache_hit_log(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    company_id: uuid.UUID | None,
    user_id: str | None,
    task: str,
    model: str,
) -> None:
    session.add(
        AIUsageLog(
            organization_id=organization_id,
            company_id=company_id,
            user_id=user_id,
            task=task,
            key_owner_type="cache",
            key_id=None,
            model=model,
            prompt_tokens=0,
            completion_tokens=0,
            provider_cost_usd=0.0,
            credits_charged=0,
            cached=True,
            status="succeeded",
            latency_ms=0,
        )
    )
    await session.commit()


# ===================================================================== key management


async def list_keys(
    session: AsyncSession,
    *,
    owner_type: str,
    organization_id: uuid.UUID | None = None,
) -> list[s.AIKeyOut]:
    query = select(AIAPIKey).where(AIAPIKey.owner_type == owner_type)
    if owner_type == "organization":
        query = query.where(AIAPIKey.organization_id == organization_id)
    rows = (await session.execute(query.order_by(AIAPIKey.priority.asc(), AIAPIKey.created_at.asc()))).scalars().all()
    return [_key_out(r) for r in rows]


async def create_key(
    session: AsyncSession,
    *,
    owner_type: str,
    organization_id: uuid.UUID | None,
    actor_user_id: str,
    body: s.AIKeyCreate,
    has_active_subscription: bool = True,
) -> s.AIKeyOut:
    settings_row = await ensure_settings(session)
    if owner_type == "organization":
        if settings_row.byok_requires_active_subscription and not has_active_subscription:
            raise HTTPException(
                status.HTTP_402_PAYMENT_REQUIRED,
                "An active subscription is required to add your own API keys.",
            )
        count = (
            await session.execute(
                select(func.count(AIAPIKey.id)).where(
                    AIAPIKey.owner_type == "organization",
                    AIAPIKey.organization_id == organization_id,
                )
            )
        ).scalar_one()
        if count >= int(settings_row.max_user_keys):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                f"You can configure at most {settings_row.max_user_keys} fallback API keys.",
            )

    try:
        base_url = validate_base_url(body.base_url, provider=body.provider)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc

    next_prio_q = select(func.coalesce(func.max(AIAPIKey.priority), 0)).where(AIAPIKey.owner_type == owner_type)
    if owner_type == "organization":
        next_prio_q = next_prio_q.where(AIAPIKey.organization_id == organization_id)
    next_priority = int((await session.execute(next_prio_q)).scalar_one()) + 1

    secret = body.api_key.strip()
    row = AIAPIKey(
        owner_type=owner_type,
        organization_id=organization_id if owner_type == "organization" else None,
        created_by=actor_user_id,
        label=body.label.strip(),
        provider=body.provider,
        base_url=base_url,
        api_key_encrypted=encrypt_api_key(secret),
        key_hint=mask_api_key(secret),
        text_model=body.text_model.strip(),
        vision_model=body.vision_model.strip(),
        priority=next_priority,
        is_enabled=body.is_enabled,
        status="active",
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return _key_out(row)


async def _get_owned_key(
    session: AsyncSession,
    *,
    key_id: uuid.UUID,
    owner_type: str,
    organization_id: uuid.UUID | None,
) -> AIAPIKey:
    row = await session.get(AIAPIKey, key_id)
    if row is None or row.owner_type != owner_type:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "API key not found")
    if owner_type == "organization" and row.organization_id != organization_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "API key not found")
    return row


async def update_key(
    session: AsyncSession,
    *,
    key_id: uuid.UUID,
    owner_type: str,
    organization_id: uuid.UUID | None,
    body: s.AIKeyUpdate,
) -> s.AIKeyOut:
    row = await _get_owned_key(session, key_id=key_id, owner_type=owner_type, organization_id=organization_id)
    if body.label is not None:
        row.label = body.label.strip()
    if body.base_url is not None:
        try:
            row.base_url = validate_base_url(body.base_url, provider=row.provider)
        except ValueError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    if body.api_key is not None:
        secret = body.api_key.strip()
        row.api_key_encrypted = encrypt_api_key(secret)
        row.key_hint = mask_api_key(secret)
        row.status = "active"
        row.cooldown_until = None
        row.last_error_code = None
        row.last_error_message = None
    if body.text_model is not None:
        row.text_model = body.text_model.strip()
    if body.vision_model is not None:
        row.vision_model = body.vision_model.strip()
    if body.is_enabled is not None:
        row.is_enabled = body.is_enabled
    row.updated_at = _utcnow()
    await session.commit()
    await session.refresh(row)
    return _key_out(row)


async def delete_key(
    session: AsyncSession,
    *,
    key_id: uuid.UUID,
    owner_type: str,
    organization_id: uuid.UUID | None,
) -> None:
    row = await _get_owned_key(session, key_id=key_id, owner_type=owner_type, organization_id=organization_id)
    await session.delete(row)
    await session.commit()


async def reorder_keys(
    session: AsyncSession,
    *,
    owner_type: str,
    organization_id: uuid.UUID | None,
    key_ids: list[uuid.UUID],
) -> list[s.AIKeyOut]:
    query = select(AIAPIKey).where(AIAPIKey.owner_type == owner_type)
    if owner_type == "organization":
        query = query.where(AIAPIKey.organization_id == organization_id)
    rows = {r.id: r for r in (await session.execute(query)).scalars().all()}
    if any(kid not in rows for kid in key_ids):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "One or more API keys were not found.")
    prio = 1
    seen = set()
    for kid in key_ids:
        if kid in seen:
            continue
        seen.add(kid)
        rows[kid].priority = prio
        prio += 1
    for kid, row in rows.items():
        if kid not in seen:
            row.priority = prio
            prio += 1
    await session.commit()
    return await list_keys(session, owner_type=owner_type, organization_id=organization_id)


async def reset_key_status(
    session: AsyncSession,
    *,
    key_id: uuid.UUID,
    owner_type: str,
    organization_id: uuid.UUID | None,
) -> s.AIKeyOut:
    row = await _get_owned_key(session, key_id=key_id, owner_type=owner_type, organization_id=organization_id)
    row.status = "active"
    row.cooldown_until = None
    row.last_error_code = None
    row.last_error_message = None
    row.updated_at = _utcnow()
    await session.commit()
    await session.refresh(row)
    return _key_out(row)


async def test_key(
    session: AsyncSession,
    *,
    key_id: uuid.UUID,
    owner_type: str,
    organization_id: uuid.UUID | None,
) -> s.AIKeyTestOut:
    row = await _get_owned_key(session, key_id=key_id, owner_type=owner_type, organization_id=organization_id)
    settings_row = await ensure_settings(session)
    secret = decrypt_api_key(row.api_key_encrypted)
    if not secret:
        row.status = "invalid"
        row.last_error_message = "Stored key could not be decrypted. Please re-enter it."
        await session.commit()
        await session.refresh(row)
        return s.AIKeyTestOut(ok=False, status="invalid", message=row.last_error_message, latency_ms=0, key=_key_out(row))

    model = (row.text_model or settings_row.default_text_model).strip()
    try:
        res = await call_chat_completion(
            base_url=row.base_url,
            api_key=secret,
            model=model,
            provider=row.provider,
            messages=[{"role": "user", "content": 'Reply with JSON: {"ok":true}'}],
            max_tokens=256,
            temperature=0.0,
            json_mode=True,
            data_collection_policy=settings_row.data_collection_policy,
            timeout_seconds=15,
        )
        row.status = "active"
        row.cooldown_until = None
        row.last_error_code = None
        row.last_error_message = None
        row.last_used_at = _utcnow()
        await session.commit()
        await session.refresh(row)
        return s.AIKeyTestOut(ok=True, status="active", message=f"Connected ({res.model})", latency_ms=res.latency_ms, key=_key_out(row))
    except AIProviderError as exc:
        if exc.kind == "exhausted":
            row.status = "exhausted"
        elif exc.kind == "invalid":
            row.status = "invalid"
        elif exc.kind in {"rate_limited", "transient"}:
            row.status = "rate_limited"
        # bad_output (e.g. wrong model ID or data-collection policy 404) leaves key status active
        row.last_error_code = str(exc.status_code or exc.kind)[:32]
        row.last_error_message = exc.message
        await session.commit()
        await session.refresh(row)
        return s.AIKeyTestOut(ok=False, status=row.status, message=exc.message, latency_ms=0, key=_key_out(row))


# ===================================================================== wallet & recharges


async def get_wallet_out(session: AsyncSession, organization_id: uuid.UUID) -> s.AIWalletOut:
    settings_row = await ensure_settings(session)
    wallet = await ensure_wallet(session, organization_id)
    has_sub = await _check_active_subscription(session, organization_id)
    platform_db_count = (
        await session.execute(
            select(func.count(AIAPIKey.id)).where(
                AIAPIKey.owner_type == "platform",
                AIAPIKey.is_enabled.is_(True),
                AIAPIKey.status != "invalid",
            )
        )
    ).scalar_one()
    platform_available = bool(platform_db_count) or bool(get_settings().openrouter_api_key.strip())
    await session.commit()
    cpi = max(1, int(settings_row.credits_per_inr))
    balance = int(wallet.balance_credits)
    return s.AIWalletOut(
        organization_id=organization_id,
        balance_credits=balance,
        balance_inr=round(balance / cpi, 2),
        credits_per_inr=cpi,
        free_grant_claimed=bool(wallet.free_grant_claimed),
        free_starter_credits=int(settings_row.free_starter_credits),
        allow_platform_fallback_after_byok=bool(wallet.allow_platform_fallback_after_byok),
        lifetime_recharged_credits=int(wallet.lifetime_recharged_credits),
        lifetime_used_credits=int(wallet.lifetime_used_credits),
        low_balance_threshold=int(wallet.low_balance_threshold),
        is_low_balance=balance <= int(wallet.low_balance_threshold),
        upi_id=settings_row.upi_id,
        byok_requires_active_subscription=bool(settings_row.byok_requires_active_subscription),
        has_active_subscription=has_sub,
        max_user_keys=int(settings_row.max_user_keys),
        platform_available=platform_available,
        default_text_model=settings_row.default_text_model,
        default_vision_model=settings_row.default_vision_model,
    )


async def update_wallet_preferences(
    session: AsyncSession, organization_id: uuid.UUID, body: s.AIWalletPreferencesUpdate
) -> s.AIWalletOut:
    wallet = await ensure_wallet(session, organization_id)
    if body.allow_platform_fallback_after_byok is not None:
        wallet.allow_platform_fallback_after_byok = body.allow_platform_fallback_after_byok
    if body.low_balance_threshold is not None:
        wallet.low_balance_threshold = body.low_balance_threshold
    wallet.updated_at = _utcnow()
    await session.commit()
    return await get_wallet_out(session, organization_id)


async def submit_recharge(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    user_id: str,
    body: s.AIRechargeSubmit,
) -> s.AIRechargeOut:
    pack = await session.get(AIRechargePack, body.pack_id)
    if pack is None or not pack.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Selected recharge pack is not available.")
    ref = body.payment_reference.strip().upper()
    row = AIRechargeRequest(
        organization_id=organization_id,
        requested_by_user_id=user_id,
        pack_id=pack.id,
        pack_name=pack.name,
        amount_paise=int(pack.amount_paise),
        credits_to_add=int(pack.credits) + int(pack.bonus_credits),
        payment_reference=ref,
        status="pending",
    )
    session.add(row)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "You already have a pending recharge request or this UTR payment reference was already submitted.",
        ) from exc
    await session.refresh(row)
    org = await session.get(Organization, organization_id)
    return s.AIRechargeOut(
        id=row.id,
        organization_id=row.organization_id,
        organization_name=org.name if org else None,
        requested_by_user_id=row.requested_by_user_id,
        pack_id=row.pack_id,
        pack_name=row.pack_name,
        amount_paise=row.amount_paise,
        credits_to_add=row.credits_to_add,
        payment_reference=row.payment_reference,
        status=row.status,
        submitted_at=row.submitted_at,
        decided_at=row.decided_at,
        decision_note=row.decision_note,
    )


async def decide_recharge(
    session: AsyncSession,
    *,
    recharge_id: uuid.UUID,
    admin: CurrentUser,
    body: s.AIRechargeDecision,
) -> s.AIRechargeOut:
    row = await session.get(AIRechargeRequest, recharge_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recharge request not found.")
    if row.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, f"This recharge request is already {row.status}.")
    now = _utcnow()
    new_status = "approved" if body.action == "approve" else "rejected"
    note = (body.note or "").strip()[:500] or None

    res = await session.execute(
        update(AIRechargeRequest)
        .where(AIRechargeRequest.id == recharge_id, AIRechargeRequest.status == "pending")
        .values(
            status=new_status,
            decided_at=now,
            decided_by_user_id=str(admin.id),
            decision_note=note,
        )
    )
    if not res.rowcount:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "This recharge request was already processed.")

    if new_status == "approved":
        await credit_wallet(
            session,
            organization_id=row.organization_id,
            user_id=str(admin.id),
            tx_type="recharge",
            credits_delta=int(row.credits_to_add),
            reference_id=row.payment_reference,
            note=f"Approved {row.pack_name} (₹{row.amount_paise / 100:.2f})",
            is_recharge=True,
        )
    session.add(
        PlatformAdminAudit(
            actor_user_id=uuid.UUID(str(admin.id)),
            organization_id=row.organization_id,
            action=f"ai_recharge_{new_status}",
            reason=(note or f"{row.pack_name} ref={row.payment_reference}")[:500],
        )
    )
    await session.commit()
    await session.refresh(row)
    org = await session.get(Organization, row.organization_id)
    return s.AIRechargeOut(
        id=row.id,
        organization_id=row.organization_id,
        organization_name=org.name if org else None,
        requested_by_user_id=row.requested_by_user_id,
        pack_id=row.pack_id,
        pack_name=row.pack_name,
        amount_paise=row.amount_paise,
        credits_to_add=row.credits_to_add,
        payment_reference=row.payment_reference,
        status=row.status,
        submitted_at=row.submitted_at,
        decided_at=row.decided_at,
        decision_note=row.decision_note,
    )


async def adjust_wallet_admin(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    admin: CurrentUser,
    body: s.AIWalletAdjust,
) -> s.AIWalletOut:
    org = await session.get(Organization, organization_id)
    if org is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Organization not found.")
    try:
        await credit_wallet(
            session,
            organization_id=organization_id,
            user_id=str(admin.id),
            tx_type="admin_adjustment",
            credits_delta=body.credits_delta,
            reference_id=None,
            note=body.reason.strip(),
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    session.add(
        PlatformAdminAudit(
            actor_user_id=uuid.UUID(str(admin.id)),
            organization_id=organization_id,
            action="ai_wallet_adjust",
            reason=f"{body.credits_delta:+d} credits: {body.reason.strip()}"[:500],
        )
    )
    await session.commit()
    return await get_wallet_out(session, organization_id)


# ===================================================================== AI features


def _clean_template_mapping(
    raw_json: dict[str, Any],
    *,
    kind: str,
    file_format: str,
    columns: list[str],
    text_lines: list[str],
) -> tuple[str, dict[str, str], list[str]]:
    raw_mapping = raw_json.get("mapping") if isinstance(raw_json.get("mapping"), dict) else raw_json
    suggested_name = scrub_secrets(sanitize_untrusted_text(str(raw_json.get("name") or "").strip(), max_len=100)) or "AI Suggested Format"
    allowed = BANK_FIELDS if kind == "bank_statement" else (PDF_INVOICE_FIELDS if file_format == "pdf" else INVOICE_FIELDS)
    col_lookup = {c.strip().casefold(): c for c in columns if c.strip()}
    mapping: dict[str, str] = {}
    warnings: list[str] = []
    used_cols: set[str] = set()

    for key, val in (raw_mapping or {}).items():
        if key == "name" and raw_mapping is raw_json:
            continue
        if key not in allowed:
            warnings.append(f"Ignored unsupported field '{sanitize_untrusted_text(str(key), max_len=40)}'.")
            continue
        if not isinstance(val, str) or not val.strip():
            continue
        cleaned = scrub_secrets(sanitize_untrusted_text(val.strip(), max_len=160))
        if not cleaned or "[REDACTED_SECRET]" in cleaned:
            warnings.append(f"Skipped unsafe value for field '{key}'.")
            continue
        if file_format == "spreadsheet":
            exact = cleaned if cleaned in columns else col_lookup.get(cleaned.casefold())
            if not exact:
                warnings.append(f"Skipped unmatched column '{cleaned}' for '{key}'.")
                continue
            norm = exact.strip().casefold()
            if norm in used_cols:
                warnings.append(f"Skipped duplicate column '{exact}' for '{key}'.")
                continue
            used_cols.add(norm)
            mapping[key] = exact
        else:
            mapping[key] = cleaned
    if not mapping:
        raise ValueError("AI returned no valid template fields.")
    # Validate with existing import_templates rule checker
    validate_mapping(TemplateCreate(name=suggested_name, kind=kind, file_format=file_format, mapping=mapping))  # type: ignore[arg-type]
    if file_format == "pdf" and text_lines:
        for k, v in mapping.items():
            if not v.startswith("=") and not v.lower().startswith("@after:"):
                norm_v = v.rstrip(":#- ").casefold()
                if norm_v and not any(norm_v in line.casefold() for line in text_lines):
                    warnings.append(f"Label '{v}' ({k}) was not literally matched in sampled PDF lines; verify before saving.")
    return suggested_name, mapping, warnings


def _dry_run_template_on_document(
    *,
    file_path_obj: Path,
    filename: str,
    sha256: str,
    kind: str,
    file_format: str,
    mapping: dict[str, str],
    ocr_pages: list[str] | None = None,
) -> tuple[bool, list[str]]:
    try:
        if kind == "invoice":
            if ocr_pages:
                parsed = parsers.parse_invoice_pdf_template_pages(ocr_pages, mapping, sha256[:8], None)
            elif file_format == "pdf":
                parsed = parsers.parse_invoice_pdf_template(file_path_obj.read_bytes(), mapping, sha256[:8], None)
            else:
                parsed = parsers.parse_sheet(file_path_obj.read_bytes(), filename, None, sha256[:8], None, column_mapping=mapping)
            if not parsed.vouchers:
                return False, ["Dry-run produced 0 vouchers."]
            errs = [err for v in parsed.vouchers for err in v.errors][:5]
            return len(errs) == 0, errs
        # Bank statement dry-run uses tabular/pdf helpers when possible
        from app.domains.bank_imports import tabular

        if file_format == "spreadsheet":
            res = tabular.parse_statement(file_path_obj, mapping)
        else:
            res = tabular.parse_pdf_statement(file_path_obj, mapping)
        return bool(res.get("transactions")), [] if res.get("transactions") else ["Dry-run found 0 transactions."]
    except Exception as exc:
        return False, [str(exc)[:240]]


async def _auto_save_template(
    ctx: CompanyContext,
    *,
    kind: str,
    file_format: str,
    suggested_name: str,
    mapping: dict[str, str],
) -> tuple[uuid.UUID | None, str | None, bool]:
    """Save a valid AI-generated mapping as a reusable ImportTemplate (deduping exact mappings & name collisions)."""
    try:
        existing_rows = (
            await ctx.session.execute(
                select(ImportTemplate).where(
                    ImportTemplate.organization_id == ctx.company.organization_id,
                    ImportTemplate.company_id == ctx.company.id,
                    ImportTemplate.kind == kind,
                )
            )
        ).scalars().all()
        norm_new = _normalized_mapping(mapping)
        existing_names = {row.name.strip().casefold() for row in existing_rows}
        for row in existing_rows:
            if row.file_format == file_format and _normalized_mapping(row.mapping) == norm_new:
                return row.id, row.name, True

        base_name = (suggested_name or "AI Format").strip()[:90]
        candidate = base_name
        suffix = 2
        while candidate.casefold() in existing_names:
            tag = f" ({suffix})"
            candidate = base_name[: 100 - len(tag)].rstrip() + tag
            suffix += 1

        row = ImportTemplate(
            organization_id=ctx.company.organization_id,
            company_id=ctx.company.id,
            created_by=ctx.user.user_id,
            name=candidate,
            kind=kind,
            file_format=file_format,
            mapping={k: v.strip() for k, v in mapping.items() if v.strip()},
        )
        ctx.session.add(row)
        await ctx.session.commit()
        await ctx.session.refresh(row)
        return row.id, row.name, True
    except Exception:
        await ctx.session.rollback()
        return None, None, False


async def suggest_template(
    ctx: CompanyContext,
    body: s.SuggestTemplateRequest,
) -> s.SuggestTemplateOut:
    org_id = ctx.company.organization_id
    columns = list(body.columns)
    sample_rows = list(body.sample_rows)
    text_lines = list(body.text_lines)
    file_format = body.file_format
    doc = None
    ocr_pages: list[str] | None = None

    if body.document_id is not None:
        doc = await documents_service.get_document(ctx, body.document_id)
        maybe_ocr = (doc.import_state or {}).get("_ocr_pages")
        if isinstance(maybe_ocr, list) and maybe_ocr:
            ocr_pages = [p for p in maybe_ocr if isinstance(p, str)]
            file_format = "pdf"
            text_lines = [line for p in ocr_pages for line in p.splitlines() if line.strip()]
        elif not columns and not text_lines:
            inspected = inspect_bytes(documents_service.file_path(doc).read_bytes(), doc.filename)
            file_format = inspected.file_format
            columns = inspected.columns
            sample_rows = inspected.sample_rows
            text_lines = inspected.text_lines

    if file_format == "spreadsheet":
        columns, sample_rows = preprocess.compact_spreadsheet_sample(columns, sample_rows)
        if not columns:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Spreadsheet column headers are required.")
    else:
        text_lines = preprocess.compact_pdf_lines(text_lines)
        if not text_lines:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "PDF text lines are required. Run OCR first for scanned files.")

    cache_key = preprocess.template_cache_key(
        kind=body.kind, file_format=file_format, columns=columns, text_lines=text_lines
    )
    cached = await _cache_get(ctx.session, organization_id=org_id, cache_key=cache_key, task="template_map")
    if cached is not None:
        payload = cached.response_json or {}
        c_name = str(payload.get("suggested_name") or "AI Suggested Format")
        c_mapping = dict(payload.get("mapping") or {})
        c_dry_valid = bool(payload.get("dry_run_valid", True))
        saved_id = saved_name = None
        auto_saved = False
        if c_dry_valid and c_mapping:
            saved_id, saved_name, auto_saved = await _auto_save_template(
                ctx, kind=body.kind, file_format=file_format, suggested_name=c_name, mapping=c_mapping
            )
        await _record_cache_hit_log(
            ctx.session,
            organization_id=org_id,
            company_id=ctx.company.id,
            user_id=ctx.user.user_id,
            task="template_map",
            model=cached.model,
        )
        return s.SuggestTemplateOut(
            suggested_name=saved_name or c_name,
            mapping=c_mapping,
            warnings=list(payload.get("warnings") or []),
            dry_run_valid=c_dry_valid,
            dry_run_errors=list(payload.get("dry_run_errors") or []),
            auto_saved=auto_saved,
            saved_template_id=saved_id,
            saved_template_name=saved_name,
            usage=s.AIUsageSummary(model=cached.model, key_owner_type="cache", cached=True),
        )

    repair_error: str | None = None
    total_prompt = 0
    total_completion = 0
    total_credits = 0
    total_latency = 0
    last_model = ""
    last_owner = "platform"

    for attempt in range(2):
        sys_prompt, user_prompt = prompts.build_template_mapping_prompt(
            kind=body.kind,
            file_format=file_format,
            columns=columns,
            sample_rows=sample_rows,
            text_lines=text_lines,
            repair_error=repair_error,
        )
        try:
            outcome = await execute_with_fallback(
                ctx.session,
                organization_id=org_id,
                company_id=ctx.company.id,
                user_id=ctx.user.user_id,
                has_active_subscription=ctx.has_upload_subscription,
                task="template_map",
                messages=[
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                is_vision=False,
                max_tokens=2048,
                estimated_reserve_credits=_ESTIMATE_TEMPLATE_CREDITS,
            )
        except AllKeysExhaustedError as exc:
            raise HTTPException(exc.status_code, exc.message) from exc

        total_prompt += outcome.result.prompt_tokens
        total_completion += outcome.result.completion_tokens
        total_credits += outcome.credits_charged
        total_latency += outcome.result.latency_ms
        last_model = outcome.result.model
        last_owner = outcome.key_owner_type

        try:
            raw_json = extract_first_json_object(outcome.result.text)
            suggested_name, mapping, warnings = _clean_template_mapping(
                raw_json,
                kind=body.kind,
                file_format=file_format,
                columns=columns,
                text_lines=text_lines,
            )
            dry_valid = True
            dry_errors: list[str] = []
            if doc is not None:
                dry_valid, dry_errors = _dry_run_template_on_document(
                    file_path_obj=documents_service.file_path(doc),
                    filename=doc.filename,
                    sha256=doc.sha256,
                    kind=body.kind,
                    file_format=file_format,
                    mapping=mapping,
                    ocr_pages=ocr_pages,
                )
            cache_payload = {
                "suggested_name": suggested_name,
                "mapping": mapping,
                "warnings": warnings,
                "dry_run_valid": dry_valid,
                "dry_run_errors": dry_errors,
            }
            if dry_valid or attempt == 1:
                await _cache_set(
                    ctx.session,
                    organization_id=org_id,
                    cache_key=cache_key,
                    task="template_map",
                    model=last_model,
                    response_json=cache_payload,
                )
                saved_id = saved_name = None
                auto_saved = False
                if dry_valid:
                    saved_id, saved_name, auto_saved = await _auto_save_template(
                        ctx,
                        kind=body.kind,
                        file_format=file_format,
                        suggested_name=suggested_name,
                        mapping=mapping,
                    )
                return s.SuggestTemplateOut(
                    suggested_name=saved_name or suggested_name,
                    mapping=mapping,
                    warnings=warnings,
                    dry_run_valid=dry_valid,
                    dry_run_errors=dry_errors,
                    auto_saved=auto_saved,
                    saved_template_id=saved_id,
                    saved_template_name=saved_name,
                    usage=s.AIUsageSummary(
                        model=last_model,
                        key_owner_type=last_owner,
                        prompt_tokens=total_prompt,
                        completion_tokens=total_completion,
                        credits_charged=total_credits,
                        cached=False,
                        latency_ms=total_latency,
                    ),
                )
            repair_error = "; ".join(dry_errors)
        except (AIProviderError, HTTPException, ValueError) as exc:
            err_detail = str(getattr(exc, "detail", None) or getattr(exc, "message", None) or exc)
            if attempt == 1:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"AI could not create a valid mapping: {err_detail}") from exc
            repair_error = err_detail

    raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "AI could not create a valid template mapping.")


async def transcribe_handwritten_document(
    ctx: CompanyContext,
    document_id: uuid.UUID,
    body: s.AIOcrRequest,
) -> s.AIOcrOut:
    doc = await documents_service.get_document(ctx, document_id)
    if documents_service._locked(doc.import_state or {}):
        raise HTTPException(status.HTTP_409_CONFLICT, "OCR text cannot be changed while vouchers are being posted.")
    settings_row = await ensure_settings(ctx.session)
    cfg = get_settings()
    org_id = ctx.company.organization_id
    max_pages = min(20, max(1, int(settings_row.max_vision_pages)))

    if body.page_offset >= max_pages:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"At most {max_pages} pages can be read with AI OCR per PDF.",
        )

    image_urls: list[str] = []
    if body.images:
        if body.page_offset + len(body.images) > max_pages:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                f"At most {max_pages} pages can be read with AI OCR per PDF.",
            )
        for img in body.images:
            try:
                normalized_url, _ = preprocess.validate_image_data_url(img, max_bytes=cfg.ai_max_image_bytes)
                image_urls.append(normalized_url)
            except ValueError as exc:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    else:
        ext = Path(doc.filename).suffix.casefold()
        if ext not in {".png", ".jpg", ".jpeg", ".webp"}:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Scanned PDFs must be rendered to compressed page images by the browser before AI OCR.",
            )
        raw = documents_service.file_path(doc).read_bytes()
        if len(raw) > cfg.ai_max_image_bytes:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Image exceeds 1 MB. Open the document in the browser to compress it automatically before AI OCR.",
            )
        mime = mimetypes.guess_type(doc.filename)[0] or "image/jpeg"
        image_urls.append(f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}")

    sys_prompt, user_prompt = prompts.build_handwritten_ocr_prompt()
    pages_out: list[str] = []
    is_handwritten = False
    total_prompt = 0
    total_completion = 0
    total_credits = 0
    total_latency = 0
    last_model = ""
    last_owner = "cache"
    all_cached = True

    for idx, data_url in enumerate(image_urls):
        page_num = body.page_offset + idx + 1
        page_cache_key = preprocess.bytes_sha256(f"ocr-page:{doc.sha256}:{page_num}".encode("utf-8"))
        cached = await _cache_get(ctx.session, organization_id=org_id, cache_key=page_cache_key, task="ocr_handwritten")
        if cached is not None:
            cached_text = str((cached.response_json or {}).get("text") or "").strip()
            if not cached_text:
                cached_pages = list((cached.response_json or {}).get("pages") or [])
                cached_text = str(cached_pages[0]).strip() if cached_pages else ""
            if cached_text:
                if (cached.response_json or {}).get("is_handwritten"):
                    is_handwritten = True
                pages_out.append(cached_text)
                last_model = cached.model
                await _record_cache_hit_log(
                    ctx.session,
                    organization_id=org_id,
                    company_id=ctx.company.id,
                    user_id=ctx.user.user_id,
                    task="ocr_handwritten",
                    model=cached.model,
                )
                continue

        all_cached = False
        try:
            outcome = await execute_with_fallback(
                ctx.session,
                organization_id=org_id,
                company_id=ctx.company.id,
                user_id=ctx.user.user_id,
                has_active_subscription=ctx.has_upload_subscription,
                task="ocr_handwritten",
                messages=[
                    {"role": "system", "content": sys_prompt},
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": user_prompt},
                            {"type": "image_url", "image_url": {"url": data_url}},
                        ],
                    },
                ],
                is_vision=True,
                max_tokens=8192,
                estimated_reserve_credits=_ESTIMATE_OCR_CREDITS_PER_PAGE,
            )
        except AllKeysExhaustedError as exc:
            raise HTTPException(exc.status_code, exc.message) from exc

        total_prompt += outcome.result.prompt_tokens
        total_completion += outcome.result.completion_tokens
        total_credits += outcome.credits_charged
        total_latency += outcome.result.latency_ms
        last_model = outcome.result.model
        last_owner = outcome.key_owner_type

        page_is_hw = False
        try:
            parsed_json = extract_first_json_object(outcome.result.text)
            text = scrub_secrets(
                sanitize_untrusted_text(str(parsed_json.get("text") or "").strip(), max_len=_MAX_OCR_PAGE_CHARS)
            )
            page_is_hw = bool(parsed_json.get("is_handwritten"))
        except AIProviderError:
            text = scrub_secrets(sanitize_untrusted_text(outcome.result.text.strip(), max_len=_MAX_OCR_PAGE_CHARS))
        if not text:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                f"AI OCR could not read any text from page {page_num}.",
            )
        if page_is_hw:
            is_handwritten = True
        pages_out.append(text)
        await _cache_set(
            ctx.session,
            organization_id=org_id,
            cache_key=page_cache_key,
            task="ocr_handwritten",
            model=last_model,
            response_json={"text": text, "pages": [text], "is_handwritten": page_is_hw},
        )

    state = dict(doc.import_state or {})
    if body.append and isinstance(state.get(documents_service.OCR_PAGES_KEY), list):
        merged = list(state[documents_service.OCR_PAGES_KEY])
        # Replace/extend cleanly starting at page_offset so retries never duplicate pages.
        merged = merged[: body.page_offset] + pages_out
        state[documents_service.OCR_PAGES_KEY] = merged
        state["_is_handwritten"] = bool(state.get("_is_handwritten")) or is_handwritten
    else:
        state[documents_service.OCR_PAGES_KEY] = pages_out
        state["_is_handwritten"] = is_handwritten
    state["_ocr_source"] = "openrouter_cache" if all_cached else "openrouter"
    doc.import_state = state
    await ctx.session.commit()

    return s.AIOcrOut(
        document_id=doc.id,
        pages=list(state[documents_service.OCR_PAGES_KEY]),
        is_handwritten=bool(state["_is_handwritten"]),
        usage=s.AIUsageSummary(
            model=last_model,
            key_owner_type="cache" if all_cached else last_owner,
            prompt_tokens=total_prompt,
            completion_tokens=total_completion,
            credits_charged=total_credits,
            cached=all_cached,
            latency_ms=total_latency,
        ),
    )


def _validate_ai_drafts(raw_vouchers: Any) -> list[s.AIDraftVoucher]:
    if not isinstance(raw_vouchers, list) or not raw_vouchers:
        raise ValueError("AI returned no voucher drafts.")
    out: list[s.AIDraftVoucher] = []
    for idx, item in enumerate(raw_vouchers[:100], start=1):
        if not isinstance(item, dict):
            continue
        errors: list[str] = []
        lines: list[s.AIDraftLine] = []
        dr_total = Decimal("0.00")
        cr_total = Decimal("0.00")
        for line in (item.get("lines") or [])[:200]:
            if not isinstance(line, dict):
                continue
            ledger = scrub_secrets(sanitize_untrusted_text(str(line.get("ledger") or "").strip(), max_len=255))
            side = "Dr" if str(line.get("side") or "").strip().lower() in {"dr", "debit"} else "Cr"
            try:
                amt = Decimal(str(line.get("amount") or "0").replace(",", "").strip()).quantize(Decimal("0.01"))
                if not amt.is_finite() or amt <= 0 or amt > _MAX_DRAFT_AMOUNT:
                    raise InvalidOperation()
            except (InvalidOperation, ValueError):
                errors.append(f"Line '{ledger or 'unknown'}' has an invalid amount.")
                continue
            if not ledger:
                errors.append("A voucher line is missing a ledger name.")
            if side == "Dr":
                dr_total += amt
            else:
                cr_total += amt
            lines.append(s.AIDraftLine(ledger=ledger, amount=f"{amt:.2f}", side=side, is_party=bool(line.get("is_party"))))
        if len(item.get("lines") or []) > 200:
            errors.append("A voucher can have at most 200 lines; extra lines were excluded.")
        if len(lines) < 2:
            errors.append("A voucher needs at least two ledger lines.")
        if dr_total != cr_total:
            errors.append(f"Debit {dr_total:.2f} does not equal credit {cr_total:.2f}.")

        raw_vtype = scrub_secrets(sanitize_untrusted_text(str(item.get("voucher_type") or "Purchase").strip(), max_len=64))
        canonical_vtype = _ALLOWED_VOUCHER_TYPES.get(raw_vtype.casefold())
        if canonical_vtype is None:
            canonical_vtype = "Purchase"
            errors.append(f"Unsupported voucher type '{raw_vtype}'; verify before posting.")

        raw_date = sanitize_untrusted_text(str(item.get("date") or "").strip(), max_len=32) or None
        if not raw_date:
            errors.append("Date is missing.")
        else:
            try:
                dt_date.fromisoformat(raw_date)
            except ValueError:
                errors.append(f"Date '{raw_date}' is not a valid YYYY-MM-DD date.")

        gstin = sanitize_untrusted_text(str(item.get("gstin") or "").strip().upper(), max_len=32)
        if gstin and not _GSTIN_STRICT_RE.fullmatch(gstin):
            errors.append(f"GSTIN '{gstin}' format looks invalid; verify before posting.")

        out.append(
            s.AIDraftVoucher(
                index=idx,
                voucher_type=canonical_vtype,
                date=raw_date,
                reference=scrub_secrets(sanitize_untrusted_text(str(item.get("reference") or "").strip(), max_len=255)),
                narration=scrub_secrets(sanitize_untrusted_text(str(item.get("narration") or "").strip(), max_len=1000)),
                party=scrub_secrets(sanitize_untrusted_text(str(item.get("party") or "").strip(), max_len=255)),
                gstin=gstin,
                invoice_total=f"{max(dr_total, cr_total):.2f}",
                lines=lines,
                errors=errors,
            )
        )
    if not out:
        raise ValueError("AI returned no readable voucher drafts.")
    return out


async def extract_document_drafts(
    ctx: CompanyContext,
    document_id: uuid.UUID,
    body: s.AIDraftExtractRequest,
) -> s.AIDraftExtractOut:
    doc = await documents_service.get_document(ctx, document_id)
    if documents_service._locked(doc.import_state or {}):
        raise HTTPException(status.HTTP_409_CONFLICT, "Drafts cannot be extracted while vouchers are being posted.")
    org_id = ctx.company.organization_id
    ocr_pages = (doc.import_state or {}).get(documents_service.OCR_PAGES_KEY)
    source_text = (body.text_override or "").strip()
    if not source_text and isinstance(ocr_pages, list) and ocr_pages:
        source_text = "\n\n".join(str(p) for p in ocr_pages if str(p).strip())
    if not source_text:
        try:
            inspected = inspect_bytes(documents_service.file_path(doc).read_bytes(), doc.filename)
            source_text = "\n".join(inspected.text_lines) if inspected.text_lines else "\n".join(
                " | ".join(r) for r in [inspected.columns, *inspected.sample_rows]
            )
        except Exception as exc:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Run OCR on this file first before extracting voucher drafts with AI.",
            ) from exc

    cache_key = preprocess.bytes_sha256(f"{doc.sha256}:{body.voucher_type or ''}:{source_text[:12000]}".encode("utf-8"))
    cached = await _cache_get(ctx.session, organization_id=org_id, cache_key=cache_key, task="draft_extract")
    if cached is not None:
        vouchers = _validate_ai_drafts(cached.response_json.get("vouchers") or [])
        await _record_cache_hit_log(
            ctx.session,
            organization_id=org_id,
            company_id=ctx.company.id,
            user_id=ctx.user.user_id,
            task="draft_extract",
            model=cached.model,
        )
        return s.AIDraftExtractOut(
            document_id=doc.id,
            vouchers=vouchers,
            warnings=["Loaded from AI cache (0 credits charged). Review every field before posting to Tally."],
            usage=s.AIUsageSummary(model=cached.model, key_owner_type="cache", cached=True),
        )

    sys_prompt, user_prompt = prompts.build_draft_extraction_prompt(
        kind="invoice", text=source_text, voucher_type_hint=body.voucher_type
    )
    try:
        outcome = await execute_with_fallback(
            ctx.session,
            organization_id=org_id,
            company_id=ctx.company.id,
            user_id=ctx.user.user_id,
            has_active_subscription=ctx.has_upload_subscription,
            task="draft_extract",
            messages=[
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_prompt},
            ],
            is_vision=False,
            max_tokens=4096,
            estimated_reserve_credits=_ESTIMATE_DRAFT_CREDITS,
        )
    except AllKeysExhaustedError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc

    try:
        parsed_json = extract_first_json_object(outcome.result.text)
        vouchers = _validate_ai_drafts(parsed_json.get("vouchers") or [])
    except (AIProviderError, ValueError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"AI returned invalid voucher drafts: {exc}") from exc

    await _cache_set(
        ctx.session,
        organization_id=org_id,
        cache_key=cache_key,
        task="draft_extract",
        model=outcome.result.model,
        response_json={"vouchers": [v.model_dump() for v in vouchers]},
    )
    return s.AIDraftExtractOut(
        document_id=doc.id,
        vouchers=vouchers,
        warnings=["AI-extracted draft — verify party name, date, GST amounts, and ledgers before posting to Tally."],
        usage=s.AIUsageSummary(
            model=outcome.result.model,
            key_owner_type=outcome.key_owner_type,
            prompt_tokens=outcome.result.prompt_tokens,
            completion_tokens=outcome.result.completion_tokens,
            credits_charged=outcome.credits_charged,
            cached=False,
            latency_ms=outcome.result.latency_ms,
        ),
    )


async def admin_analytics(session: AsyncSession) -> s.AIAdminAnalyticsOut:
    settings_row = await ensure_settings(session)
    approved_paise = (
        await session.execute(
            select(func.coalesce(func.sum(AIRechargeRequest.amount_paise), 0)).where(AIRechargeRequest.status == "approved")
        )
    ).scalar_one()
    pending_recharges = (
        await session.execute(select(func.count(AIRechargeRequest.id)).where(AIRechargeRequest.status == "pending"))
    ).scalar_one()

    spend_usd = (
        await session.execute(
            select(func.coalesce(func.sum(AIUsageLog.provider_cost_usd), 0.0)).where(
                AIUsageLog.key_owner_type.in_(["platform", "env"])
            )
        )
    ).scalar_one()
    total_calls = (await session.execute(select(func.count(AIUsageLog.id)))).scalar_one()
    cached_calls = (await session.execute(select(func.count(AIUsageLog.id)).where(AIUsageLog.cached.is_(True)))).scalar_one()
    byok_calls = (await session.execute(select(func.count(AIUsageLog.id)).where(AIUsageLog.key_owner_type == "byok"))).scalar_one()
    platform_calls = (
        await session.execute(select(func.count(AIUsageLog.id)).where(AIUsageLog.key_owner_type.in_(["platform", "env"])))
    ).scalar_one()
    failed_calls = (await session.execute(select(func.count(AIUsageLog.id)).where(AIUsageLog.status != "succeeded"))).scalar_one()
    prompt_tokens = (await session.execute(select(func.coalesce(func.sum(AIUsageLog.prompt_tokens), 0)))).scalar_one()
    completion_tokens = (await session.execute(select(func.coalesce(func.sum(AIUsageLog.completion_tokens), 0)))).scalar_one()

    free_credits = (
        await session.execute(
            select(func.coalesce(func.sum(AIWalletTransaction.credits_delta), 0)).where(
                AIWalletTransaction.tx_type == "free_grant"
            )
        )
    ).scalar_one()
    active_keys = (
        await session.execute(
            select(func.count(AIAPIKey.id)).where(
                AIAPIKey.owner_type == "platform", AIAPIKey.is_enabled.is_(True), AIAPIKey.status == "active"
            )
        )
    ).scalar_one()
    exhausted_keys = (
        await session.execute(
            select(func.count(AIAPIKey.id)).where(
                AIAPIKey.owner_type == "platform", AIAPIKey.status.in_(["exhausted", "invalid", "rate_limited"])
            )
        )
    ).scalar_one()

    recent_rows = (
        await session.execute(select(AIUsageLog).order_by(AIUsageLog.created_at.desc()).limit(25))
    ).scalars().all()

    rev_inr = float(approved_paise) / 100.0
    spend_inr = float(spend_usd) * float(settings_row.usd_to_inr_rate)
    free_est_inr = float(free_credits) / max(1, int(settings_row.credits_per_inr)) / max(1.0, float(settings_row.markup_multiplier))
    return s.AIAdminAnalyticsOut(
        recharge_revenue_inr=round(rev_inr, 2),
        openrouter_spend_inr=round(spend_inr, 2),
        openrouter_spend_usd=round(float(spend_usd), 4),
        free_starter_credits_granted=int(free_credits),
        free_starter_estimated_inr=round(free_est_inr, 2),
        net_profit_inr=round(rev_inr - spend_inr, 2),
        total_calls=int(total_calls),
        cached_calls=int(cached_calls),
        byok_calls=int(byok_calls),
        platform_calls=int(platform_calls),
        failed_calls=int(failed_calls),
        total_prompt_tokens=int(prompt_tokens),
        total_completion_tokens=int(completion_tokens),
        pending_recharges=int(pending_recharges),
        active_platform_keys=int(active_keys),
        exhausted_platform_keys=int(exhausted_keys),
        recent_usage=[
            {
                "id": str(r.id),
                "task": r.task,
                "key_owner_type": r.key_owner_type,
                "model": r.model,
                "prompt_tokens": r.prompt_tokens,
                "completion_tokens": r.completion_tokens,
                "provider_cost_usd": round(float(r.provider_cost_usd), 6),
                "credits_charged": int(r.credits_charged),
                "cached": bool(r.cached),
                "status": r.status,
                "latency_ms": int(r.latency_ms),
                "created_at": r.created_at.isoformat(),
            }
            for r in recent_rows
        ],
    )
