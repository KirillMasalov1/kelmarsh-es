-- F01. Метка относится к месяцу UTC. Пропуски не заполняются нулями.
CREATE VIEW turbine_monthly_facts AS
WITH months AS (
    SELECT device_id,
           date_trunc('month', measured_at AT TIME ZONE 'UTC') AS month_start,
           count(*) AS recorded,
           count(export_kwh) AS present,
           bool_and(measured_at = date_bin(
               interval '10 minutes', measured_at, timestamptz '2000-01-01 00:00:00+00'
           )) AS aligned,
           sum(export_kwh) AS export_kwh
    FROM turbine_measurements
    GROUP BY 1, 2
), periods AS (
    SELECT months.*, turbines.rated_kw,
           extract(day FROM month_start + interval '1 month - 1 day')::integer * 144 AS expected
    FROM months JOIN turbines USING (device_id)
)
SELECT device_id, month_start AT TIME ZONE 'UTC' AS start_utc,
       (month_start + interval '1 month') AT TIME ZONE 'UTC' AS end_utc,
       expected, recorded, present, aligned, rated_kw,
       export_kwh / 1000 AS observed_mwh,
       CASE WHEN recorded = expected AND present = expected AND aligned AND rated_kw > 0
            THEN export_kwh / (rated_kw * (expected / 6.0))
       END AS capacity_factor,
       'F01.monthly.v1'::text AS formula_version
FROM periods;
