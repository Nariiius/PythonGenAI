-- Conversations, turns and the approved public source corpus.
CREATE TABLE conversations (
    conversation_id TEXT PRIMARY KEY,
    owner_user_id TEXT NOT NULL REFERENCES users(user_id),
    is_default INTEGER NOT NULL DEFAULT 0 CHECK (is_default IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
) STRICT;

CREATE UNIQUE INDEX idx_conversations_one_default
ON conversations(owner_user_id) WHERE is_default = 1;
CREATE INDEX idx_conversations_owner ON conversations(owner_user_id, created_at, conversation_id);

CREATE TABLE turns (
    turn_id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
    owner_user_id TEXT NOT NULL REFERENCES users(user_id),
    message_safe TEXT NOT NULL,
    intent TEXT NOT NULL,
    language TEXT NOT NULL,
    model_mode TEXT NOT NULL,
    created_at TEXT NOT NULL,
    response_json TEXT NOT NULL
) STRICT;

CREATE INDEX idx_turns_conversation ON turns(conversation_id, created_at, turn_id);

CREATE TABLE public_sources (
    source_id TEXT NOT NULL,
    version TEXT NOT NULL,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    checked_date TEXT NOT NULL,
    topic TEXT NOT NULL,
    excerpt TEXT NOT NULL,
    PRIMARY KEY (source_id, version)
) STRICT;
