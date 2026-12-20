"""Пакетные запросы измерений F02 через SQLAlchemy Core."""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import timedelta

from sqlalchemy import DateTime, Float, Select, String, column, select, table
from sqlalchemy.engine import Connection, Engine

from .domain import ContractError, Fact, Frame, Metric

_FIELDS = (
    'power_kw', 'potential_kw', 'lost_kwh', 'downtime_kwh',
    'performance_kwh', 'curtailment_kwh', 'theoretical_kwh',
)
_TURBINE = table(
    'turbine_measurements',
    column('device_id', String),
    column('measured_at', DateTime(timezone=True)),
    *(column(name, Float) for name in _FIELDS),
)
_COLUMNS = {f'{_TURBINE.name}.{name}': _TURBINE.c[name] for name in _FIELDS}


@contextmanager
def read_snapshot(engine: Engine) -> Iterator[Connection]:
    """Открыть единый снимок PostgreSQL для всех порций анализа."""
    with engine.connect() as conn:
        conn.execution_options(isolation_level='REPEATABLE READ')
        with conn.begin():
            conn.exec_driver_sql('SET TRANSACTION READ ONLY')
            conn.exec_driver_sql("SET LOCAL TIME ZONE 'UTC'")
            yield conn


def turbine_query(metrics: Sequence[Metric]) -> Select:
    """Собрать запрос одной порции без заполнения отсутствующих окон."""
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
    for metric in metrics:
        if metric.scope != scope or metric.step_seconds != 600:
            raise ContractError('Пакет требует общей области и шага 600 секунд')
        if metric.key not in _COLUMNS:
            raise ContractError(f'Неизвестное измерение F02 {metric.key}')
    keys = dict.fromkeys(metric.key for metric in metrics)
    columns = _TURBINE.c
    return (
        select(columns.device_id, columns.measured_at, *(_COLUMNS[k] for k in keys))
        .where(
            columns.device_id == scope.object_id,
            columns.measured_at >= start,
            columns.measured_at < end,
        )
        .order_by(columns.measured_at)
    )


def read_assets(connection: Connection) -> tuple[Frame, ...]:
    """Прочитать паспорта устройств с единицами и источниками без рядов SCADA."""
    raise NotImplementedError('Паспорта устройств')


def read_facts(connection: Connection, metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
    """Прочитать совместимые метрики одной порции, различая пропуск и незагруженное окно."""
    raise NotImplementedError('Пакетное чтение фактов')


def worker_database() -> Engine:
    """Создать локальный SQLAlchemy Engine с psycopg для рабочего процесса."""
    raise NotImplementedError('Подключение обработчика к PostgreSQL')
