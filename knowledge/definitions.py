"""Декларации знаний, независимые от способа хранения и выполнения."""

from dataclasses import dataclass
from typing import Literal, Protocol

from backend.domain import Frame, Relation, Rule, Scalar, Slot, Source


@dataclass(frozen=True, slots=True)
class Signal:
    """Связь понятия с физическим каналом и видом статистики."""

    key: str
    header: str
    unit: str | None
    statistic: str
    source: Source


@dataclass(frozen=True, slots=True)
class Condition:
    """Узел логического дерева или ссылка на типизированный операнд."""

    operator: str
    name: str = ''
    children: tuple['Condition', ...] = ()


@dataclass(frozen=True, slots=True)
class Action:
    """Проверенное действие конкретной ветви."""

    outcome: str
    kind: str
    target: str
    value: Scalar | None = None
    related_goal: str | None = None


@dataclass(frozen=True, slots=True)
class Program:
    """Статическая часть декларативной продукции v1."""

    description: str
    owner: str
    window: str
    step_seconds: int | None
    inputs: tuple[Slot, ...]
    condition: Condition
    actions: tuple[Action, ...]


@dataclass(frozen=True, slots=True)
class Production:
    """Правило со ссылкой на типизированную операцию и разрешёнными выходами."""

    rule: Rule
    operation: str
    produces: tuple[str, ...]
    next_goals: tuple[str, ...]
    program: Program | None = None


@dataclass(frozen=True, slots=True)
class Alternative:
    """Ссылка на гипотезу с приоритетом внутри родительской цели."""

    hypothesis: str
    priority: int


@dataclass(frozen=True, slots=True)
class EvidenceCriterion:
    """Первое подходящее условие определяет оценку одной метки."""

    signs: tuple[tuple[str, bool], ...]
    status: str
    reason: str


@dataclass(frozen=True, slots=True)
class Hypothesis:
    """Переиспользуемая версия объяснения без состояния конкретного запуска."""

    id: str
    statement: str
    checks: tuple[str, ...]
    support: str
    against: str
    limitation: str
    version: int = 1
    verification: str = ''
    next_step: str = ''
    messages: tuple[str, ...] = ()
    role: str = 'observation'
    criteria: tuple[EvidenceCriterion, ...] = ()
    from_review: str | None = None
    comparison: tuple[str, float] | None = None
    mismatch: Literal['against', 'conflict'] = 'against'
    missing_step: str | None = None
    comparison_unit: str | None = None
    highlight: bool = False


@dataclass(frozen=True, slots=True)
class Goal:
    """Сценарий, допустимые классы объектов и способ запуска."""

    id: str
    title: str
    classes: tuple[str, ...]
    entry: Literal['both', 'targeted', 'internal']
    required: tuple[str, ...] = ()
    outputs: tuple[str, ...] = ()
    alternatives: tuple[Alternative, ...] = ()
    version: int = 1
    # Для кого вопрос показывается в интерфейсе. Это не права доступа.
    audience: tuple[str, ...] = ()
    direction: str | None = None
    question: str | None = None
    tool: str | None = None
    companions: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Part:
    """Развёрнутая позиция компонента относительно корня модели."""

    path: str
    owner_path: str
    class_id: str
    position: str | None
    bindings: tuple[Slot, ...]


@dataclass(frozen=True, slots=True)
class Model:
    """Шаблон узлов и локальных связей для одной модели устройства."""

    class_id: str
    manufacturer: str
    model: str
    base: str
    parts: tuple[Part, ...]
    links: tuple[Relation, ...]


@dataclass(frozen=True, slots=True)
class Attribute:
    """Адрес паспортного поля и ограничения при чтении экземпляра."""

    owner: str
    key: str
    column: str
    required: bool
    format: str | None


@dataclass(frozen=True, slots=True)
class Calculation:
    """Контракт расчётных фактов без выполнения формулы."""

    name: str
    owner: str
    version: str
    outputs: tuple[Slot, ...]
    inputs: tuple[str, ...]
    columns: tuple[str, ...]
    key: tuple[str, ...]
    period: str
    step_seconds: int | None
    end: str | None
    coverage: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Schema:
    """Неизменяемые настройки разрешения паспортов и каналов."""

    devices: tuple[tuple[str, str], ...]
    models: tuple[Model, ...]
    attributes: tuple[Attribute, ...]
    calculations: tuple[Calculation, ...]
    provider_estimates: tuple[str, ...]
    step_seconds: int
    pilots: tuple[str, ...]
    titles: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class Execution:
    """Способ разрешения области, вычисления и проверки результата одной цели."""

    goal: str
    operation: str
    owner: str
    calculations: tuple[str, ...]
    channels: tuple[str, ...]
    required_facts: tuple[str, ...]
    explanation: bool
    aggregate: str | None
    projection: str | None
    parameters: tuple[tuple[str, float], ...]
    confirmations: tuple[tuple[str, str], ...]
    sum_slots: tuple[str, ...]
    selection_rule: str | None
    templates: tuple[tuple[str, str], ...]
    limitations: tuple[tuple[str, str], ...]
    without_channels: tuple[str, ...] = ()
    attribution_order: tuple[str, ...] = ()
    supplement: tuple[str, str] | None = None


@dataclass(frozen=True, slots=True)
class Bundle:
    """Полная версия знаний для проверки и публикации в каталоге."""

    version: Source
    frames: tuple[Frame, ...]
    relations: tuple[Relation, ...]
    signals: tuple[Signal, ...]
    goals: tuple[Goal, ...]
    productions: tuple[Production, ...]
    hypotheses: tuple[Hypothesis, ...] = ()
    schema: Schema | None = None
    execution: tuple[Execution, ...] = ()
    messages: tuple[tuple[str, str], ...] = ()
    verdicts: tuple[tuple[str, str], ...] = ()


class KnowledgeLoader(Protocol):
    """Граница между файлами знаний и приложением."""

    def load(self, source: Source) -> Bundle:
        """Прочитать версию, проверить ссылки и типы или вызвать ContractError."""
        ...
