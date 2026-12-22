CREATE TABLE request_references(
    request_id TEXT NOT NULL REFERENCES requests(id),
    reference_id TEXT NOT NULL REFERENCES requests(id),
    PRIMARY KEY(request_id,reference_id),
    CHECK(request_id!=reference_id)
);
