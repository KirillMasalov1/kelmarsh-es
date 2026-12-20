CREATE TABLE meter_measurements (
    device_id text REFERENCES devices, measured_at timestamptz,
    export_kwh double precision,
    net_kwh double precision,
    availability double precision,
    PRIMARY KEY (device_id, measured_at)
);
CREATE TABLE pmu_measurements (
    device_id text REFERENCES devices, measured_at timestamptz,
    current_a double precision,
    voltage_v double precision,
    frequency_hz double precision,
    export_kwh double precision,
    import_kwh double precision,
    PRIMARY KEY (device_id, measured_at)
);
CREATE TABLE turbine_measurements (
    device_id text REFERENCES devices, measured_at timestamptz,
    power_kw double precision,
    wind_speed_ms double precision,
    wind_direction_deg double precision,
    rotor_rpm double precision,
    oil_c double precision,
    oil_pressure_bar double precision,
    ambient_c double precision,
    metal_particles double precision,
    setpoint_kw double precision,
    export_kwh double precision,
    lost_kwh double precision,
    downtime_kwh double precision,
    performance_kwh double precision,
    curtailment_kwh double precision,
    PRIMARY KEY (device_id, measured_at)
);
