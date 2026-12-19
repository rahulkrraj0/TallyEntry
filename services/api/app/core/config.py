from functools import lru_cache

from pydantic import field_validator
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="TALLYENTRY_", extra="ignore")

    database_url: str = "postgresql+asyncpg://tallyentry:tallyentry@localhost:5432/tallyentry"
    redis_url: str = "redis://localhost:6379/0"

    # Browser user auth (JWT signed by the auth service / login endpoint).
    jwt_secret: str = "change-me"
    jwt_algorithm: str = "HS256"
    trial_device_hash_secret: str = ""

    # Short-lived access JWT; the long-lived refresh token (rotating, stored hashed) renews it.
    jwt_expire_minutes: int = 15
    refresh_expire_days: int = 30
    refresh_cookie_path: str = "/api/v1/auth"
    invite_ttl_days: int = 7
    verify_token_ttl_hours: int = 48

    # TOTP two-factor. Fernet key (python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())").
    # If empty a key is derived from jwt_secret, so rotating the JWT secret would break enrolled MFA secrets.
    mfa_encryption_key: str = ""
    mfa_issuer: str = "TallyEntry"
    # Platform administration is granted to verified accounts in this list; MFA remains optional.
    platform_admin_emails: list[str] = Field(default_factory=list)

    # Session cookie. Secure=true needs HTTPS (browsers also allow it on http://localhost).
    cookie_secure: bool = True
    cookie_samesite: str = "lax"
    # Set to e.g. ".tallyentry.com" when the web app and API are on sibling subdomains.
    cookie_domain: str | None = None

    @field_validator("cookie_domain", mode="before")
    @classmethod
    def empty_cookie_domain_is_none(cls, value: str | None) -> str | None:
        return value or None

    # Password reset.
    frontend_url: str = "http://localhost:3000"
    reset_token_ttl_minutes: int = 30
    # SMTP. If smtp_host is empty the reset link is only written to the server log (dev only).
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = "TallyEntry <no-reply@tallyentry.com>"
    smtp_starttls: bool = True

    # Connector pairing (one-time code the operator types into the Bridge).
    pairing_code_ttl_minutes: int = 15
    pairing_attempts_per_ip_per_5min: int = 10
    pairing_attempts_global_per_minute: int = 60

    # Bank statement import. The engine (pdfplumber/OCR) is an optional install, see requirements-engine.txt.
    bank_import_dir: str = "/tmp/tallyentry-bank-imports"  # transient uploads only; deleted right after extraction
    bank_import_max_upload_bytes: int = 25 * 1024 * 1024

    # Document Center uploads use a persistent volume and expire automatically.
    documents_dir: str = "/tmp/tallyentry-documents"
    unsupported_files_dir: str = "/tmp/tallyentry-unsupported"
    documents_max_upload_bytes: int = 25 * 1024 * 1024
    documents_retention_hours: int = 24
    documents_cleanup_interval_seconds: int = 300
    bank_import_max_transactions: int = 5000
    bank_import_extract_concurrency: int = 2
    bank_import_query_timeout_seconds: int = 30

    cors_origins: list[str] = ["https://app.tallyentry.com"]

    # Connector WebSocket limits.
    ws_max_message_bytes: int = 1_048_576  # 1 MiB
    ws_heartbeat_timeout_seconds: int = 90
    ws_max_messages_per_second: int = 50

    # Command dispatch.
    command_timeout_seconds: int = 60
    # Ledger creation can make three sequential Tally requests, each with its own 60s timeout.
    write_command_timeout_seconds: int = 210

    # Dev convenience only. Use Alembic migrations in real environments.
    auto_create_tables: bool = False

    # OpenRouter / AI Gateway (optional bootstrap fallback; primary config lives in DB via Platform Admin).
    ai_key_encryption_key: str = ""
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_text_model: str = "google/gemini-2.0-flash-001"
    openrouter_vision_model: str = "google/gemini-2.0-flash-001"
    openrouter_fallback_model: str = ""
    openrouter_data_collection: str = "deny"
    ai_timeout_seconds: int = 45
    ai_max_image_bytes: int = 1_048_576  # 1 MiB per compressed image
    ai_max_vision_pages: int = 5
    ai_daily_org_call_limit: int = 100
    ai_daily_org_credit_limit: int = 5000
    ai_site_url: str = "https://tallyentry.com"
    ai_app_name: str = "TallyEntry"


@lru_cache
def get_settings() -> Settings:
    return Settings()
