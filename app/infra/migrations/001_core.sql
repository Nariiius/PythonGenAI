-- Core financial state, identity, replay and append-only audit.
CREATE TABLE schema_versions (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
) STRICT;

CREATE TABLE users (
    user_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('buyer', 'operator')),
    credential_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
) STRICT;

CREATE TABLE settings (
    name TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    version INTEGER NOT NULL,
    updated_at TEXT NOT NULL
) STRICT;

INSERT INTO settings (name, value, version, updated_at)
VALUES ('write_pause', 'false', 1, '2026-01-01T00:00:00.000Z');
INSERT INTO settings (name, value, version, updated_at)
VALUES ('simulated_price_outage', 'false', 1, '2026-01-01T00:00:00.000Z');

CREATE TABLE idempotency_records (
    owner_user_id TEXT NOT NULL REFERENCES users(user_id),
    operation TEXT NOT NULL,
    key_digest TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    http_status INTEGER NOT NULL,
    response_json TEXT,
    created_at TEXT NOT NULL,
    expires_at TEXT,
    scope_kind TEXT,
    scope_id TEXT,
    erased INTEGER NOT NULL DEFAULT 0 CHECK (erased IN (0, 1)),
    PRIMARY KEY (owner_user_id, operation, key_digest)
) STRICT;

CREATE INDEX idx_idempotency_scope ON idempotency_records(scope_kind, scope_id);
CREATE INDEX idx_idempotency_expiry ON idempotency_records(expires_at);

CREATE TABLE price_cache (
    slot INTEGER PRIMARY KEY CHECK (slot = 1),
    price_inr_per_gram TEXT NOT NULL,
    observed_at TEXT NOT NULL
) STRICT;

CREATE TABLE proposals (
    proposal_id TEXT PRIMARY KEY,
    owner_user_id TEXT NOT NULL REFERENCES users(user_id),
    kind TEXT NOT NULL CHECK (kind IN ('purchase', 'sip')),
    terms_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    confirmed_at TEXT
) STRICT;

CREATE INDEX idx_proposals_owner ON proposals(owner_user_id, created_at);

CREATE TABLE sips (
    sip_id TEXT PRIMARY KEY,
    owner_user_id TEXT NOT NULL REFERENCES users(user_id),
    proposal_id TEXT NOT NULL UNIQUE REFERENCES proposals(proposal_id),
    total_inr TEXT NOT NULL,
    frequency TEXT NOT NULL CHECK (frequency IN ('daily', 'weekly', 'monthly')),
    start_date TEXT NOT NULL,
    anchor_day INTEGER,
    next_run_date TEXT,
    status TEXT NOT NULL CHECK (status IN ('active', 'paused', 'cancelled')),
    version INTEGER NOT NULL CHECK (version >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
) STRICT;

CREATE INDEX idx_sips_due ON sips(status, next_run_date, sip_id);
CREATE INDEX idx_sips_owner ON sips(owner_user_id, created_at, sip_id);

CREATE TABLE ledger (
    ledger_tx_id TEXT PRIMARY KEY,
    owner_user_id TEXT NOT NULL REFERENCES users(user_id),
    kind TEXT NOT NULL CHECK (kind IN ('purchase', 'sip_instalment')),
    total_inr TEXT NOT NULL,
    gold_value_inr TEXT NOT NULL,
    gst_inr TEXT NOT NULL,
    buy_price_per_gram TEXT NOT NULL,
    grams TEXT NOT NULL,
    price_source TEXT NOT NULL,
    price_observed_at TEXT NOT NULL,
    committed_at TEXT NOT NULL,
    proposal_id TEXT UNIQUE REFERENCES proposals(proposal_id),
    sip_id TEXT REFERENCES sips(sip_id),
    scheduled_date TEXT,
    CHECK (
        (kind = 'purchase' AND proposal_id IS NOT NULL AND sip_id IS NULL AND scheduled_date IS NULL)
        OR
        (kind = 'sip_instalment' AND proposal_id IS NULL AND sip_id IS NOT NULL
         AND scheduled_date IS NOT NULL)
    ),
    UNIQUE (sip_id, scheduled_date)
) STRICT;

CREATE INDEX idx_ledger_owner ON ledger(owner_user_id, committed_at, ledger_tx_id);

CREATE TABLE audit_events (
    event_id TEXT PRIMARY KEY,
    occurred_at TEXT NOT NULL,
    user_id TEXT,
    request_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL
) STRICT;

CREATE TRIGGER audit_events_no_update
BEFORE UPDATE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit_events are append-only');
END;

CREATE TRIGGER audit_events_no_delete
BEFORE DELETE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit_events are append-only');
END;

CREATE TABLE audit_outbox (
    event_id TEXT PRIMARY KEY REFERENCES audit_events(event_id),
    exported_at TEXT
) STRICT;

CREATE INDEX idx_audit_outbox_pending ON audit_outbox(exported_at);
