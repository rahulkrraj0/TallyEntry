CREATE TABLE IF NOT EXISTS import_templates (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL,
    company_id UUID NOT NULL,
    created_by VARCHAR(64) NOT NULL,
    name VARCHAR(100) NOT NULL,
    kind VARCHAR(32) NOT NULL,
    file_format VARCHAR(16) NOT NULL,
    mapping JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_import_template_name UNIQUE (organization_id, company_id, kind, name)
);

CREATE INDEX IF NOT EXISTS ix_import_templates_organization_id ON import_templates (organization_id);
CREATE INDEX IF NOT EXISTS ix_import_templates_company_id ON import_templates (company_id);
CREATE INDEX IF NOT EXISTS ix_import_templates_kind ON import_templates (kind);

ALTER TABLE bank_imports
    ADD COLUMN IF NOT EXISTS template_id UUID
    REFERENCES import_templates(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS ix_bank_imports_template_id ON bank_imports (template_id);
