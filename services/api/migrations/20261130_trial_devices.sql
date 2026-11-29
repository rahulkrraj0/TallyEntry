CREATE TABLE trial_devices (
    id UUID PRIMARY KEY,
    fingerprint_hash VARCHAR(64) NOT NULL,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    created_at TIMESTAMPTZ NOT NULL
);
CREATE UNIQUE INDEX ix_trial_devices_fingerprint_hash ON trial_devices(fingerprint_hash);
CREATE INDEX ix_trial_devices_organization_id ON trial_devices(organization_id);
