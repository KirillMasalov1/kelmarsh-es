ALTER TABLE turbine_measurements
    ADD COLUMN theoretical_kwh double precision,
    ADD COLUMN potential_kw double precision,
    ADD COLUMN learned_pc_kw double precision,
    ADD COLUMN reference_kw double precision,
    ADD COLUMN primary_reference_kw double precision,
    ADD COLUMN secondary_reference_kw double precision,
    ADD COLUMN performance_potential_kw double precision;

CREATE TABLE potential_imports (
    source_file text PRIMARY KEY REFERENCES imports(source_file),
    measurement_count bigint NOT NULL CHECK (measurement_count > 0),
    loaded_at timestamptz NOT NULL DEFAULT now()
);
