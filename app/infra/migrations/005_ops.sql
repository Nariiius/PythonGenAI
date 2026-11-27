-- Human handoff and response feedback.
CREATE TABLE support_tickets (
    ticket_id TEXT PRIMARY KEY,
    owner_user_id TEXT NOT NULL REFERENCES users(user_id),
    turn_id TEXT REFERENCES turns(turn_id) ON DELETE SET NULL,
    category TEXT NOT NULL CHECK (category IN ('question', 'purchase', 'sip', 'account')),
    status TEXT NOT NULL CHECK (status IN ('pending', 'resolved')),
    summary_code TEXT NOT NULL,
    resolution TEXT CHECK (resolution IN ('answered', 'closed')),
    resolved_at TEXT,
    created_at TEXT NOT NULL
) STRICT;

CREATE INDEX idx_tickets_owner ON support_tickets(owner_user_id, created_at, ticket_id);
CREATE INDEX idx_tickets_status ON support_tickets(status, created_at);

CREATE TABLE feedback (
    turn_id TEXT PRIMARY KEY REFERENCES turns(turn_id) ON DELETE CASCADE,
    owner_user_id TEXT NOT NULL REFERENCES users(user_id),
    rating TEXT NOT NULL CHECK (rating IN ('helpful', 'unhelpful')),
    updated_at TEXT NOT NULL
) STRICT;

CREATE INDEX idx_feedback_rating ON feedback(rating, updated_at);
