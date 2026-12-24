CREATE TABLE IF NOT EXISTS daily_report_sources (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    config JSON NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS daily_reports (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    report_date DATE NOT NULL,
    revision INTEGER NOT NULL DEFAULT 0,
    draft JSON NOT NULL DEFAULT '{}',
    published JSON,
    published_at TIMESTAMPTZ,
    last_error TEXT,
    UNIQUE (user_id, report_date)
);
CREATE TABLE IF NOT EXISTS daily_ticket_aliases (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    alias VARCHAR(100) NOT NULL,
    ticket_key VARCHAR(100) NOT NULL,
    PRIMARY KEY (user_id, alias)
);
CREATE TABLE IF NOT EXISTS daily_follow_ups (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    ticket_key VARCHAR(100) NOT NULL,
    question TEXT NOT NULL,
    responsible VARCHAR(200) NOT NULL,
    due_date DATE,
    status VARCHAR(20) NOT NULL DEFAULT 'open',
    outcome TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_daily_follow_ups_user_id ON daily_follow_ups(user_id);
CREATE TABLE IF NOT EXISTS daily_analysis_jobs (
    id VARCHAR(36) PRIMARY KEY,
    report_id INTEGER NOT NULL REFERENCES daily_reports(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    status VARCHAR(20) NOT NULL,
    input JSON NOT NULL,
    result JSON,
    error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_daily_analysis_jobs_report_id ON daily_analysis_jobs(report_id);
