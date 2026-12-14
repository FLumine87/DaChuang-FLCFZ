CREATE TABLE IF NOT EXISTS risk_review_tasks (
    alert_id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    track TEXT NOT NULL,
    subject TEXT NOT NULL,
    latest_day TEXT NOT NULL,
    valid_until TEXT,
    current INTEGER NOT NULL DEFAULT 1,
    evidence TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_risk_review_tasks_subject ON risk_review_tasks(user_id, track, subject, latest_day);
CREATE TABLE IF NOT EXISTS risk_task_sync (
    user_id INTEGER PRIMARY KEY,
    revision TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS risk_media_fingerprints (
    user_id INTEGER NOT NULL,
    file_path TEXT NOT NULL,
    digest TEXT NOT NULL,
    PRIMARY KEY (user_id, file_path)
);
