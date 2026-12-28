-- Apply after the ownership/alert migrations. Safe to rerun.
CREATE INDEX IF NOT EXISTS ix_alerts_user_id ON alerts(user_id) WHERE user_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_alerts_screening_id ON alerts(screening_id) WHERE screening_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_alerts_created ON alerts(created_at DESC);
CREATE INDEX IF NOT EXISTS ix_alerts_status_level ON alerts(status, level);
CREATE INDEX IF NOT EXISTS ix_screenings_created ON screenings(created_at DESC);
CREATE INDEX IF NOT EXISTS ix_cases_updated ON cases(updated_at DESC, id DESC);
