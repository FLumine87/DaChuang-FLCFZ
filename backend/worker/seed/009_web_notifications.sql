CREATE TABLE IF NOT EXISTS action_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    detail TEXT,
    source TEXT NOT NULL DEFAULT 'user',
    rule_key TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    due_at DATETIME,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    completed_at DATETIME
);
CREATE INDEX IF NOT EXISTS ix_action_plans_user ON action_plans(user_id, status);
CREATE INDEX IF NOT EXISTS ix_action_plans_rule ON action_plans(user_id, rule_key);

CREATE TABLE IF NOT EXISTS web_notification_reads (
    recipient_id INTEGER NOT NULL,
    notice_id TEXT NOT NULL,
    read_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (recipient_id, notice_id)
);
CREATE TABLE IF NOT EXISTS risk_review_notices (
    id TEXT PRIMARY KEY,
    recipient_id INTEGER NOT NULL,
    source_id TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_risk_review_notices_recipient ON risk_review_notices(recipient_id, created_at);
