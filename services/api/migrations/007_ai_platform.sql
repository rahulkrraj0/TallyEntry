-- OpenRouter AI Gateway: multi-key fallback chains, prepaid credit wallet, UPI recharges, cache, and usage logs.

CREATE TABLE IF NOT EXISTS ai_settings (
    id INTEGER PRIMARY KEY,
    free_starter_credits BIGINT NOT NULL DEFAULT 500,
    usd_to_inr_rate DOUBLE PRECISION NOT NULL DEFAULT 84.0,
    markup_multiplier DOUBLE PRECISION NOT NULL DEFAULT 3.0,
    credits_per_inr INTEGER NOT NULL DEFAULT 100,
    default_text_model VARCHAR(160) NOT NULL DEFAULT 'google/gemini-2.0-flash-001',
    default_vision_model VARCHAR(160) NOT NULL DEFAULT 'google/gemini-2.0-flash-001',
    default_fallback_model VARCHAR(160) NOT NULL DEFAULT '',
    data_collection_policy VARCHAR(16) NOT NULL DEFAULT 'deny',
    max_user_keys INTEGER NOT NULL DEFAULT 5,
    max_vision_pages INTEGER NOT NULL DEFAULT 5,
    byok_requires_active_subscription BOOLEAN NOT NULL DEFAULT FALSE,
    upi_id VARCHAR(160) NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS ai_api_keys (
    id UUID PRIMARY KEY,
    owner_type VARCHAR(16) NOT NULL,
    organization_id UUID NULL REFERENCES organizations(id),
    created_by VARCHAR(64) NOT NULL DEFAULT '',
    label VARCHAR(100) NOT NULL,
    provider VARCHAR(32) NOT NULL DEFAULT 'openrouter',
    base_url VARCHAR(255) NOT NULL DEFAULT 'https://openrouter.ai/api/v1',
    api_key_encrypted TEXT NOT NULL,
    key_hint VARCHAR(32) NOT NULL,
    text_model VARCHAR(160) NOT NULL DEFAULT '',
    vision_model VARCHAR(160) NOT NULL DEFAULT '',
    priority INTEGER NOT NULL DEFAULT 1,
    is_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    status VARCHAR(24) NOT NULL DEFAULT 'active',
    cooldown_until TIMESTAMPTZ NULL,
    last_error_code VARCHAR(32) NULL,
    last_error_message VARCHAR(300) NULL,
    last_used_at TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_ai_api_keys_owner_type ON ai_api_keys (owner_type);
CREATE INDEX IF NOT EXISTS ix_ai_api_keys_organization_id ON ai_api_keys (organization_id);
CREATE INDEX IF NOT EXISTS ix_ai_api_keys_priority ON ai_api_keys (priority);

CREATE TABLE IF NOT EXISTS ai_wallets (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL UNIQUE REFERENCES organizations(id),
    balance_credits BIGINT NOT NULL DEFAULT 0,
    free_grant_claimed BOOLEAN NOT NULL DEFAULT FALSE,
    allow_platform_fallback_after_byok BOOLEAN NOT NULL DEFAULT TRUE,
    lifetime_recharged_credits BIGINT NOT NULL DEFAULT 0,
    lifetime_used_credits BIGINT NOT NULL DEFAULT 0,
    low_balance_threshold BIGINT NOT NULL DEFAULT 200,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS ai_wallet_transactions (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    user_id VARCHAR(64) NULL,
    tx_type VARCHAR(24) NOT NULL,
    credits_delta BIGINT NOT NULL,
    balance_after BIGINT NOT NULL,
    reference_id VARCHAR(128) NULL,
    note VARCHAR(300) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_ai_wallet_transactions_org ON ai_wallet_transactions (organization_id);
CREATE INDEX IF NOT EXISTS ix_ai_wallet_transactions_created_at ON ai_wallet_transactions (created_at);

CREATE TABLE IF NOT EXISTS ai_recharge_packs (
    id UUID PRIMARY KEY,
    name VARCHAR(80) NOT NULL,
    amount_paise INTEGER NOT NULL,
    credits BIGINT NOT NULL,
    bonus_credits BIGINT NOT NULL DEFAULT 0,
    description VARCHAR(240) NOT NULL DEFAULT '',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS ai_recharge_requests (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    requested_by_user_id VARCHAR(64) NOT NULL,
    pack_id UUID NULL REFERENCES ai_recharge_packs(id) ON DELETE SET NULL,
    pack_name VARCHAR(80) NOT NULL,
    amount_paise INTEGER NOT NULL,
    credits_to_add BIGINT NOT NULL,
    payment_reference VARCHAR(128) NOT NULL UNIQUE,
    status VARCHAR(24) NOT NULL DEFAULT 'pending',
    submitted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    decided_at TIMESTAMPTZ NULL,
    decided_by_user_id VARCHAR(64) NULL,
    decision_note VARCHAR(500) NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_ai_recharge_pending_org
    ON ai_recharge_requests (organization_id) WHERE status = 'pending';

CREATE TABLE IF NOT EXISTS ai_cache (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    cache_key VARCHAR(64) NOT NULL,
    task VARCHAR(40) NOT NULL,
    prompt_version VARCHAR(16) NOT NULL,
    model VARCHAR(160) NOT NULL,
    response_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_ai_cache_entry UNIQUE (organization_id, cache_key, task, prompt_version)
);
CREATE INDEX IF NOT EXISTS ix_ai_cache_key ON ai_cache (cache_key);

CREATE TABLE IF NOT EXISTS ai_usage_logs (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    company_id UUID NULL,
    user_id VARCHAR(64) NULL,
    task VARCHAR(40) NOT NULL,
    key_owner_type VARCHAR(16) NOT NULL,
    key_id UUID NULL,
    model VARCHAR(160) NOT NULL DEFAULT '',
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    provider_cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    credits_charged BIGINT NOT NULL DEFAULT 0,
    cached BOOLEAN NOT NULL DEFAULT FALSE,
    status VARCHAR(24) NOT NULL DEFAULT 'succeeded',
    latency_ms INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_ai_usage_logs_org ON ai_usage_logs (organization_id);
CREATE INDEX IF NOT EXISTS ix_ai_usage_logs_created_at ON ai_usage_logs (created_at);
