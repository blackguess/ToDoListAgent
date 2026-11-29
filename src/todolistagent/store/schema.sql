PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS channels (
    id         TEXT PRIMARY KEY,
    kind       TEXT NOT NULL,
    name       TEXT NOT NULL,
    config     TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
    id             TEXT PRIMARY KEY,
    channel_id     TEXT NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
    external_id    TEXT NOT NULL,
    title          TEXT NOT NULL DEFAULT '',
    participants   TEXT NOT NULL DEFAULT '[]',
    last_synced_at TEXT,
    created_at     TEXT NOT NULL,
    UNIQUE (channel_id, external_id)
);

CREATE TABLE IF NOT EXISTS messages (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    external_id     TEXT,
    sender          TEXT NOT NULL DEFAULT '',
    content         TEXT NOT NULL,
    sent_at         TEXT,
    raw             TEXT NOT NULL DEFAULT '{}',
    created_at      TEXT NOT NULL,
    UNIQUE (conversation_id, external_id)
);

CREATE INDEX IF NOT EXISTS idx_messages_conversation
    ON messages(conversation_id, sent_at);

CREATE TABLE IF NOT EXISTS tasks (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'inbox'
                CHECK (status IN ('inbox', 'todo', 'doing', 'done', 'dropped')),
    priority    TEXT CHECK (priority IS NULL OR priority IN ('P0', 'P1', 'P2', 'P3')),
    due_at      TEXT,
    assignee    TEXT,
    tags        TEXT NOT NULL DEFAULT '[]',
    revision    INTEGER NOT NULL DEFAULT 1,
    created_by  TEXT NOT NULL DEFAULT 'user',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    deleted_at  TEXT
);

CREATE INDEX IF NOT EXISTS idx_tasks_status_due ON tasks(status, due_at);

CREATE TABLE IF NOT EXISTS task_sources (
    task_id             TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    conversation_id     TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role                TEXT NOT NULL DEFAULT 'primary',
    evidence_message_id TEXT REFERENCES messages(id) ON DELETE SET NULL,
    confidence          REAL,
    created_at          TEXT NOT NULL,
    PRIMARY KEY (task_id, conversation_id)
);

CREATE TABLE IF NOT EXISTS task_field_locks (
    task_id   TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    field     TEXT NOT NULL,
    locked_by TEXT NOT NULL DEFAULT 'user',
    locked_at TEXT NOT NULL,
    PRIMARY KEY (task_id, field)
);

CREATE TABLE IF NOT EXISTS sessions (
    id         TEXT PRIMARY KEY,
    task_id    TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    title      TEXT NOT NULL DEFAULT '',
    status     TEXT NOT NULL DEFAULT 'running'
               CHECK (status IN ('running', 'completed', 'failed', 'aborted')),
    started_at TEXT NOT NULL,
    ended_at   TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sessions_task ON sessions(task_id, created_at);

CREATE TABLE IF NOT EXISTS session_messages (
    id           TEXT PRIMARY KEY,
    session_id   TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    role         TEXT NOT NULL,
    content      TEXT NOT NULL DEFAULT '',
    tool_name    TEXT,
    tool_payload TEXT,
    created_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_session_messages ON session_messages(session_id, created_at);

CREATE TABLE IF NOT EXISTS task_events (
    id         TEXT PRIMARY KEY,
    task_id    TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    type       TEXT NOT NULL,
    actor      TEXT NOT NULL DEFAULT 'system',
    payload    TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_task_events_task ON task_events(task_id, created_at);

CREATE TABLE IF NOT EXISTS extracted_messages (
    message_id      TEXT PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    extracted_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_extracted_messages_conversation
    ON extracted_messages(conversation_id);

CREATE TABLE IF NOT EXISTS task_evidence (
    task_id    TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    PRIMARY KEY (task_id, message_id)
);
