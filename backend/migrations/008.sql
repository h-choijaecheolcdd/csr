ALTER TABLE requests DROP COLUMN workspace_code;
ALTER TABLE requests DROP COLUMN desired_due_reason;

UPDATE requests
SET details = json_remove(details, '$.target_users', '$.scope_of_work', '$.expected_benefit')
WHERE json_type(details, '$.target_users') IS NOT NULL
   OR json_type(details, '$.scope_of_work') IS NOT NULL
   OR json_type(details, '$.expected_benefit') IS NOT NULL;

UPDATE requests
SET details = json_remove(details, '$.to_be')
WHERE work_type = 'NEW' AND json_type(details, '$.to_be') IS NOT NULL;
