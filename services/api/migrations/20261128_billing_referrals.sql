-- Manual billing and referral tracking. Apply before deploying code when
-- TALLYENTRY_AUTO_CREATE_TABLES is disabled.
ALTER TABLE users ADD COLUMN IF NOT EXISTS contact_phone VARCHAR(20);
CREATE TABLE organization_subscriptions (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL UNIQUE REFERENCES organizations(id),
    referral_code VARCHAR(24) NOT NULL UNIQUE,
    referred_by_organization_id UUID NULL REFERENCES organizations(id),
    status VARCHAR(24) NOT NULL DEFAULT 'pending',
    starts_at TIMESTAMPTZ NULL,
    expires_at TIMESTAMPTZ NULL,
    activation_count INTEGER NOT NULL DEFAULT 0,
    payout_upi_id VARCHAR(160) NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX ix_organization_subscriptions_organization_id ON organization_subscriptions(organization_id);
CREATE INDEX ix_organization_subscriptions_referral_code ON organization_subscriptions(referral_code);
CREATE INDEX ix_organization_subscriptions_referred_by_organization_id ON organization_subscriptions(referred_by_organization_id);

CREATE TABLE subscription_payments (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    payment_reference VARCHAR(128) NOT NULL,
    amount_paise INTEGER NOT NULL DEFAULT 110000,
    status VARCHAR(24) NOT NULL DEFAULT 'pending',
    submitted_at TIMESTAMPTZ NOT NULL,
    decided_at TIMESTAMPTZ NULL,
    decided_by_user_id UUID NULL REFERENCES users(id),
    decision_note VARCHAR(500) NULL,
    CONSTRAINT uq_subscription_payment_reference UNIQUE (payment_reference)
);
CREATE INDEX ix_subscription_payments_organization_id ON subscription_payments(organization_id);
CREATE INDEX ix_subscription_payments_status ON subscription_payments(status);
CREATE UNIQUE INDEX uq_subscription_payment_pending_org
    ON subscription_payments(organization_id) WHERE status = 'pending';

CREATE TABLE referral_rewards (
    id UUID PRIMARY KEY,
    referrer_organization_id UUID NOT NULL REFERENCES organizations(id),
    referred_organization_id UUID NOT NULL REFERENCES organizations(id),
    payment_id UUID NOT NULL REFERENCES subscription_payments(id),
    amount_paise INTEGER NOT NULL DEFAULT 10000,
    status VARCHAR(24) NOT NULL DEFAULT 'accrued',
    created_at TIMESTAMPTZ NOT NULL,
    paid_at TIMESTAMPTZ NULL,
    CONSTRAINT uq_referral_reward_payment UNIQUE (payment_id)
);
CREATE INDEX ix_referral_rewards_referrer_organization_id ON referral_rewards(referrer_organization_id);
CREATE INDEX ix_referral_rewards_referred_organization_id ON referral_rewards(referred_organization_id);

CREATE TABLE platform_admin_audit (
    id UUID PRIMARY KEY,
    actor_user_id UUID NOT NULL REFERENCES users(id),
    organization_id UUID NULL REFERENCES organizations(id),
    payment_id UUID NULL REFERENCES subscription_payments(id),
    target_user_id UUID NULL REFERENCES users(id),
    action VARCHAR(32) NOT NULL,
    reason VARCHAR(500) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX ix_platform_admin_audit_actor_user_id ON platform_admin_audit(actor_user_id);
CREATE INDEX ix_platform_admin_audit_organization_id ON platform_admin_audit(organization_id);
CREATE INDEX ix_platform_admin_audit_payment_id ON platform_admin_audit(payment_id);
CREATE INDEX ix_platform_admin_audit_target_user_id ON platform_admin_audit(target_user_id);
CREATE INDEX ix_platform_admin_audit_created_at ON platform_admin_audit(created_at);
