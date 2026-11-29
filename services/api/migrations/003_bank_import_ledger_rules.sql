ALTER TABLE bank_imports
    ADD COLUMN IF NOT EXISTS bank_account_number VARCHAR(64);

CREATE TABLE IF NOT EXISTS bank_ledger_rules (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL,
    company_id UUID NOT NULL,
    keyword VARCHAR(100) NOT NULL,
    ledger_name VARCHAR(255) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT uq_bank_ledger_rule_keyword UNIQUE (organization_id, company_id, keyword)
);

CREATE INDEX IF NOT EXISTS ix_bank_ledger_rules_organization_id ON bank_ledger_rules (organization_id);
CREATE INDEX IF NOT EXISTS ix_bank_ledger_rules_company_id ON bank_ledger_rules (company_id);
