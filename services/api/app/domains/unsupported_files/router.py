import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.domains.auth.models import User
from app.domains.billing.router import require_platform_admin
from app.domains.unsupported_files import schemas as s
from app.domains.unsupported_files import service

admin_router = APIRouter(prefix="/admin/unsupported-files", tags=["Platform Admin"])


@admin_router.get("", response_model=list[s.UnsupportedFileOut])
async def list_unsupported_files(
    status_filter: Literal["open", "resolved", "all"] = Query(default="open", alias="status"),
    _: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    return await service.list_files(session, status_filter=status_filter)


@admin_router.get("/{file_id}/download")
async def download_unsupported_file(
    file_id: uuid.UUID,
    _: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    item, path = await service.get_file_for_download(session, file_id)
    return FileResponse(
        path,
        media_type=item.content_type,
        filename=item.filename,
        headers={"X-Content-Type-Options": "nosniff"},
    )


@admin_router.patch("/{file_id}", response_model=s.UnsupportedFileOut)
async def update_unsupported_file_status(
    file_id: uuid.UUID,
    body: s.UnsupportedFileStatusUpdate,
    admin: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    return await service.update_status(session, file_id=file_id, new_status=body.status, admin=admin)


@admin_router.delete("/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_unsupported_file(
    file_id: uuid.UUID,
    _: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    await service.delete_file(session, file_id)
