"""Test harness: pydantic-settings shim (upstream) + a real uvicorn/SQLite server and fake Bridge (integration)."""


import sys
import types

try:
    import pydantic_settings  # noqa: F401
except ModuleNotFoundError:
    import os

    from pydantic import BaseModel

    class BaseSettings(BaseModel):
        def __init__(self, **kw):
            for name in type(self).model_fields:
                env = os.environ.get("TALLYENTRY_" + name.upper())
                if env is not None and name not in kw:
                    kw[name] = env
            super().__init__(**kw)

    shim = types.ModuleType("pydantic_settings")
    shim.BaseSettings = BaseSettings
    shim.SettingsConfigDict = lambda **kw: kw
    sys.modules["pydantic_settings"] = shim

"""Integration-test harness: a real uvicorn server + SQLite, driven by httpx and a fake Bridge over a real WebSocket."""

import os
import socket
import tempfile
import threading
import time

_TMP = tempfile.mkdtemp(prefix="tallyentry-tests-")
os.environ.update(
    {
        # Default is a throwaway SQLite file. Set TALLYENTRY_TEST_DATABASE_URL=postgresql+asyncpg://... to run on Postgres.
        "TALLYENTRY_DATABASE_URL": os.environ.get("TALLYENTRY_TEST_DATABASE_URL", f"sqlite+aiosqlite:///{_TMP}/test.db"),
        "TALLYENTRY_AUTO_CREATE_TABLES": "true",
        "TALLYENTRY_COOKIE_SECURE": "false",
        "TALLYENTRY_JWT_SECRET": "test-secret-at-least-32-bytes-long-xxxx",
        "TALLYENTRY_COMMAND_TIMEOUT_SECONDS": "2",
        "TALLYENTRY_WRITE_COMMAND_TIMEOUT_SECONDS": "2",
        "TALLYENTRY_BANK_IMPORT_DIR": f"{_TMP}/uploads",
        "TALLYENTRY_CORS_ORIGINS": '["http://localhost"]',
    }
)

import httpx  # noqa: E402
import jwt  # noqa: E402
import pytest  # noqa: E402
import uvicorn  # noqa: E402

DB_FILE = f"{_TMP}/test.db"


def db_exec(sql: str, **params):
    """Run raw SQL against whichever test database is in use (the app itself is async; tests only need this for setup)."""
    from sqlalchemy import create_engine, text

    url = os.environ["TALLYENTRY_DATABASE_URL"].replace("+aiosqlite", "").replace("+asyncpg", "+psycopg2")
    eng = create_engine(url)
    try:
        with eng.begin() as conn:
            res = conn.execute(text(sql), params)
            return res.fetchall() if res.returns_rows else None
    finally:
        eng.dispose()


@pytest.fixture
def db_exec_function():
    return db_exec


def uid(value: str) -> str:
    """How this database stores a UUID in a raw query: SQLite keeps 32 hex chars, PostgreSQL the dashed form."""
    return value.replace("-", "") if os.environ["TALLYENTRY_DATABASE_URL"].startswith("sqlite") else value


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def server():
    from app.main import app

    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", ws_ping_interval=None)
    srv = uvicorn.Server(config)
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if httpx.get(base + "/health", timeout=0.5).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    else:
        raise RuntimeError("test server did not start")
    yield base
    srv.should_exit = True
    thread.join(timeout=5)


@pytest.fixture()
def api(server):
    """A signed-in client: registers a fresh user + organization (the API has real accounts) and sends the
    session JWT as a Bearer header."""
    import uuid

    from app.domains.auth.ratelimit import register_limiter

    register_limiter.hits.clear()  # many tests register from the same IP
    from app.domains.connectors.router import _limiter
    _limiter.by_key.clear()  # pairing attempts are rate limited per IP; isolate tests
    with httpx.Client(base_url=server + "/api/v1", timeout=15) as c:
        email = f"u{uuid.uuid4().hex[:10]}@example.com"
        r = c.post(
            "/auth/register",
            json={"full_name": "Test User", "organization_name": "Org " + uuid.uuid4().hex[:6],
                  "email": email, "contact_phone": "9876543210", "password": "Valid-Passw0rd"},
        )
        assert r.status_code == 201, r.text
        # Connector administration requires a verified email; there is no mailbox in tests, so verify directly.
        from datetime import datetime, timezone
        db_exec("update users set email_verified_at = :now where email = :e", now=datetime.now(timezone.utc).replace(tzinfo=None), e=email)
        db_exec(
            "update organization_subscriptions set status = 'legacy' where organization_id = :o",
            o=uid(r.json()["organization"]["id"]),
        )
        c.headers["Authorization"] = "Bearer " + c.cookies.get("tallyentry_token")
        c.cookies.clear()
        yield c


@pytest.fixture()
def org_id(api) -> str:
    return api.get("/auth/me").json()["organization"]["id"]


@pytest.fixture()
def ws_url(server) -> str:
    return server.replace("http://", "ws://") + "/ws/connectors"
