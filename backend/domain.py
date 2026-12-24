"""Неизменяемые сообщения между компонентами одного анализа."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Literal, TypeAlias


Scalar: TypeAlias = str | int | float | bool | datetime


class Mode(StrEnum):
    """Способ выбора начальных проверок."""

    TARGETED = 'targeted'
    COMPREHENSIVE = 'comprehensive'


@dataclass(frozen=True, slots=True)
class Period:
    """Полуоткрытый период UTC с обязательным часовым поясом."""

    start: datetime
    end: datetime


@dataclass(frozen=True, slots=True)
class Scope:
    """Объект из каталога и период, для которых справедливо утверждение."""

    object_id: str
    period: Period


@dataclass(frozen=True, slots=True)
class Request:
    """Запрос с уникальным ID запуска и целями для целевого режима."""

    run_id: str
    scope: Scope
    mode: Mode
    goals: tuple[str, ...]
    workspace: Literal['mechanic', 'analyst'] | None = None


@dataclass(frozen=True, slots=True)
class Check:
    """Уникальная в запуске задача проверки одного объекта и периода."""

    goal: str
    scope: Scope


@dataclass(frozen=True, slots=True)
class Source:
    """Версия источника и локатор записи, диапазона или определения."""

    name: str
    version: str
    locator: str


@dataclass(frozen=True, slots=True)
class Property:
    """Именованное значение с единицей и происхождением."""

    key: str
    value: Scalar
    unit: str | None
    source: Source


@dataclass(frozen=True, slots=True)
class Slot:
    """Определение свойства фрейма и ключ динамического канала, если есть."""

    key: str
    value_type: Literal['number', 'text', 'boolean', 'timestamp']
    unit: str | None
    signal: str | None


@dataclass(frozen=True, slots=True)
class Frame:
    """Класс или экземпляр с собственными слотами и известными значениями."""

    id: str
    kind: Literal['class', 'instance']
    slots: tuple[Slot, ...]
    properties: tuple[Property, ...]


@dataclass(frozen=True, slots=True)
class Relation:
    """Направленное отношение двух фреймов с указанием основания."""

    subject: str
    predicate: str
    target: str
    source: Source


@dataclass(frozen=True, slots=True)
class Rule:
    """Версия правила, его зависимости и параметры с основаниями."""

    id: str
    version: str
    goal: str
    requires: tuple[str, ...]
    parameters: tuple[Property, ...]
    source: Source


@dataclass(frozen=True, slots=True)
class Metric:
    """Запрос показателя для области с заданной детализацией в секундах."""

    key: str
    scope: Scope
    step_seconds: int | None


@dataclass(frozen=True, slots=True)
class Coverage:
    """Число ожидаемых, заполненных и пригодных наблюдений."""

    expected: int
    present: int
    usable: int


class Quality(StrEnum):
    """Пригодность конкретного результата для дальнейшего вывода."""

    VALID = 'valid'
    PARTIAL = 'partial'
    MISSING = 'missing'
    NOT_LOADED = 'not_loaded'
    SUSPECT = 'suspect'


@dataclass(frozen=True, slots=True)
class WindGroup:
    """Пара машин, нижняя граница диапазона шириной 1 м/с и объёмы выборок."""

    peer_id: str
    speed_ms: int
    observations: int
    control: int | None
    eligible: bool


@dataclass(frozen=True, slots=True)
class Fact:
    """Наблюдение, расчёт или выведенный факт с цепочкой оснований."""

    id: str
    scope: Scope
    key: str
    value: Scalar | None
    unit: str | None
    quality: Quality
    coverage: Coverage | None
    sources: tuple[Source, ...]
    derived_by: str | None
    context: str = ''
    wind: WindGroup | None = None


@dataclass(frozen=True, slots=True)
class Decision:
    """След применения или пропуска правила и дальнейшие проверки."""

    id: str
    check: Check
    rule: Rule
    outcome: Literal['matched', 'unmatched', 'insufficient', 'conflict']
    evidence: tuple[str, ...]
    reason: str
    follow_up: tuple[Check, ...]


@dataclass(frozen=True, slots=True)
class Finding:
    """Заключение с явным статусом и ссылками на решения."""

    scope: Scope
    kind: Literal['observation', 'hypothesis', 'recommendation', 'limitation']
    text: str
    decision_ids: tuple[str, ...]
    related_goal: str | None = None


@dataclass(frozen=True, slots=True)
class HypothesisEvidence:
    """Свидетельство в пользу или против версии, связанное с решением."""

    hypothesis: str
    direction: Literal['support', 'against']
    decision_id: str


@dataclass(frozen=True, slots=True)
class Evaluation:
    """Новые сведения от одного применения правила."""

    decision: Decision
    facts: tuple[Fact, ...]
    findings: tuple[Finding, ...]
    testimony: tuple[HypothesisEvidence, ...] = ()


@dataclass(frozen=True, slots=True)
class Verification:
    """Итог одного критерия на группе меток, с первым примером и основанием."""

    hypothesis: str
    statement: str
    status: Literal['confirmed', 'supported', 'refuted', 'against', 'conflict',
                    'insufficient', 'unchecked']
    count: int
    example: Scope
    reason: str
    measurements: str
    next_step: str
    decision_id: str
    unit: Literal['interval', 'episode', 'comparison', 'period'] = 'interval'
    role: Literal['diagnostic', 'observation', 'quality'] = 'diagnostic'
    highlighted: bool = False
    rank: int | None = None
    rank_reason: str = ''


@dataclass(frozen=True, slots=True)
class Outcome:
    """Итог одного запрошенного вопроса.

    resolved — ответ получен, partial — часть ответа ограничена,
    insufficient — не хватает данных,
    conflict — основания противоречат друг другу, exhausted — проверки
    пройдены, но причина не доказана. Ограничения возможны при любом итоге.
    answer — готовый ответ: первая строка отвечает на вопрос, остальные уточняют.
    Пустой answer означает, что для цели ответ словами не составляется.
    """

    check: Check
    status: Literal['resolved', 'partial', 'insufficient', 'conflict', 'exhausted']
    cause: Literal['confirmed', 'supported', 'unconfirmed', 'conflict', 'no_deviation', None] = None
    answer: tuple[str, ...] = ()
    fields: tuple[str, ...] = ()
    monthly: str | None = None
    verifications: tuple[Verification, ...] = ()
    verdict: tuple[str, ...] = ()
    highlighted: bool = False


@dataclass(frozen=True, slots=True)
class Memory:
    """Снимок фактов и истории вывода в пределах одного запуска."""

    facts: tuple[Fact, ...]
    decisions: tuple[Decision, ...]
    findings: tuple[Finding, ...]
    completed: tuple[Check, ...]
    testimony: tuple[HypothesisEvidence, ...] = ()
    templates: tuple[tuple[str, str], ...] = ()
    contexts: tuple[tuple[str, str], ...] = ()
    outcomes: tuple[Outcome, ...] = ()


@dataclass(frozen=True, slots=True)
class Analysis:
    """Завершённый запуск с версиями данных, расчётов и каталога."""

    request: Request
    versions: tuple[Source, ...]
    memory: Memory


@dataclass(frozen=True, slots=True)
class Report:
    """Представление заключений и их оснований для пользователя."""

    request: Request
    versions: tuple[Source, ...]
    metrics: tuple[Fact, ...]
    findings: tuple[Finding, ...]
    decisions: tuple[Decision, ...]
    summary: str
    explanations: tuple[str, ...]
    outcomes: tuple[Outcome, ...] = ()


class ContractError(ValueError):
    """Некорректный запрос, определение или межмодульная ссылка."""


class StorageError(RuntimeError):
    """Технический сбой при обращении к хранилищу."""


@dataclass(frozen=True, slots=True)
class Option:
    """Стабильный идентификатор и отображаемое название."""

    id: str
    title: str
    audience: tuple[str, ...] = ()
    direction: str | None = None
    question: str | None = None
    tool: str | None = None
    companions: tuple[str, ...] = ()
    overview: bool = False


@dataclass(frozen=True, slots=True)
class Point:
    """Среднее и границы канала в одном отрезке времени, начинающемся в start.

    count — сколько десятиминутных значений вошло в отрезок. Без значений
    value, minimum и maximum равны None, а quality объясняет причину.
    """

    start: datetime
    value: float | None
    minimum: float | None
    maximum: float | None
    count: int
    quality: Quality


@dataclass(frozen=True, slots=True)
class SeriesSummary:
    """Сводка PostgreSQL по исходным значениям за выбранный период."""

    mean: float | None
    minimum: float | None
    maximum: float | None
    count: int


@dataclass(frozen=True, slots=True)
class Series:
    """Ряд одного канала за период с равным шагом, для графиков."""

    key: str
    unit: str | None
    step_seconds: int
    points: tuple[Point, ...]
    summary: SeriesSummary | None = None


@dataclass(frozen=True, slots=True)
class TurbinePassport:
    """Паспорт турбины из БД. Неизвестные свойства сохраняются как None."""

    manufacturer: str | None = None
    model: str | None = None
    commissioned: str | None = None
    rated_kw: float | None = None
    height_m: float | None = None
    diameter_m: float | None = None
    elevation_m: float | None = None


@dataclass(frozen=True, slots=True)
class FleetPower:
    """Средняя мощность в кВт и число измерений на десятиминутной сетке."""

    device_id: str
    mean_kw: float | None
    count: int
    expected: int


@dataclass(frozen=True, slots=True)
class Asset:
    """Объект для выбора пользователем и его место в составе парка.

    parent равен None только у парка. class_id — ближайший класс из базы знаний.
    """

    id: str
    title: str
    parent: str | None
    class_id: str
    passport: TurbinePassport | None = None
    scada_years: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class Problem:
    """Публичная ошибка без внутренних запросов и секретов."""

    code: Literal['invalid', 'not_found', 'duplicate', 'unavailable', 'not_implemented', 'failed']
    message: str


@dataclass(frozen=True, slots=True)
class TaskStatus:
    """Снимок задачи. Завершение даёт отчёт, ошибка даёт причину."""

    run_id: str
    status: Literal['pending', 'running', 'completed', 'failed']
    report: Report | None = None
    error: Problem | None = None


@dataclass(frozen=True, slots=True)
class JournalEntry:
    """Исходные границы и содержание одной записи журнала устройства."""

    device: str
    start: datetime
    end: datetime | None
    status: str | None
    code: str | None
    message: str | None


@dataclass(frozen=True, slots=True)
class JournalPage:
    """Страница упорядоченных событий и признак наличия следующей страницы."""

    entries: tuple[JournalEntry, ...]
    more: bool
