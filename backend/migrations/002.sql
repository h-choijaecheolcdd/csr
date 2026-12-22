ALTER TABLE requests ADD COLUMN workspace_code TEXT NOT NULL DEFAULT '';
ALTER TABLE requests ADD COLUMN channel_ref TEXT NOT NULL DEFAULT '';
ALTER TABLE requests ADD COLUMN desired_due_at TEXT;
ALTER TABLE requests ADD COLUMN desired_due_reason TEXT NOT NULL DEFAULT '';
ALTER TABLE requests ADD COLUMN urgent INTEGER NOT NULL DEFAULT 0 CHECK(urgent IN (0,1));
ALTER TABLE requests ADD COLUMN contains_personal_data INTEGER NOT NULL DEFAULT 0 CHECK(contains_personal_data IN (0,1));
ALTER TABLE requests ADD COLUMN started_at TEXT;
