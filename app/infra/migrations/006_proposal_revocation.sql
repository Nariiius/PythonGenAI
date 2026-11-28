-- Retain the terms of withdrawn proposals while preventing their approval.
ALTER TABLE proposals ADD COLUMN revoked_at TEXT
    CHECK (revoked_at IS NULL OR confirmed_at IS NULL);
