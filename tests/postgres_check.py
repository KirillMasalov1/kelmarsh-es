"""Integration check in a temporary schema, rolled back even on success."""
import tempfile
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
from sqlalchemy import create_engine

from backend.domain import Metric, Period, Scope
from backend.postgres_facts import read_snapshot, turbine_query

from database.importer.load import backfill, load, mapping
from database.importer.main import connect, migrate


def run(db):
    schema = 'test_' + uuid.uuid4().hex
    with db.transaction(force_rollback=True):
        db.execute(f'CREATE SCHEMA {schema}')
        db.execute(f'SET LOCAL search_path TO {schema}')
        db.execute("SET LOCAL TIME ZONE 'UTC'")
        migrate(db)
        migrate(db)
        with tempfile.TemporaryDirectory() as folder:
            static = Path(folder) / 'static.csv'
            static.write_text('header\nKelmarsh,Kelmarsh 1,KWF1,X,Senvion,MM92,2050,78.5,92,52,-1,140,UK,15/04/2016\n')
            load(db, static)
            path = Path(folder) / 'test.zip'
            with zipfile.ZipFile(path, 'w') as archive:
                for kind, device in [('turbine', '1'), ('meter', 'Grid_Meter'), ('pmu', 'PMU')]:
                    columns = mapping(kind)
                    prefix = 'Device'
                    if kind == 'turbine':
                        columns.update(mapping('turbine_equipment'))
                        columns.update(mapping('turbine_potential'))
                        prefix = 'Turbine'
                    archive.writestr(f'{prefix}_Data_Kelmarsh_{device}_2022.csv',
                                     '# Date and time,' + ','.join(columns) +
                                     '\n2022-01-01 00:00:00' + ',1' * len(columns) + '\n')
                archive.writestr('Status_Kelmarsh_1_2022.csv',
                                 'Timestamp start,Timestamp end,Status,Code,Message,Comment,Service contract category,IEC category\n'
                                 '2022-01-01 00:00:00,-,Stop,111,Test,,,\n')
            assert load(db, path) == 4
            assert db.execute('SELECT count(*) FROM events WHERE ended_at IS NULL').fetchone() == (1,)
            assert db.execute('SELECT power_kw FROM turbine_measurements').fetchone() == (1.0,)
            assert db.execute('SELECT generator_rpm FROM turbine_measurements').fetchone() == (1,)
            db.execute('UPDATE turbine_measurements SET power_kw = 9, generator_rpm = NULL')
            backfill(db, path, 1, mapping('turbine_equipment'))
            assert db.execute(
                'SELECT power_kw, generator_rpm FROM turbine_measurements'
            ).fetchone() == (9, 1)
            db.execute("UPDATE turbine_measurements SET generator_rpm=7, potential_kw=NULL")
            backfill(db, path, 1, mapping('turbine_potential'))
            assert db.execute("""
                SELECT power_kw, generator_rpm, theoretical_kwh, potential_kw, learned_pc_kw,
                       reference_kw, primary_reference_kw, secondary_reference_kw,
                       performance_potential_kw FROM turbine_measurements
            """).fetchone() == (9, 7, 1, 1, 1, 1, 1, 1, 1)
            assert db.execute('SELECT count(*) FROM events').fetchone() == (1,)
            assert db.execute(
                "SELECT to_regclass('turbine_loss_facts')"
            ).fetchone() == (None,)
            try:
                with db.transaction():
                    backfill(db, path, 2, mapping('turbine_potential'))
            except ValueError:
                pass
            else:
                raise AssertionError('incomplete backfill accepted')
            try:
                with db.transaction():
                    load(db, path)
            except psycopg.errors.UniqueViolation:
                pass
            else:
                raise AssertionError('duplicate key accepted')
        assert db.execute(
            'SELECT expected, present, observed_mwh, capacity_factor FROM turbine_monthly_facts'
        ).fetchone() == (4464, 1, 0.001, None)
        db.execute("""
            INSERT INTO turbine_measurements (device_id, measured_at, export_kwh)
            SELECT '1', ts, 205 FROM generate_series(
                '2024-02-01'::timestamptz, '2024-02-29 23:50'::timestamptz,
                interval '10 minutes'
            ) AS ts
        """)
        db.execute("SET LOCAL TIME ZONE 'America/Los_Angeles'")
        assert db.execute("""
            SELECT expected, capacity_factor FROM turbine_monthly_facts
            WHERE start_utc = '2024-02-01 00:00+00'
        """).fetchone() == (4176, 0.6)
        db.execute("UPDATE turbine_measurements SET export_kwh = NULL")
        assert db.execute("""
            SELECT count(observed_mwh), count(capacity_factor) FROM turbine_monthly_facts
        """).fetchone() == (0, 0)
    print('PostgreSQL OK')


def check_core() -> None:
    """Проверить границы, NULL и режим чтения на временной таблице."""
    engine = create_engine('postgresql+psycopg://', creator=connect)
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("""
                CREATE TEMP TABLE turbine_measurements (
                    device_id text, measured_at timestamptz,
                    power_kw double precision, lost_kwh double precision
                )
            """)
            conn.exec_driver_sql("""
                INSERT INTO pg_temp.turbine_measurements VALUES
                    ('1', '2022-01-01 00:10+00', 2, 1),
                    ('1', '2022-01-01 00:00+00', 0, NULL),
                    ('2', '2022-01-01 00:00+00', 3, 4)
            """)
        start = datetime(2022, 1, 1, tzinfo=UTC)
        scope = Scope('1', Period(start, start + timedelta(minutes=10)))
        metrics = [
            Metric('turbine_measurements.power_kw', scope, 600),
            Metric('turbine_measurements.lost_kwh', scope, 600),
        ]
        with read_snapshot(engine) as conn:
            assert conn.get_isolation_level() == 'REPEATABLE READ'
            assert conn.exec_driver_sql('SHOW transaction_read_only').scalar_one() == 'on'
            assert conn.execute(turbine_query(metrics)).all() == [('1', start, 0, None)]
    finally:
        engine.dispose()
    print('SQLAlchemy Core OK')


if __name__ == '__main__':
    with connect() as connection:
        run(connection)
    check_core()
