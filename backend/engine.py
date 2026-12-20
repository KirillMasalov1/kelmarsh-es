"""Этапы одной экспертизы в рабочем процессе."""

from collections.abc import Callable
from functools import partial

from sqlalchemy.engine import Engine

from .catalog import Catalog
from .domain import Analysis, Check, Fact, Memory, Metric, Report, Request, Rule
from .explanation import explain
from .postgres_facts import read_facts, read_snapshot

FactReader = Callable[[tuple[Metric, ...]], tuple[Fact, ...]]


def plan_checks(request: Request, catalog: Catalog) -> tuple[Check, ...]:
    """Проверить объект и режим, выбрать доступные цели и обязательные подцели."""
    raise NotImplementedError('План проверок')


def missing_inputs(check: Check, rule: Rule, memory: Memory) -> tuple[Metric, ...]:
    """Выбрать внешние измерения для текущей порции с учётом уже полученных фактов."""
    raise NotImplementedError('План чтения')


def infer(checks: tuple[Check, ...], catalog: Catalog, read: FactReader) -> Memory:
    """Обработать очередь проверок в пределах одного запуска.

    Запрашивать порции через read, вычислять производные факты и применять
    RuleEvaluator. Исключать повторные проверки, сохранять обе стороны
    конфликта и ограничивать вывод при нехватке данных.
    """
    raise NotImplementedError('Механизм вывода')


def run_analysis(request: Request, catalog: Catalog, database: Engine) -> Report:
    """Выполнить план в едином снимке, освободить соединение до объяснения."""
    checks = plan_checks(request, catalog)
    with read_snapshot(database) as connection:
        memory = infer(checks, catalog, partial(read_facts, connection))
    sources = dict.fromkeys(source for fact in memory.facts for source in fact.sources)
    analysis = Analysis(request, (catalog.version(), *sources), memory)
    return explain(analysis)
