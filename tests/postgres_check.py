"""Integration check in a temporary schema, rolled back even on success."""
import tempfile
from typing import Any
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
from sqlalchemy import create_engine, event

from backend.catalog import build_catalog
from backend.domain import Fact, Metric, Period, Quality, Scope, Source, StorageError
from backend.postgres_facts import read_assets, read_facts, read_snapshot, turbine_query
from knowledge.loader import load_bundle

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


def check_facts() -> None:
    """Проверить паспорта и факты на временных таблицах с различием нуля, пропуска и источника."""
    engine = create_engine('postgresql+psycopg://', creator=connect)
    try:
        with engine.begin() as conn:
            for statement in (
                'CREATE TEMP TABLE devices (device_id text, kind text, title text)',
                """CREATE TEMP TABLE turbines (
                    device_id text, farm text, alias text, serial_number text, manufacturer text,
                    model text, country text, commissioned date, rated_kw real, height_m real,
                    diameter_m real, elevation_m real, latitude double precision,
                    longitude double precision)""",
                'CREATE TEMP TABLE migrations (name text, sha256 text)',
                'CREATE TEMP TABLE imports (source_file text, checksum text)',
                'CREATE TEMP TABLE equipment_imports (source_file text)',
                'CREATE TEMP TABLE potential_imports (source_file text)',
                """CREATE TEMP TABLE turbine_measurements (
                    device_id text, measured_at timestamptz, power_kw double precision,
                    potential_kw double precision, lost_kwh double precision,
                    downtime_kwh double precision, performance_kwh double precision,
                    curtailment_kwh double precision, theoretical_kwh double precision)""",
                "INSERT INTO pg_temp.devices VALUES ('1', 'turbine', 'Kelmarsh 1'), "
                "('Grid_Meter', 'meter', 'Kelmarsh Grid Meter')",
                "INSERT INTO pg_temp.turbines (device_id, farm, manufacturer, model, commissioned, "
                "rated_kw, height_m) VALUES ('1', 'Kelmarsh', 'Senvion', 'MM92', '2016-04-15', "
                "2050, 78.5)",
                "INSERT INTO pg_temp.migrations VALUES ('001_devices.sql', 'migration-sum')",
                "INSERT INTO pg_temp.imports VALUES ('Kelmarsh_WT_static.csv', 'static-sum'), "
                "('Kelmarsh_SCADA_2022_4457.zip', 'sum-2022'), "
                "('Kelmarsh_SCADA_2021_4456.zip', 'sum-2021')",
                "INSERT INTO pg_temp.potential_imports VALUES ('Kelmarsh_SCADA_2022_4457.zip')",
                """INSERT INTO pg_temp.turbine_measurements (device_id, measured_at, power_kw,
                       potential_kw, lost_kwh) VALUES
                    ('1', '2022-01-01 00:00+00', 0, 4, NULL),
                    ('1', '2022-01-01 00:20+00', 7, 9, 2),
                    ('2', '2022-01-01 00:10+00', 99, 99, 99)""",
            ):
                conn.exec_driver_sql(statement)
        with read_snapshot(engine) as conn:
            assets = read_assets(conn)
        assert [frame.id for frame in assets] == ['1', 'Grid_Meter'], assets
        turbine, meter = assets
        values = {prop.key: (prop.value, prop.unit) for prop in turbine.properties}
        assert values == {
            'title': ('Kelmarsh 1', None), 'kind': ('turbine', None),
            'manufacturer': ('Senvion', None), 'model': ('MM92', None),
            'commissioned': ('2016-04-15', None), 'rated_kw': (2050.0, 'kW'),
            'height_m': (78.5, 'm'),
        }, values
        assert turbine.properties[0].source == Source(
            'Kelmarsh_WT_static.csv', 'static-sum', 'devices.title#1')
        assert {prop.key for prop in meter.properties} == {'title', 'kind'}
        assert meter.properties[0].source == Source(
            '001_devices.sql', 'migration-sum', 'devices.title#Grid_Meter')
        catalog = build_catalog(load_bundle(), assets)
        assert catalog.classes('1') == ('MM92', 'Turbine', 'Device')
        assert catalog.classes('Grid_Meter') == ('GridMeter', 'Device')

        def read(start: datetime, minutes: int, *names: str) -> tuple[Fact, ...]:
            scope = Scope('1', Period(start, start + timedelta(minutes=minutes)))
            metrics = [Metric(f'turbine_measurements.{name}', scope, 600) for name in names]
            with read_snapshot(engine) as conn:
                return read_facts(conn, tuple(metrics))

        start = datetime(2022, 1, 1, tzinfo=UTC)
        facts = read(start, 30, 'power_kw', 'lost_kwh', 'potential_kw')
        assert [(fact.quality, fact.value) for fact in facts] == [
            (Quality.VALID, 0.0), (Quality.MISSING, None), (Quality.VALID, 7.0),
            (Quality.MISSING, None), (Quality.MISSING, None), (Quality.VALID, 2.0),
            (Quality.VALID, 4.0), (Quality.MISSING, None), (Quality.VALID, 9.0),
        ], facts
        assert facts[0].unit == 'kW' and facts[3].unit == 'kWh'
        assert facts[0].sources == (Source(
            'Kelmarsh_SCADA_2022_4457.zip', 'sum-2022', 'turbine_measurements.power_kw#1'),)
        # 2021 загружен без оценок поставщика, 2020 не загружен совсем.
        edge = read(datetime(2021, 12, 31, 23, 50, tzinfo=UTC), 20, 'power_kw', 'potential_kw')
        assert [(fact.quality, fact.value) for fact in edge] == [
            (Quality.MISSING, None), (Quality.VALID, 0.0),
            (Quality.NOT_LOADED, None), (Quality.VALID, 4.0),
        ], edge
        absent = read(datetime(2020, 1, 1, tzinfo=UTC), 10, 'power_kw')
        assert [(fact.quality, fact.value, fact.sources) for fact in absent] == [
            (Quality.NOT_LOADED, None, ())]
        # Состояние импорта переиспользуется в снимке, но не между снимками.
        statements: list[str] = []

        def count_queries(
            connection: Any, cursor: Any, statement: str, parameters: Any,
            context: Any, executemany: bool,
        ) -> None:
            """Считать SELECT служебных таблиц независимо от размера порции."""
            statements.append(statement)

        event.listen(engine, 'before_cursor_execute', count_queries)
        try:
            with read_snapshot(engine) as conn:
                for device in ('1', '2'):
                    scope = Scope(device, Period(start, start + timedelta(minutes=10)))
                    read_facts(conn, (Metric('turbine_measurements.power_kw', scope, 600),))
            for name in ('imports', 'equipment_imports', 'potential_imports'):
                assert sum(f'FROM {name}' in statement for statement in statements) == 1
            with engine.begin() as conn:
                conn.exec_driver_sql('DELETE FROM pg_temp.potential_imports')
            assert read(start, 10, 'potential_kw')[0].quality == Quality.NOT_LOADED
        finally:
            event.remove(engine, 'before_cursor_execute', count_queries)

        # Чужая турбина не попадает в выборку.
        other = Scope('2', Period(start, start + timedelta(minutes=30)))
        with read_snapshot(engine) as conn:
            rows = read_facts(conn, (Metric('turbine_measurements.power_kw', other, 600),))
        assert [fact.value for fact in rows] == [None, 99.0, None], rows

        try:
            with read_snapshot(engine) as conn:
                conn.exec_driver_sql('SELECT * FROM no_such_table')
        except StorageError:
            pass
        else:
            raise AssertionError('Ошибка БД не преобразована')
        with engine.begin() as conn:
            conn.exec_driver_sql("DELETE FROM pg_temp.imports WHERE source_file = 'Kelmarsh_WT_static.csv'")
        try:
            with read_snapshot(engine) as conn:
                read_assets(conn)
        except StorageError:
            pass
        else:
            raise AssertionError('Паспорта без записи об импорте приняты')
    finally:
        engine.dispose()
    print('Facts OK')


if __name__ == '__main__':
    with connect() as connection:
        run(connection)
    check_core()
    check_facts()
