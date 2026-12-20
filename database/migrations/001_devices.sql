CREATE TABLE imports (
    source_file text PRIMARY KEY, checksum text NOT NULL,
    row_count bigint NOT NULL, imported_at timestamptz DEFAULT now()
);
CREATE TABLE devices (
    device_id text PRIMARY KEY, kind text NOT NULL, title text NOT NULL
);
INSERT INTO devices VALUES ('PMU','pmu','Kelmarsh PMU'), ('Grid_Meter','meter','Kelmarsh Grid Meter');
CREATE TABLE turbines (
    device_id text PRIMARY KEY REFERENCES devices, farm text, alias text,
    serial_number text UNIQUE, manufacturer text, model text,
    rated_kw real, height_m real, diameter_m real, latitude double precision,
    longitude double precision, elevation_m real, country text, commissioned date
);
CREATE TABLE signals (signal_id integer PRIMARY KEY, title text, manufacturer_title text, unit text);
