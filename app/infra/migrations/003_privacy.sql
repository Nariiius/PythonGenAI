-- Expiring preferences, privacy generations and shared request budgets.
CREATE TABLE preferences (
    owner_user_id TEXT NOT NULL REFERENCES users(user_id),
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    PRIMARY KEY (owner_user_id, key)
) STRICT;

CREATE TABLE privacy_versions (
    owner_user_id TEXT PRIMARY KEY REFERENCES users(user_id),
    version INTEGER NOT NULL DEFAULT 0
) STRICT;

CREATE TABLE budgets (
    bucket_name TEXT NOT NULL,
    scope_key TEXT NOT NULL,
    window_start INTEGER NOT NULL,
    used INTEGER NOT NULL CHECK (used >= 0),
    expires_at TEXT NOT NULL,
    PRIMARY KEY (bucket_name, scope_key, window_start)
) STRICT;

CREATE INDEX idx_budgets_expiry ON budgets(expires_at);
