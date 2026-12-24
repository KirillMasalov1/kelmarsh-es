"""Подключение рабочего процесса, паспорта устройств и пакетное чтение измерений и событий."""

import re
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from functools import cache

import psycopg
from database.importer.load import mapping
from database.importer.main import connect
from knowledge.schema import PASSPORT, header_unit
from sqlalchemy import DateTime, Float, Select, String, column, create_engine, func, select, table
from sqlalchemy import text
from sqlalchemy.sql.selectable import TableClause
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import SQLAlchemyError

from .features import Event
from .domain import (
    ContractError, Coverage, Fact, FleetPower, Frame, Metric, Period, Point, Property, Quality, Scope,
    JournalEntry, JournalPage, Series, SeriesSummary, Source, StorageError,
)

_PASSPORT_FILE = 'Kelmarsh_WT_static.csv'
_PASSPORT_MIGRATION = '001_devices.sql'
_SCADA_ARCHIVE = re.compile(r'Kelmarsh_SCADA_(\d{4})_')
# Паспорт парка берётся из БЗ, остальные поля читаются из devices и turbines.
_PASSPORT = {key: spec for key, spec in PASSPORT.items() if spec[0] != 'Farm'}
_DEVICES = table('devices', column('device_id', String), *(
    column(key.split('.')[1]) for key in _PASSPORT if key.startswith('devices.')))
_PASSPORTS = table('turbines', column('device_id', String), *(
    column(key.split('.')[1]) for key in _PASSPORT if key.startswith('turbines.')))
_PASSPORT_COLUMNS = tuple(
    (_DEVICES if key.startswith('devices.') else _PASSPORTS).c[key.split('.')[1]]
    for key in _PASSPORT
)
_IMPORTS = table('imports', column('source_file', String), column('checksum', String))
_MIGRATIONS = table('migrations', column('name', String), column('sha256', String))
_MARKERS = {
    group: table(name, column('source_file', String))
    for group, name in (('turbine_equipment', 'equipment_imports'),
                        ('turbine_potential', 'potential_imports'))
}


@contextmanager
def read_snapshot(engine: Engine) -> Iterator[Connection]:
    """Открыть единый снимок PostgreSQL для всех порций анализа.

    Args:
        engine: Пул соединений SQLAlchemy.

    Yields:
        Соединение с единым снимком на время работы контекстного менеджера.

    Raises:
        StorageError: БД недоступна или отклонила запрос. ContractError из тела проходит без замены.
    """
    try:
        with engine.connect() as conn:
            conn.execution_options(isolation_level='REPEATABLE READ', archive_cache={})
            with conn.begin():
                conn.exec_driver_sql('SET TRANSACTION READ ONLY')
                conn.exec_driver_sql("SET LOCAL TIME ZONE 'UTC'")
                yield conn
    except SQLAlchemyError as error:
        raise StorageError('База данных недоступна или отклонила запрос') from error


def turbine_query(metrics: Sequence[Metric]) -> Select:
    """Собрать запрос одной порции без заполнения отсутствующих окон.

    Args:
        metrics: Запрошенные показатели одной порции.

    Returns:
        Запрос SQLAlchemy для выбранных показателей.

    Raises:
        ContractError: Каналы, области или шаги измерений несовместимы.
    """
    if not metrics:
        raise ContractError('Пустой пакет измерений')
    scope = metrics[0].scope
    start, end = scope.period.start, scope.period.end
    for bound in (start, end):
        if bound.utcoffset() != timedelta(0) or bound.minute % 10 or (
            bound.second or bound.microsecond
        ):
            raise ContractError('Ожидаются границы десятиминутных окон UTC')
    if start >= end:
        raise ContractError('Период должен иметь положительную длительность')
    table_name = metrics[0].key.partition('.')[0]
    if metrics[0].key not in _channel_metadata():
        raise ContractError('Неизвестный канал')
    measurements = _measurement_table(table_name)
    for metric in metrics:
        if metric.scope != scope or metric.step_seconds != 600:
            raise ContractError('Пакет требует общей области и шага 600 секунд')
        if metric.key not in _channel_metadata() or not metric.key.startswith(table_name + '.'):
            raise ContractError(f'Несовместимое измерение {metric.key}')
    keys = dict.fromkeys(metric.key for metric in metrics)
    columns = measurements.c
    return (
        select(columns.device_id, columns.measured_at, *(columns[key.split('.')[1]] for key in keys))
        .where(
            columns.device_id == scope.object_id,
            columns.measured_at >= start,
            columns.measured_at < end,
        )
        .order_by(columns.measured_at)
    )


def read_assets(connection: Connection) -> tuple[Frame, ...]:
    """Прочитать паспорта устройств с единицами и источниками без рядов SCADA.

    Возвращает по фрейму-экземпляру на устройство. Свойства без значения в БД
    не создаются. Дата ввода записывается текстом YYYY-MM-DD, парк берётся из БЗ.
    Источник турбины — загруженный Kelmarsh_WT_static.csv с контрольной суммой,
    остальных устройств — применённая миграция справочника.

    Args:
        connection: Соединение с PostgreSQL в текущем снимке.

    Returns:
        Паспорта объектов с характеристиками и источниками.

    Raises:
        StorageError: для паспортов нет записи об импорте или миграции.
    """
    versions = {
        _PASSPORT_FILE: connection.execute(
            select(_IMPORTS.c.checksum).where(_IMPORTS.c.source_file == _PASSPORT_FILE)
        ).scalar(),
        _PASSPORT_MIGRATION: connection.execute(
            select(_MIGRATIONS.c.sha256).where(_MIGRATIONS.c.name == _PASSPORT_MIGRATION)
        ).scalar(),
    }
    if None in versions.values():
        raise StorageError('Паспорта устройств не имеют записи об импорте')
    rows = connection.execute(
        select(_DEVICES.c.device_id, _PASSPORTS.c.device_id.label('turbine_id'), *_PASSPORT_COLUMNS)
        .select_from(_DEVICES.outerjoin(_PASSPORTS, _DEVICES.c.device_id == _PASSPORTS.c.device_id))
        .order_by(_DEVICES.c.device_id)
    ).all()
    frames = []
    for device_id, turbine_id, *values in rows:
        name = _PASSPORT_FILE if turbine_id else _PASSPORT_MIGRATION
        properties = []
        for (key, (_, _, unit)), value in zip(_PASSPORT.items(), values, strict=True):
            if value is None:
                continue
            field = key.split('.')[1]
            properties.append(Property(
                field, value.isoformat() if isinstance(value, date) else value, unit,
                Source(name, versions[name], f'{key}#{device_id}'),
            ))
        frames.append(Frame(device_id, 'instance', (), tuple(properties)))
    return tuple(frames)


@cache
def _channel_metadata() -> dict[str, tuple[str, str | None]]:
    """Связать каналы турбин, счётчика и PMU с картами импорта и единицами CSV."""
    channels = {}
    for group in ('turbine', 'turbine_equipment', 'turbine_potential', 'meter', 'pmu'):
        table_name = group.partition('_')[0] + '_measurements'
        for header, column_name in mapping(group).items():
            channels[f'{table_name}.{column_name}'] = group, header_unit(header)
    return channels


@cache
def _measurement_table(table_name: str) -> TableClause:
    """Разрешить только столбцы из проверенных карт импорта измерений."""
    return table(
        table_name, column('device_id', String),
        column('measured_at', DateTime(timezone=True)),
        *(column(key.split('.')[1], Float) for key in _channel_metadata()
          if key.startswith(table_name + '.')),
    )


def _read_scada_archives(connection: Connection) -> dict[str, tuple[int, str]]:
    """Прочитать загруженные годовые архивы SCADA: файл → (год, контрольная сумма)."""
    cache = connection.get_execution_options().get('archive_cache', {})
    if 'scada' in cache:
        return cache['scada']
    archives = {}
    instruments = {}
    for file_name, checksum in connection.execute(
        select(_IMPORTS.c.source_file, _IMPORTS.c.checksum)
    ):
        match = _SCADA_ARCHIVE.match(file_name)
        if match:
            archives[file_name] = int(match[1]), checksum
        elif file_name.startswith('Kelmarsh_Grid_Meter_'):
            instruments['meter'] = (file_name, checksum)
        elif file_name.startswith('Kelmarsh_PMU_'):
            instruments['pmu'] = (file_name, checksum)
    cache['instruments'] = instruments
    cache['scada'] = archives
    return archives


def imported_years(connection: Connection) -> tuple[int, ...]:
    """Вернуть годы загруженных архивов SCADA в хронологическом порядке."""
    return tuple(sorted({year for year, _ in _read_scada_archives(connection).values()}))


def _read_completed_imports(connection: Connection) -> dict[str, set[str]]:
    """Прочитать архивы с отметкой об окончании импорта для групп полей."""
    cache = connection.get_execution_options().get('archive_cache', {})
    if 'finished' in cache:
        return cache['finished']
    cache['finished'] = {
        group: set(connection.execute(select(marker.c.source_file)).scalars())
        for group, marker in _MARKERS.items()
    }
    return cache['finished']


def _map_channel_sources(
    archives: Mapping[str, tuple[int, str]], finished: Mapping[str, set[str]],
    keys: Sequence[str], object_id: str,
) -> dict[str, dict[int, Source]]:
    """Привязать к каждому каналу источники его загруженных годовых архивов.

    Поля оборудования и оценок поставщика считаются загруженными только при
    отметке об окончании их импорта для того же архива.

    Args:
        archives: Сведения о годовых архивах SCADA.
        finished: Завершённые импорты по источникам.
        keys: Ключи каналов в порядке запроса.
        object_id: Идентификатор объекта в каталоге.

    Returns:
        Источники по каналу и году.
    """
    sources: dict[str, dict[int, Source]] = {}
    for key in keys:
        group = _channel_metadata()[key][0]
        sources[key] = {
            year: Source(file_name, checksum, f'{key}#{object_id}')
            for file_name, (year, checksum) in archives.items()
            if group not in finished or file_name in finished[group]
        }
    return sources


def read_events(connection: Connection, scope: Scope) -> tuple[tuple[Event, Source], ...]:
    """Выбрать пересечения закрытых событий и начала открытых с исходной строкой.

    Args:
        connection: Соединение с PostgreSQL в текущем снимке.
        scope: Объект и полуоткрытый период [start, end) в UTC.

    Returns:
        События с источниками, пересекающие период.

    Raises:
        StorageError: Неизвестна версия источника журнала событий.
    """
    query = text("""
        SELECT device_id, started_at, ended_at, status, code, message, source_file, source_row
        FROM events
        WHERE device_id = :device AND started_at < :end
          AND (started_at >= :start OR ended_at > :start)
        ORDER BY started_at, source_file, source_row
    """)
    archives = {year: Source(name, checksum, 'imports')
                for name, (year, checksum) in _read_scada_archives(connection).items()}
    rows = connection.execute(query, {
        'device': scope.object_id, 'start': scope.period.start, 'end': scope.period.end,
    })
    events = []
    instruments = connection.get_execution_options().get('archive_cache', {}).get('instruments', {})
    for device, start, end, status, code, message, filename, number in rows:
        # Событие может начаться до границы года исходного файла.
        if device in ('Grid_Meter', 'PMU'):
            group = 'meter' if device == 'Grid_Meter' else 'pmu'
            archive = Source(*instruments[group], 'imports') if group in instruments else None
        else:
            match = re.search(r'_(\d{4})-01-01_', filename)
            archive = archives.get(int(match[1])) if match else None
        if archive is None:
            raise StorageError('Неизвестная версия журнала событий')
        source = Source(archive.name, archive.version, f'{filename}#{number}')
        events.append((Event(device, start, end, status, code, message), source))
    return tuple(events)


def _loaded_instrument_period(connection: Connection, scope: Scope, key: str) -> Period | None:
    """Ограничить источник прибора фактическими метками в текущем снимке.

    Args:
        connection: Соединение с PostgreSQL в текущем снимке.
        scope: Объект и полуоткрытый период [start, end) в UTC.
        key: Ключ измеряемого канала.

    Returns:
        Границы загруженных измерений прибора или None при отсутствии.
    """
    group = _channel_metadata()[key][0]
    if group not in ('meter', 'pmu'):
        return None

    cache = connection.get_execution_options().get('archive_cache', {})
    identity = (group, scope.object_id)
    if identity not in cache:
        readings = _measurement_table(key.partition('.')[0])
        timestamp = readings.c.measured_at
        bounds = select(func.min(timestamp), func.max(timestamp)).where(
            readings.c.device_id == scope.object_id
        )
        first, last = connection.execute(bounds).one()
        cache[identity] = Period(first, last + timedelta(minutes=10)) if first else None
    return cache[identity]


def window_facts(
    scope: Scope, keys: Sequence[str], rows: Sequence[Sequence],
    sources: Mapping[str, Mapping[int, Source]],
    loaded: Period | None = None,
) -> tuple[Fact, ...]:
    """Построить по факту на канал и десятиминутное окно периода [start, end).

    Args:
        scope: Турбина и период, границы окон лежат на сетке UTC.
        keys: Ключи каналов в порядке столбцов rows после device_id и measured_at.
        rows: Строки измерений, уже ограниченные периодом.
        sources: Для канала и календарного года UTC источник загруженного архива.
        loaded: Границы фактической загрузки для многолетнего файла прибора.

    Returns:
        Факты по каналам в порядке keys, внутри канала по времени. Нуль остаётся
        VALID. NULL и отсутствующая строка в загруженном году дают MISSING.
        Год без архива даёт NOT_LOADED без источников. Окно с двумя строками
        или с меткой не на его начале даёт SUSPECT без значения.
    """
    start, end = scope.period.start, scope.period.end
    step = timedelta(seconds=600)
    by_window = defaultdict(list)
    for row in rows:
        by_window[(row[1] - start) // step].append(row)
    windows = [
        Scope(scope.object_id, Period(start + number * step, start + (number + 1) * step))
        for number in range((end - start) // step)
    ]
    full, empty = Coverage(1, 1, 1), Coverage(1, 0, 0)
    facts = []
    for offset, key in enumerate(keys, start=2):
        unit = _channel_metadata()[key][1]
        for index, window in enumerate(windows):
            moment = window.period.start
            origin = sources[key].get(moment.year)
            if loaded and not loaded.start <= moment < loaded.end:
                origin = None
            found = by_window.get(index, ())
            value = None
            if origin is None:
                quality, coverage = Quality.NOT_LOADED, empty
            elif len(found) > 1 or (found and found[0][1] != moment):
                present = int(any(row[offset] is not None for row in found))
                quality, coverage = Quality.SUSPECT, Coverage(1, present, 0)
            elif found and found[0][offset] is not None:
                value, quality, coverage = float(found[0][offset]), Quality.VALID, full
            else:
                quality, coverage = Quality.MISSING, empty
            facts.append(Fact(
                f'{scope.object_id}:{key}:{moment.isoformat()}', window, key, value, unit,
                quality, coverage, () if origin is None else (origin,), None,
            ))
    return tuple(facts)


def read_facts(connection: Connection, metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
    """Прочитать совместимые метрики одной порции, различая пропуск и незагруженное окно.

    У всех метрик общая таблица, объект и период. Контракт пакета проверяет
    turbine_query до обращения к БД. Повтор одного ключа не удваивает факты.
    Для каждого канала возвращается факт на каждое десятиминутное окно.

    Args:
        connection: Соединение с PostgreSQL в текущем снимке.
        metrics: Запрошенные показатели одной порции.

    Returns:
        Факты по каналам и окнам с признаками качества.

    Raises:
        ContractError: пакет не соответствует контракту turbine_query.
    """
    query = turbine_query(metrics)
    keys = tuple(dict.fromkeys(metric.key for metric in metrics))
    scope = metrics[0].scope
    rows = connection.execute(query).all()
    sources = _map_channel_sources(
        _read_scada_archives(connection), _read_completed_imports(connection), keys, scope.object_id,
    )
    instruments = connection.get_execution_options().get('archive_cache', {}).get('instruments', {})
    loaded = _loaded_instrument_period(connection, scope, keys[0])
    for key in keys:
        group, _ = _channel_metadata()[key]
        if group in ('meter', 'pmu'):
            sources[key] = {}
            if loaded and group in instruments:
                filename, checksum = instruments[group]
                # Вспомогательные архивы охватывают несколько лет.
                source = Source(filename, checksum, f'{key}#{scope.object_id}')
                for year in range(scope.period.start.year, scope.period.end.year + 1):
                    sources[key][year] = source
    return window_facts(scope, keys, rows, sources, loaded)


def series_step(period: Period, limit: int = 360) -> timedelta:
    """Подобрать шаг графика: кратный десяти минутам и не более limit отрезков.

    Args:
        period: Полуоткрытое окно [start, end) в UTC.
        limit: Максимальное число точек на графике.

    Returns:
        Шаг графика, кратный десяти минутам.
    """
    base = timedelta(seconds=600)
    windows = (period.end - period.start) // base
    return base * max(1, -(-windows // limit))


def series_points(
    period: Period, step: timedelta, rows: Mapping[datetime, tuple], years: Sequence[int],
    loaded: Period | None = None,
) -> tuple[Point, ...]:
    """Разложить агрегаты по сетке периода, не заполняя пропуски значениями.

    Args:
        period: Окно [start, end) на десятиминутной сетке UTC.
        step: Длина отрезка графика, последний отрезок может быть короче.
        rows: Начало отрезка → (среднее, минимум, максимум, число значений).
        years: Годы с загруженным архивом канала.
        loaded: Интервал загруженных меток прибора, если известен.

    Returns:
        Точки в порядке времени с качеством и количеством измерений.
    """
    points = []
    start = period.start
    while start < period.end:
        expected = (min(start + step, period.end) - start) // timedelta(seconds=600)
        value, minimum, maximum, count = rows.get(start, (None, None, None, 0))
        if count:
            quality = Quality.VALID if count >= expected else Quality.PARTIAL
        else:
            covered = start.year in years
            if loaded:
                covered = covered and start < loaded.end and min(start + step, period.end) > loaded.start
            quality = Quality.MISSING if covered else Quality.NOT_LOADED
        points.append(Point(start, value, minimum, maximum, count, quality))
        start += step
    return tuple(points)


def read_fleet_power(connection: Connection, period: Period) -> tuple[FleetPower, ...]:
    """Получить средние по турбинам за [start, end) UTC, включая машины без измерений.

    Args:
        connection: Соединение с PostgreSQL в текущем снимке.
        period: Полуоткрытое окно [start, end) в UTC.

    Returns:
        Средняя мощность в кВт и покрытие по машинам.
    """
    readings = _measurement_table('turbine_measurements')
    device = _PASSPORTS.c.device_id
    power = readings.c.power_kw
    within_period = (
        (readings.c.device_id == device)
        & (readings.c.measured_at >= period.start)
        & (readings.c.measured_at < period.end)
    )
    query = (
        select(device, func.avg(power), func.count(power))
        .select_from(_PASSPORTS.outerjoin(readings, within_period))
        .group_by(device)
        .order_by(device)
    )
    expected = (period.end - period.start) // timedelta(minutes=10)
    return tuple(FleetPower(device_id, mean, count, expected)
                 for device_id, mean, count in connection.execute(query))


def read_series(connection: Connection, scope: Scope, keys: Sequence[str]) -> tuple[Series, ...]:
    """Прочитать средние, минимумы и максимумы каналов одного устройства по отрезкам.

    Args:
        connection: Соединение с PostgreSQL в текущем снимке.
        scope: Объект и полуоткрытый период [start, end) в UTC.
        keys: Ключи каналов в порядке запроса.

    Returns:
        Ряды с агрегатами по отрезкам и итогами за период.

    Raises:
        ContractError: неизвестный канал.
    """
    if any(key not in _channel_metadata() for key in keys):
        raise ContractError('Неизвестный канал')
    step = series_step(scope.period)
    sources = _map_channel_sources(
        _read_scada_archives(connection), _read_completed_imports(connection), keys, scope.object_id,
    )
    instruments = connection.get_execution_options().get('archive_cache', {}).get('instruments', {})
    result = []
    for key in keys:
        group, unit = _channel_metadata()[key]
        table_name, _, name = key.partition('.')
        measurements = _measurement_table(table_name)
        value = measurements.c[name]
        bucket = func.date_bin(step, measurements.c.measured_at, scope.period.start)
        query = (
            select(bucket, func.avg(value), func.min(value), func.max(value), func.count(value))
            .where(
                measurements.c.device_id == scope.object_id,
                measurements.c.measured_at >= scope.period.start,
                measurements.c.measured_at < scope.period.end,
            )
            .group_by(func.rollup(bucket))
        )
        rows = {start: tuple(rest) for start, *rest in connection.execute(query)}
        # ROLLUP возвращает итог по исходным измерениям с пустой меткой.
        summary = SeriesSummary(*rows.pop(None))
        years = set(sources[key])
        loaded = _loaded_instrument_period(connection, scope, key)
        if group in ('meter', 'pmu'):
            years = set(range(loaded.start.year, loaded.end.year + 1)) if loaded and group in instruments else set()
        result.append(Series(
            key, unit, int(step.total_seconds()),
            series_points(scope.period, step, rows, years, loaded), summary,
        ))
    return tuple(result)


def _connect_postgres() -> psycopg.Connection:
    """Подключиться по настройкам .env, не раскрывая их в тексте ошибки.

    Raises:
        StorageError: Отсутствуют параметры подключения к базе.
    """
    try:
        return connect()
    except (OSError, KeyError) as error:
        raise StorageError('Не заданы параметры подключения к БД') from error


def worker_database() -> Engine:
    """Создать локальный SQLAlchemy Engine с psycopg для рабочего процесса.

    Подключение открывается при первом запросе. Недоступная БД даёт
    StorageError в read_snapshot, а проверка перед выдачей заменяет оборванные соединения.
    """
    return create_engine('postgresql+psycopg://', creator=_connect_postgres, pool_pre_ping=True)


def read_journal(engine: Engine, devices: tuple[str, ...], period: Period,
                 search: str, page: int) -> JournalPage:
    """Прочитать до 30 записей по времени начала с устойчивым порядком при совпадениях.

    Учитываем пересечения с периодом UTC. Для событий без окончания
    проверяем лишь начало. Поиск буквальный, по всем страницам журнала.

    Args:
        engine: Пул соединений SQLAlchemy.
        devices: Идентификаторы устройств для отбора записей.
        period: Полуоткрытое окно [start, end) в UTC.
        search: Строка поиска по журналу.
        page: Номер страницы, начиная с нуля.

    Returns:
        Страница записей с признаком наличия следующей страницы.
    """
    query = text("""
        SELECT device_id, started_at, ended_at, status, code, message
        FROM events
        WHERE device_id = ANY(:devices) AND started_at < :end
          AND (started_at >= :start OR ended_at > :start)
          AND strpos(lower(concat_ws(' ', device_id, status, code, message)), lower(:search)) > 0
        ORDER BY started_at, id
        LIMIT 31 OFFSET :offset
    """)
    with read_snapshot(engine) as connection:
        rows = connection.execute(query, {
            'devices': list(devices), 'start': period.start, 'end': period.end,
            'search': search, 'offset': page * 30,
        }).all()
    return JournalPage(tuple(JournalEntry(*row) for row in rows[:30]), len(rows) > 30)
