ALTER TABLE import_templates
    ADD COLUMN IF NOT EXISTS successful_uses INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS review_status VARCHAR(16) NOT NULL DEFAULT 'none',
    ADD COLUMN IF NOT EXISTS reviewed_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS reviewed_by VARCHAR(64),
    ADD COLUMN IF NOT EXISTS review_note VARCHAR(500);

CREATE TABLE IF NOT EXISTS import_template_uses (
    id UUID PRIMARY KEY,
    template_id UUID NOT NULL REFERENCES import_templates(id) ON DELETE CASCADE,
    source_type VARCHAR(24) NOT NULL,
    source_id VARCHAR(64) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_import_template_use_source UNIQUE (template_id, source_type, source_id)
);

CREATE INDEX IF NOT EXISTS ix_import_template_uses_template_id ON import_template_uses (template_id);
