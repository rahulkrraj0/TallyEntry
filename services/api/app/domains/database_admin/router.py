"""Platform-admin-only PostgreSQL backup and isolated restore endpoints."""

import os
import re
import subprocess
import tempfile
import uuid
from pathlib import Path
from urllib.parse import unquote

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.domains.auth.models import User
from app.domains.billing.router import require_platform_admin

admin_router = APIRouter(prefix="/billing/admin/database", tags=["Platform database administration"])

MAX_RESTORE_BYTES = 512 * 1024 * 1024
COMMAND_TIMEOUT_SECONDS = 900
RESTORE_DATABASE_PREFIX = "tallyentry_restore_"
_DATABASE_NAME = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
_DOCUMENT_TABLE_DATA_ENTRY = re.compile(r"\bTABLE\s+DATA\s+\S+\s+documents(?:\s|$)", re.IGNORECASE)


class RestoreResult(BaseModel):
    database_name: str
    message: str


def _postgres_url():
    url = make_url(get_settings().database_url)
    if url.drivername.split("+", 1)[0] != "postgresql":
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Database backup and restore are available only when the server uses PostgreSQL.",
        )
    return url


def _postgres_environment(database: str) -> dict[str, str]:
    url = _postgres_url()
    environment = os.environ.copy()
    for key in ("PGHOST", "PGPORT", "PGUSER", "PGPASSWORD", "PGDATABASE", "PGSSLMODE"):
        environment.pop(key, None)
    if url.host:
        environment["PGHOST"] = url.host
    if url.port:
        environment["PGPORT"] = str(url.port)
    if url.username:
        environment["PGUSER"] = unquote(url.username)
    if url.password is not None:
        environment["PGPASSWORD"] = unquote(url.password)
    environment["PGDATABASE"] = database
    sslmode = url.query.get("sslmode")
    if isinstance(sslmode, str):
        environment["PGSSLMODE"] = sslmode
    return environment


def _run_postgres_tool(arguments: list[str], database: str) -> str:
    try:
        completed = subprocess.run(
            arguments,
            check=False,
            capture_output=True,
            text=True,
            timeout=COMMAND_TIMEOUT_SECONDS,
            env=_postgres_environment(database),
        )
    except FileNotFoundError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "PostgreSQL backup tools are unavailable on this server.",
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(
            status.HTTP_504_GATEWAY_TIMEOUT,
            "The PostgreSQL operation exceeded its time limit.",
        ) from exc

    if completed.returncode != 0:
        detail = (completed.stderr or "PostgreSQL operation failed.").strip()[-1500:]
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail)
    return completed.stdout


def _new_dump_path() -> Path:
    fd, path = tempfile.mkstemp(prefix="tallyentry-admin-backup-", suffix=".dump")
    os.close(fd)
    return Path(path)


def _check_archive(path: Path) -> None:
    listing = _run_postgres_tool(["pg_restore", "--list", str(path)], "postgres")
    if _DOCUMENT_TABLE_DATA_ENTRY.search(listing):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "This backup contains document records. For safety, it cannot be restored here.",
        )


async def _write_upload(file: UploadFile, destination: Path) -> None:
    size = 0
    try:
        with destination.open("wb") as output:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_RESTORE_BYTES:
                    raise HTTPException(
                        status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        "Restore archives must be 512 MB or smaller.",
                    )
                output.write(chunk)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    finally:
        await file.close()

    if size == 0:
        destination.unlink(missing_ok=True)
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The restore archive is empty.")


async def _create_restore_database(database_name: str) -> None:
    url = _postgres_url().set(database="postgres")
    engine = create_async_engine(url, poolclass=NullPool, connect_args={"timeout": 10})
    try:
        async with engine.connect() as raw_connection:
            connection = await raw_connection.execution_options(isolation_level="AUTOCOMMIT")
            exists = await connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": database_name},
            )
            if exists.scalar_one_or_none() is not None:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    f"Database '{database_name}' already exists. Choose a new restore database name.",
                )
            await connection.exec_driver_sql(f'CREATE DATABASE "{database_name}"')
    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "The database server could not create a separate restore database. Check that the configured database role has CREATEDB permission.",
        ) from exc
    finally:
        await engine.dispose()


@admin_router.get("/backup")
async def download_database_backup(
    _: User = Depends(require_platform_admin),
):
    url = _postgres_url()
    path = _new_dump_path()
    try:
        await run_in_threadpool(
            _run_postgres_tool,
            [
                "pg_dump",
                "--format=custom",
                "--no-owner",
                "--no-acl",
                "--exclude-table-data=public.documents",
                "--file",
                str(path),
            ],
            url.database or "postgres",
        )
        await run_in_threadpool(_check_archive, path)
    except BaseException:
        path.unlink(missing_ok=True)
        raise

    filename = f"tallyentry-backup-{uuid.uuid4().hex[:12]}.dump"
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=filename,
        background=BackgroundTask(path.unlink, missing_ok=True),
    )


@admin_router.post("/restore", response_model=RestoreResult)
async def restore_database_backup(
    file: UploadFile = File(...),
    database_name: str = Form(..., min_length=1, max_length=63),
    _: User = Depends(require_platform_admin),
):
    if (
        not _DATABASE_NAME.fullmatch(database_name)
        or not database_name.startswith(RESTORE_DATABASE_PREFIX)
    ):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"Choose a new database name starting with '{RESTORE_DATABASE_PREFIX}' using lowercase letters, numbers, and underscores.",
        )

    path = _new_dump_path()
    try:
        await _write_upload(file, path)
        await run_in_threadpool(_check_archive, path)
        await _create_restore_database(database_name)
        await run_in_threadpool(
            _run_postgres_tool,
            [
                "pg_restore",
                "--no-owner",
                "--no-acl",
                "--exit-on-error",
                "--dbname",
                database_name,
                str(path),
            ],
            database_name,
        )
    finally:
        path.unlink(missing_ok=True)

    return RestoreResult(
        database_name=database_name,
        message=(
            "Restore completed in a new database. The active database was not changed. "
            "Document records and uploaded files are not included."
        ),
    )
