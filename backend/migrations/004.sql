CREATE TABLE legacy_records(
    source TEXT NOT NULL,
    reference TEXT NOT NULL,
    digest TEXT NOT NULL,
    request_id TEXT NOT NULL UNIQUE REFERENCES requests(id),
    source_status TEXT NOT NULL,
    history TEXT NOT NULL,
    PRIMARY KEY(source,reference)
);
