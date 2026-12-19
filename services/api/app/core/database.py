from collections.abc import AsyncIterator

from sqlalchemy import JSON, inspect, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import get_settings

_settings = get_settings()

engine = create_async_engine(_settings.database_url, pool_pre_ping=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


# JSONB on PostgreSQL (production); plain JSON elsewhere so the test-suite can run on SQLite.
JsonType = JSON().with_variant(JSONB(), "postgresql")


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


async def create_all() -> None:
    """Dev-only table creation. Import models first so they register on Base."""
    import app.domains.ai_assistant.models  # noqa: F401
    import app.domains.auth.models  # noqa: F401
    import app.domains.billing.models  # noqa: F401
    import app.domains.audit.models  # noqa: F401
    import app.domains.bank_imports.models  # noqa: F401
    import app.domains.companies.models  # noqa: F401
    import app.domains.connectors.models  # noqa: F401
    import app.domains.documents.models  # noqa: F401
    import app.domains.import_templates  # noqa: F401
    import app.domains.jobs.models  # noqa: F401
    import app.domains.unsupported_files.models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_upgrade_company_label)
        await conn.run_sync(_upgrade_company_gst)
        await conn.run_sync(_upgrade_bank_import_voucher_type)
        await conn.run_sync(_upgrade_bank_import_account_number)
        await conn.run_sync(_upgrade_bank_import_template_id)
        await conn.run_sync(_upgrade_import_template_review)
        await conn.run_sync(_upgrade_user_contact_phone)
        await conn.run_sync(_upgrade_user_deleted_at)


def _upgrade_company_label(conn) -> None:
    columns = {column["name"] for column in inspect(conn).get_columns("tally_companies")}
    if "display_name" not in columns:
        conn.execute(text("ALTER TABLE tally_companies ADD COLUMN display_name VARCHAR(255)"))


def _upgrade_company_gst(conn) -> None:
    columns = {column["name"] for column in inspect(conn).get_columns("tally_companies")}
    for name, sql_type in (
        ("gstin", "VARCHAR(15)"),
        ("gst_state", "VARCHAR(100)"),
        ("gst_registration_type", "VARCHAR(32)"),
    ):
        if name not in columns:
            conn.execute(text(f"ALTER TABLE tally_companies ADD COLUMN {name} {sql_type}"))


def _upgrade_bank_import_voucher_type(conn) -> None:
    columns = {column["name"] for column in inspect(conn).get_columns("bank_import_transactions")}
    if "voucher_type" not in columns:
        conn.execute(text("ALTER TABLE bank_import_transactions ADD COLUMN voucher_type VARCHAR(255)"))


def _upgrade_bank_import_account_number(conn) -> None:
    columns = {column["name"] for column in inspect(conn).get_columns("bank_imports")}
    if "bank_account_number" not in columns:
        conn.execute(text("ALTER TABLE bank_imports ADD COLUMN bank_account_number VARCHAR(64)"))


def _upgrade_bank_import_template_id(conn) -> None:
    columns = {column["name"] for column in inspect(conn).get_columns("bank_imports")}
    if "template_id" not in columns:
        column_type = "UUID" if conn.dialect.name == "postgresql" else "CHAR(32)"
        conn.execute(text(f"ALTER TABLE bank_imports ADD COLUMN template_id {column_type}"))


def _upgrade_import_template_review(conn) -> None:
    columns = {column["name"] for column in inspect(conn).get_columns("import_templates")}
    for name, sql_type, default in (
        ("successful_uses", "INTEGER", " NOT NULL DEFAULT 0"),
        ("review_status", "VARCHAR(16)", " NOT NULL DEFAULT 'none'"),
        ("reviewed_at", "TIMESTAMP", ""),
        ("reviewed_by", "VARCHAR(64)", ""),
        ("review_note", "VARCHAR(500)", ""),
    ):
        if name not in columns:
            conn.execute(text(f"ALTER TABLE import_templates ADD COLUMN {name} {sql_type}{default}"))


def _upgrade_user_contact_phone(conn) -> None:
    columns = {column["name"] for column in inspect(conn).get_columns("users")}
    if "contact_phone" not in columns:
        conn.execute(text("ALTER TABLE users ADD COLUMN contact_phone VARCHAR(20)"))


def _upgrade_user_deleted_at(conn) -> None:
    columns = {column["name"] for column in inspect(conn).get_columns("users")}
    if "deleted_at" not in columns:
        conn.execute(text("ALTER TABLE users ADD COLUMN deleted_at TIMESTAMP WITH TIME ZONE"))
