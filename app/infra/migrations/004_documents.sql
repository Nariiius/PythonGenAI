-- Private documents, encrypted object references, chunks and FTS5 index.
CREATE TABLE documents (
    document_id TEXT PRIMARY KEY,
    owner_user_id TEXT NOT NULL REFERENCES users(user_id),
    title TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('staging', 'active', 'deleted')),
    object_key TEXT NOT NULL UNIQUE,
    key_version INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    deleted_at TEXT
) STRICT;

CREATE INDEX idx_documents_owner ON documents(owner_user_id, created_at, document_id);
CREATE INDEX idx_documents_expiry ON documents(status, expires_at);

CREATE TABLE document_jobs (
    document_id TEXT PRIMARY KEY REFERENCES documents(document_id) ON DELETE CASCADE,
    state TEXT NOT NULL CHECK (state IN ('staging', 'cleanup')),
    request_digest TEXT NOT NULL,
    created_at TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error_code TEXT
) STRICT;

CREATE TABLE chunks (
    chunk_id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id TEXT,
    document_id TEXT REFERENCES documents(document_id),
    ordinal INTEGER NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    vector BLOB NOT NULL,
    embedding_version TEXT NOT NULL,
    CHECK (
        (source_id IS NOT NULL AND document_id IS NULL)
        OR (source_id IS NULL AND document_id IS NOT NULL)
    )
) STRICT;

CREATE UNIQUE INDEX idx_chunks_source_ordinal ON chunks(source_id, ordinal)
WHERE source_id IS NOT NULL;
CREATE UNIQUE INDEX idx_chunks_document_ordinal ON chunks(document_id, ordinal)
WHERE document_id IS NOT NULL;
CREATE INDEX idx_chunks_document ON chunks(document_id);

CREATE VIRTUAL TABLE chunks_fts USING fts5(
    title,
    body,
    content='chunks',
    content_rowid='chunk_id',
    tokenize='unicode61'
);

CREATE TRIGGER chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, title, body) VALUES (new.chunk_id, new.title, new.body);
END;

CREATE TRIGGER chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, title, body)
    VALUES ('delete', old.chunk_id, old.title, old.body);
END;

CREATE TRIGGER chunks_au AFTER UPDATE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, title, body)
    VALUES ('delete', old.chunk_id, old.title, old.body);
    INSERT INTO chunks_fts(rowid, title, body) VALUES (new.chunk_id, new.title, new.body);
END;

CREATE TABLE turn_documents (
    turn_id TEXT NOT NULL REFERENCES turns(turn_id) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES documents(document_id) ON DELETE CASCADE,
    PRIMARY KEY (turn_id, document_id)
) STRICT;

CREATE INDEX idx_turn_documents_document ON turn_documents(document_id);
