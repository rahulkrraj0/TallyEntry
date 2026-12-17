"""Retain files that failed parsing or extraction so platform administrators can inspect and update parsers."""

from __future__ import annotations

import hashlib
import logging
import mimetypes
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.domains.auth.models import Organization, User
from app.domains.companies.models import TallyCompany
from app.domains.documents.storage import clean_filename
from app.domains.unsupported_files import schemas as s
from app.domains.unsupported_files.models import UnsupportedFile

logger = logging.getLogger("tallyentry.unsupported_files")
_STORAGE_RE = re.compile(r"[0-9a-f]{32}(?:\.[a-z0-9]{1,8})?")


def directory() -> Path:
    d = Path(get_settings().unsupported_files_dir)
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def path_for(storage_name: str) -> Path:
    if not _STORAGE_RE.fullmatch(storage_name):
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Invalid unsupported file path")
    return directory() / storage_name


async def record_from_path(
    *,
    source: str,
    organization_id: uuid.UUID,
    company_id: uuid.UUID | None,
    reported_by: str,
    filename: str,
    source_path: Path,
    error_message: str,
    content_type: str | None = None,
) -> None:
    """Persist a copy of a failed/unsupported upload using an independent DB session."""
    try:
        if not source_path.is_file():
            return
        data = source_path.read_bytes()
        if not data:
            return
        clean_name = clean_filename(filename)
        ext = Path(clean_name).suffix.lower()
        safe_ext = ext if re.fullmatch(r"\.[a-z0-9]{1,8}", ext) else ".bin"
        digest = hashlib.sha256(data).hexdigest()
        resolved_type = (
            (content_type or "").strip()
            or mimetypes.guess_type(clean_name)[0]
            or "application/octet-stream"
        )[:128]
        message = (error_message or "Unsupported file format.").strip()[:2000]
        now = datetime.now(timezone.utc)

        async with SessionLocal() as session:
            existing = (
                await session.execute(
                    select(UnsupportedFile)
                    .where(
                        UnsupportedFile.source == source[:32],
                        UnsupportedFile.sha256 == digest,
                        UnsupportedFile.status == "open",
                    )
                    .order_by(UnsupportedFile.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if existing is not None:
                dest = path_for(existing.storage_name)
                if not dest.exists():
                    dest.write_bytes(data)
                existing.occurrences += 1
                existing.last_seen_at = now
                existing.error_message = message
                existing.filename = clean_name
                if reported_by:
                    existing.reported_by = reported_by[:255]
                await session.commit()
                return

            storage_name = f"{uuid.uuid4().hex}{safe_ext}"
            dest = directory() / storage_name
            dest.write_bytes(data)
            try:
                row = UnsupportedFile(
                    source=source[:32],
                    organization_id=organization_id,
                    company_id=company_id,
                    reported_by=(reported_by or "unknown")[:255],
                    filename=clean_name,
                    content_type=resolved_type,
                    size_bytes=len(data),
                    sha256=digest,
                    storage_name=storage_name,
                    error_message=message,
                    status="open",
                    occurrences=1,
                    created_at=now,
                    last_seen_at=now,
                )
                session.add(row)
                await session.commit()
            except BaseException:
                dest.unlink(missing_ok=True)
                raise
    except Exception:
        logger.exception("Failed to record unsupported file (%s: %s)", source, filename)


async def list_files(
    session: AsyncSession,
    *,
    status_filter: str = "open",
) -> list[s.UnsupportedFileOut]:
    query = (
        select(UnsupportedFile, Organization.name, TallyCompany.name)
        .outerjoin(Organization, Organization.id == UnsupportedFile.organization_id)
        .outerjoin(TallyCompany, TallyCompany.id == UnsupportedFile.company_id)
    )
    if status_filter != "all":
        query = query.where(UnsupportedFile.status == status_filter)
    rows = (
        await session.execute(query.order_by(UnsupportedFile.last_seen_at.desc(), UnsupportedFile.created_at.desc()).limit(500))
    ).all()
    return [
        s.UnsupportedFileOut(
            id=item.id,
            source=item.source,
            organization_id=item.organization_id,
            organization_name=org_name,
            company_id=item.company_id,
            company_name=company_name,
            reported_by=item.reported_by,
            filename=item.filename,
            content_type=item.content_type,
            size_bytes=item.size_bytes,
            sha256=item.sha256,
            error_message=item.error_message,
            status=item.status,
            occurrences=item.occurrences,
            created_at=item.created_at,
            last_seen_at=item.last_seen_at,
            resolved_at=item.resolved_at,
            resolved_by=item.resolved_by,
        )
        for item, org_name, company_name in rows
    ]


async def get_file_for_download(session: AsyncSession, file_id: uuid.UUID) -> tuple[UnsupportedFile, Path]:
    item = await session.get(UnsupportedFile, file_id)
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unsupported file record not found")
    path = path_for(item.storage_name)
    if not path.is_file():
        raise HTTPException(status.HTTP_410_GONE, "The stored unsupported file is no longer on disk")
    return item, path


async def update_status(
    session: AsyncSession,
    *,
    file_id: uuid.UUID,
    new_status: str,
    admin: User,
) -> s.UnsupportedFileOut:
    item = await session.get(UnsupportedFile, file_id)
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unsupported file record not found")
    item.status = new_status
    if new_status == "resolved":
        item.resolved_at = datetime.now(timezone.utc)
        item.resolved_by = admin.email[:64]
    else:
        item.resolved_at = None
        item.resolved_by = None
    await session.commit()
    await session.refresh(item)
    org = await session.get(Organization, item.organization_id)
    company = await session.get(TallyCompany, item.company_id) if item.company_id else None
    return s.UnsupportedFileOut(
        id=item.id,
        source=item.source,
        organization_id=item.organization_id,
        organization_name=org.name if org else None,
        company_id=item.company_id,
        company_name=company.name if company else None,
        reported_by=item.reported_by,
        filename=item.filename,
        content_type=item.content_type,
        size_bytes=item.size_bytes,
        sha256=item.sha256,
        error_message=item.error_message,
        status=item.status,
        occurrences=item.occurrences,
        created_at=item.created_at,
        last_seen_at=item.last_seen_at,
        resolved_at=item.resolved_at,
        resolved_by=item.resolved_by,
    )


async def delete_file(session: AsyncSession, file_id: uuid.UUID) -> None:
    item = await session.get(UnsupportedFile, file_id)
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unsupported file record not found")
    try:
        path_for(item.storage_name).unlink(missing_ok=True)
    except HTTPException:
        pass
    await session.delete(item)
    await session.commit()
