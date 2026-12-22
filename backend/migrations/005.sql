CREATE INDEX events_request_stage ON events(request_id,event_type,to_status);
CREATE UNIQUE INDEX final_confirmation_once ON events(request_id) WHERE event_type='FINAL_CONFIRMED';
