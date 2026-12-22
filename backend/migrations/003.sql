ALTER TABLE requests ADD COLUMN work_type TEXT CHECK(
    work_type IS NULL OR
    (type='DEV' AND work_type IN ('NEW','ENH','BUG','AI','INF','SEC')) OR
    (type='DATA' AND work_type='DAT')
);
CREATE INDEX requests_work_type ON requests(work_type);

CREATE TABLE approval_tasks(
    id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL REFERENCES requests(id),
    gate TEXT NOT NULL,
    scope_version INTEGER NOT NULL,
    opened_at TEXT NOT NULL,
    closed_at TEXT
);
CREATE UNIQUE INDEX approval_task_open ON approval_tasks(request_id,gate) WHERE closed_at IS NULL;
CREATE TABLE approval_task_recipients(
    task_id TEXT NOT NULL REFERENCES approval_tasks(id),
    user_id TEXT NOT NULL REFERENCES users(id),
    PRIMARY KEY(task_id,user_id)
);

CREATE TABLE slack_outbox(
    id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL REFERENCES requests(id),
    gate TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('REQUESTED','APPROVE','REJECT')),
    task_id TEXT REFERENCES approval_tasks(id),
    private INTEGER NOT NULL CHECK(private IN (0,1)),
    status TEXT NOT NULL DEFAULT 'PENDING' CHECK(status IN ('PENDING','SENDING','SENT','FAILED','CANCELLED')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    last_error TEXT
);
CREATE INDEX slack_outbox_queue ON slack_outbox(status,next_attempt);
