import logging
import asyncio
from contextlib import asynccontextmanager, suppress
from uuid import UUID

import jwt
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import SQLAlchemyError

from app.api.v1.router import router as api_router
from app.core.config import get_settings
from app.core.database import SessionLocal, create_all
from app.core.security import decode_user_token
from app.domains.audit.models import AuditLog
from app.domains.bank_imports.service import BankImportError
from app.domains.documents.storage import DocumentError
from app.domains.documents.service import cleanup_expired_documents
from app.domains.jobs.service import recover_after_restart
from app.websocket.dispatcher import ActionNotSupported, PayloadNotSupported
from app.websocket.endpoint import router as ws_router

logging.basicConfig(level=logging.INFO)
settings = get_settings()
logger = logging.getLogger(__name__)


async def _document_retention_worker() -> None:
    while True:
        try:
            await cleanup_expired_documents()
        except Exception:
            logger.exception("Uploaded document retention cleanup failed")
        await asyncio.sleep(settings.documents_cleanup_interval_seconds)


@asynccontextmanager
async def lifespan(_: FastAPI):
    if not settings.auto_create_tables and (settings.jwt_secret == "change-me" or len(settings.jwt_secret) < 32):
        raise RuntimeError("Set TALLYENTRY_JWT_SECRET to a random value of at least 32 characters (outside development)")
    if settings.auto_create_tables:
        await create_all()
    await recover_after_restart()
    retention_task = asyncio.create_task(_document_retention_worker(), name="document-retention-cleanup")
    try:
        yield
    finally:
        retention_task.cancel()
        with suppress(asyncio.CancelledError):
            await retention_task


app = FastAPI(
    title="TallyEntry API",
    version="1.0.0",
    description="TallyEntry Accounting Platform",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)

@app.exception_handler(ActionNotSupported)
async def _action_not_supported(_: Request, exc: ActionNotSupported):
    return JSONResponse(status_code=501, content={"detail": str(exc)})


@app.exception_handler(PayloadNotSupported)
async def _payload_not_supported(_: Request, exc: PayloadNotSupported):
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.exception_handler(DocumentError)
async def _document_error(_: Request, exc: DocumentError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


_SENSITIVE_FIELDS = {"api_key", "password", "new_password", "current_password", "pdf_password", "secret", "token", "device_token"}


@app.exception_handler(RequestValidationError)
async def _scrubbed_validation_error(_: Request, exc: RequestValidationError):
    """Never echo back submitted secrets (e.g. short API keys or passwords) in HTTP 422 validation bodies."""
    sanitized = []
    for err in exc.errors():
        copy = dict(err)
        loc_fields = {str(part).lower() for part in copy.get("loc", ())}
        if loc_fields & _SENSITIVE_FIELDS and "input" in copy:
            copy["input"] = "[REDACTED]"
        sanitized.append(copy)
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(sanitized)})


@app.exception_handler(BankImportError)
async def _bank_import_error(_: Request, exc: BankImportError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message, "problems": exc.problems})


app.include_router(api_router, prefix="/api/v1")
app.include_router(ws_router)


@app.middleware("http")
async def record_audit_event(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path.startswith(("/api/v1/ai/", "/api/v1/admin/ai/")):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    is_write = request.method in {"POST", "PATCH", "DELETE"}
    is_document_download = request.method == "GET" and path.endswith("/download")
    if (
        not path.startswith("/api/v1/")
        or path.startswith("/api/v1/auth/")
        or not (is_write or is_document_download)
        or not 200 <= response.status_code < 300
    ):
        return response

    token = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not token:
        token = request.cookies.get("tallyentry_token", "")
    try:
        actor = decode_user_token(token)
        org_id = UUID(actor.organization_id)
        actor_id = UUID(actor.user_id)
    except (jwt.PyJWTError, KeyError, ValueError):
        return response

    route = request.scope.get("route")
    resource = getattr(route, "path", path)
    path_params = request.scope.get("path_params", {})
    company_id = path_params.get("company_id")
    resource_id = next(
        (str(path_params[key]) for key in ("document_id", "connector_id", "user_id", "invite_id", "guid") if path_params.get(key)),
        None,
    )
    try:
        async with SessionLocal() as session:
            session.add(AuditLog(
                organization_id=org_id,
                actor_user_id=actor_id,
                action=request.method,
                resource=resource,
                resource_id=resource_id,
                company_id=UUID(str(company_id)) if company_id else None,
                status_code=response.status_code,
            ))
            await session.commit()
    except SQLAlchemyError:
        logging.getLogger(__name__).exception("Failed to persist an audit event for %s %s", request.method, resource)
    return response


@app.get("/health")
async def health():
    return {"status": "ok"}
