CREATE TABLE events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    device_id text NOT NULL REFERENCES devices,
    started_at timestamptz NOT NULL, ended_at timestamptz,
    status text, code text, message text, note text, service_category text, iec_category text,
    source_file text NOT NULL, source_row integer NOT NULL,
    UNIQUE (source_file, source_row)
);
CREATE INDEX events_by_device_time ON events(device_id, started_at);
CREATE INDEX events_by_status_code ON events(status, code);
CREATE VIEW event_types AS SELECT DISTINCT status, code, message FROM events;
