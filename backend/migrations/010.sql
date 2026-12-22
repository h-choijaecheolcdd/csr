ALTER TABLE master ADD COLUMN deleted INTEGER NOT NULL DEFAULT 0 CHECK(deleted=0 OR (deleted=1 AND active=0));
