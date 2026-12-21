"""Порционная экспертиза F02, контроль покрытия и уточнение по журналу."""

from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from math import fsum

from sqlalchemy.engine import Engine

from .catalog import Catalog
from .domain import (
    Analysis, Check, ContractError, Coverage, Decision, Fact, Finding, HypothesisEvidence,
    Memory, Metric, Mode, Period, Quality, Report, Request, Rule, Scope, Source,
)
from .evaluator import RuleEvaluator
from .explanation import explain
from .features import STEP, Event, merge_stops
from .losses import FORMULA_VERSION, LossInputs, calculate_losses
from .postgres_facts import F02_CHANNELS, read_events, read_facts, read_snapshot

FactReader = Callable[[tuple[Metric, ...]], tuple[Fact, ...]]
EventReader = Callable[[Scope], tuple[tuple[Event, Source], ...]]
TOTAL = 'turbine_measurements.lost_kwh'
CALCULATION = Source('Kelmarsh ES', FORMULA_VERSION, 'backend/engine.py')
EMPTY = Memory((), (), (), ())


def plan_checks(request: Request, catalog: Catalog) -> tuple[Check, ...]:
    """Проверить доступность начальных целей до раскрытия зависимостей."""
    allowed = {check.goal for check in catalog.checks(request.scope, request.mode)}
    selected = request.goals
    if request.mode == Mode.COMPREHENSIVE:
        if selected:
            raise ContractError('Для комплексного режима цели выбираются автоматически')
        selected = tuple(goal.id for goal in catalog.bundle.goals if goal.id in allowed)
    if not selected or len(set(selected)) != len(selected) or not allowed.issuperset(selected):
        raise ContractError('Недоступные или повторные цели')
    return tuple(Check(goal, request.scope) for goal in selected)


def missing_inputs(check: Check, rule: Rule, memory: Memory) -> tuple[Metric, ...]:
    """Выбрать внешние входы правила для текущей области."""
    known = {fact.key for fact in memory.facts if fact.scope == check.scope}
    return tuple(Metric(key, check.scope, 600) for key in rule.requires
                 if key.startswith('turbine_measurements.') and key not in known)


def _owners(catalog: Catalog, object_id: str) -> tuple[str, ...]:
    """Разложить парк или найти единственного владельца узла без повторов."""
    if 'Farm' in catalog.classes(object_id):
        return tuple(dict.fromkeys(
            edge.subject for edge in catalog.incoming(object_id, 'PART_OF')
            if 'Turbine' in catalog.classes(edge.subject)
        ))
    visited = set()
    while object_id not in visited:
        visited.add(object_id)
        if 'Turbine' in catalog.classes(object_id):
            return (object_id,)
        parents = catalog.relations(object_id, 'PART_OF')
        if len(parents) != 1:
            break
        object_id = parents[0].target
    return ()


class _Trace:
    """Основания одного запуска и число повторений одинакового исхода правила."""

    def __init__(self, catalog: Catalog) -> None:
        self.catalog = catalog
        self.evaluator = RuleEvaluator()
        self.facts: dict[str, Fact] = {}
        self.decisions: list[Decision] = []
        self.findings: list[Finding] = []
        self.testimony: list[HypothesisEvidence] = []
        self.counts: Counter[tuple[str, str, str, str]] = Counter()
        self.examples: dict[str, tuple[str, str, str, str]] = {}

    def record(self, check: Check, reason: str, facts: tuple[Fact, ...] = (),
               children: tuple[Check, ...] = (), *, limitation: bool = False) -> None:
        """Зафиксировать маршрут, итог расчёта или причину остановки."""
        rule = Rule(check.goal + '.route', '1', check.goal, (), (), CALCULATION)
        decision_id = f'route:{len(self.decisions)}'
        self.decisions.append(Decision(
            decision_id, check, rule, 'insufficient' if limitation else 'matched',
            tuple(fact.id for fact in facts), reason, children,
        ))
        self.facts.update((fact.id, fact) for fact in facts)
        if limitation:
            self.findings.append(Finding(check.scope, 'limitation', reason, (decision_id,)))

    def evaluate(self, check: Check, rules: tuple[Rule, ...], facts: tuple[Fact, ...],
                 context: str = '') -> set[str]:
        """Применить продукции по порядку и оставить первое основание каждого исхода."""
        hypotheses = set()
        inputs = facts
        directions = defaultdict(set)
        evidence = defaultdict(list)
        for rule in rules:
            result = self.evaluator.evaluate(check, rule, Memory(facts, (), (), ()), self.catalog)
            decision = result.decision
            key = (check.scope.object_id, rule.id, decision.outcome, context)
            self.counts[key] += 1
            for item in result.testimony:
                directions[item.hypothesis].add(item.direction)
                if item.direction == 'support':
                    hypotheses.add(item.hypothesis)
                if self.counts[key] == 1:
                    evidence[item.hypothesis].append(item.decision_id)
            if self.counts[key] == 1 and (result.findings or result.testimony
                                         or decision.outcome == 'conflict'):
                self.examples[decision.id] = key
                self.decisions.append(decision)
                self.facts.update((fact.id, fact) for fact in inputs)
                self.testimony.extend(result.testimony)
                for finding in result.findings:
                    prefix = f'{context}. ' if context else ''
                    self.findings.append(replace(finding, text=prefix + finding.text))
                if decision.outcome == 'conflict' and not result.findings:
                    self.findings.append(Finding(check.scope, 'limitation',
                                                 'Входы противоречат друг другу.', (decision.id,)))
            facts += result.facts
        for hypothesis, sides in directions.items():
            if len(sides) > 1 and evidence[hypothesis]:
                self.findings.append(Finding(
                    check.scope, 'limitation',
                    f'{hypothesis}. Есть основания за и против. Однозначный вывод невозможен.',
                    tuple(evidence[hypothesis]),
                ))
        return hypotheses

    def finish(self, completed: tuple[Check, ...]) -> Memory:
        """Сохранить кратность повторений вместе с примером исходного интервала."""
        decisions = []
        for decision in self.decisions:
            key = self.examples.get(decision.id)
            if key and self.counts[key] > 1:
                reason = f'{decision.reason}. Окон с этим исходом — {self.counts[key]}. Первый пример'
                decision = replace(decision, reason=reason)
            decisions.append(decision)
        return Memory(tuple(self.facts.values()), tuple(decisions), tuple(self.findings),
                      completed, tuple(self.testimony))


def _metric(scope: Scope, key: str, value: float | None, unit: str,
            sources: tuple[Source, ...], coverage: Coverage | None = None,
            quality: Quality = Quality.VALID, context: str = '') -> Fact:
    """Создать проверяемую метрику с областью, версией расчёта и контекстом."""
    identity = f'{scope.object_id}:{key}:{scope.period.start.isoformat()}:{context}'
    return Fact(identity, scope, key, value, unit, quality, coverage,
                (*sources, CALCULATION), None)


def _coverage(trace: _Trace, check: Check, channel: str, counts: Counter[Quality],
              sources: tuple[Source, ...]) -> Coverage:
    """Проверить Q01/Q02 для одного канала и показать причины потери покрытия."""
    usable = counts[Quality.VALID]
    expected = counts.total()
    coverage = Coverage(expected, usable + counts[Quality.SUSPECT], usable)
    facts = tuple(_metric(check.scope, 'F14.' + key, value, 'count', sources,
                          coverage, context=channel)
                  for key, value in [('present', coverage.present), ('expected', expected)])
    trace.facts.update((fact.id, fact) for fact in facts)
    trace.evaluate(check, trace.catalog.rules(check), facts, channel)
    if expected != usable:
        details = ', '.join(f'{quality.value} — {count}' for quality, count in counts.items()
                            if quality != Quality.VALID and count)
        effect = 'ограничена сумма Total' if channel == TOTAL else 'ограничена проверка канала'
        trace.record(check, f'{channel}, пригодно {usable}/{expected}, {details}, {effect}.',
                     facts, limitation=True)
    return coverage


def _measure(trace: _Trace, scope: Scope, channels: tuple[str, ...], read: FactReader,
             chunk_steps: int, losses: bool) -> set[str]:
    """За один проход собрать покрытие и знаковые суммы без повторного учёта Total."""
    check = Check('F02', scope)
    rules = trace.catalog.rules(check) if losses else ()
    counts = defaultdict(Counter)
    sources = defaultdict(dict)
    hypotheses = set()
    positive = negative = 0.0
    start = scope.period.start
    while start < scope.period.end:
        end = start + min(scope.period.end - start, STEP * chunk_steps)
        portion = Scope(scope.object_id, Period(start, end))
        batch = tuple(Metric(key, portion, 600) for key in channels)
        windows = defaultdict(list)
        for fact in read(batch):
            windows[fact.scope].append(fact)
        for window, rows in windows.items():
            # Покрытие считаем один раз на ключ. Обе версии остаются у исполнителя.
            values = {}
            by_channel = defaultdict(list)
            for fact in rows:
                by_channel[fact.key].append(fact)
                sources[fact.key].update(dict.fromkeys(fact.sources))
            for key, observations in by_channel.items():
                first = observations[0]
                quality = first.quality
                if any((item.value, item.quality) != (first.value, first.quality)
                       for item in observations[1:]):
                    quality = Quality.SUSPECT
                counts[key][quality] += 1
                if quality == Quality.VALID:
                    values[key.split('.')[1]] = first.value
            if not losses:
                continue
            total = values.get('lost_kwh')
            result = calculate_losses(LossInputs(
                values.get('power_kw'), values.get('potential_kw'), None, None, None,
                values.get('theoretical_kwh'), total,
            ))
            positive += result.positive_kwh or 0.0
            negative += result.negative_kwh or 0.0
            parts = ('performance_kwh', 'downtime_kwh', 'curtailment_kwh')
            if total is not None and all(name in values for name in parts):
                residual = abs(total - fsum(values[name] for name in parts))
                rows.append(_metric(window, 'F02.absolute_residual_kwh', residual, 'kWh', ()))
            hypotheses.update(trace.evaluate(Check('F02', window), rules, tuple(rows)))
        start = end

    for channel in channels:
        coverage = _coverage(trace, Check('F14', scope), channel, counts[channel],
                             tuple(sources[channel]))
        if channel != TOTAL or not losses:
            continue
        quality = Quality.VALID if coverage.usable == coverage.expected else Quality.PARTIAL
        if not coverage.usable:
            quality = Quality.MISSING if sources[channel] else Quality.NOT_LOADED
        for key, value in [('positive', positive), ('negative', negative),
                           ('balance', positive + negative)]:
            fact = _metric(scope, f'F02.{key}_kwh', value if coverage.usable else None,
                           'kWh', tuple(sources[channel]), coverage, quality)
            trace.facts[fact.id] = fact
    return hypotheses


def _journal(trace: _Trace, check: Check, rows: tuple[tuple[Event, Source], ...]) -> None:
    """Проверить только наблюдаемые события. Пустая выборка не доказывает отсутствие Stop."""
    if not rows:
        trace.record(check, 'Нет записей для сверки. Покрытие журнала не подтверждено.',
                     limitation=True)
        return
    if check.goal == 'F04':
        relevant = [(event, source) for event, source in rows if event.end is None]
        key, value, unit = 'F04.unknown_ends', len(relevant), 'count'
    else:
        relevant = [(event, source) for event, source in rows if event.status == 'Stop'
                    and event.end is not None and event.end > event.start]
        spans = merge_stops((event for event, _ in relevant), check.scope.period)
        key, unit = 'F05.union_seconds', 's'
        value = sum((span.end - span.start).total_seconds() for span in spans)
        if not spans:
            trace.record(check, 'Закрытые Stop не найдены. Причина потерь не установлена.',
                         limitation=True)
    # Для агрегата сохраняем файлы и диапазон, для детализации — первую строку.
    references = relevant or list(rows[:1])
    sources = tuple(dict.fromkeys(
        Source(source.name, source.version, source.locator.split('#')[0])
        for _, source in references
    )) + (references[0][1],)
    fact = _metric(check.scope, key, value, unit, sources)
    trace.facts[fact.id] = fact
    trace.evaluate(check, trace.catalog.rules(check), (fact,))


def _farm_totals(trace: _Trace, parent: Check, children: tuple[Check, ...]) -> None:
    """Суммировать только итоги отдельных машин с покрытием в турбино-интервалах."""
    for name in ('positive', 'negative', 'balance'):
        key = f'F02.{name}_kwh'
        parts = [fact for fact in trace.facts.values()
                 if fact.key == key and Check('F02', fact.scope) in children]
        if len(parts) != len(children):
            trace.record(parent, 'Нет полного набора результатов турбин.', limitation=True)
            return
        coverage = Coverage(
            sum(part.coverage.expected for part in parts),
            sum(part.coverage.present for part in parts),
            sum(part.coverage.usable for part in parts),
        )
        sources = dict.fromkeys(source for part in parts for source in part.sources
                                if source != CALCULATION)
        quality = Quality.VALID if coverage.usable == coverage.expected else Quality.PARTIAL
        value = fsum(part.value for part in parts if part.value is not None)
        if not coverage.usable:
            quality = Quality.MISSING if sources else Quality.NOT_LOADED
            value = None
        total = _metric(parent.scope, key, value, 'kWh', tuple(sources), coverage, quality)
        trace.facts[total.id] = total


def infer(checks: tuple[Check, ...], catalog: Catalog, read: FactReader, *,
          events: EventReader | None = None, chunk_steps: int = 144,
          max_checks: int = 1024) -> Memory:
    """Обойти обязательные цели и поддержанные гипотезы в одном снимке.

    Args:
        checks: Начальные вопросы с исходной областью.
        catalog: Каталог одной версии.
        read: Чтение пакета совместимых каналов.
        events: Чтение журнала по турбине, если доступно.
        chunk_steps: Число десятиминутных окон в порции.
        max_checks: Предел разных проверок целей, включая уточнения.

    Returns:
        Основания, итоговые показатели и завершённые проверки.
    """
    if chunk_steps < 1:
        raise ContractError('Порция должна содержать хотя бы одно окно')
    trace = _Trace(catalog)
    goals = {goal.id: goal for goal in catalog.bundle.goals}
    hypotheses = {item.id: item for item in catalog.bundle.hypotheses}
    completed = {}
    active = set()
    journals = {}
    measured = {}

    def visit(check: Check, channels: tuple[str, ...]) -> None:
        """Разрешить зависимости один раз на область и набор каналов."""
        identity = (check, channels)
        if identity in completed:
            return
        if identity in active:
            trace.record(check, 'Цикл зависимостей. Повторная проверка пропущена.',
                         limitation=True)
            return
        if len(active) + len(completed) >= max_checks:
            raise ContractError('Исчерпан предел проверок')
        active.add(identity)
        goal = goals[check.goal]
        scope = check.scope
        dependencies = tuple(Check(name, scope) for name in goal.required)
        if dependencies:
            trace.record(check, 'Обязательные проверки', children=dependencies)
        for dependency in dependencies:
            visit(dependency, channels)
        if check.goal == 'F14':
            if not channels:
                trace.record(check, 'Нет доступных каналов турбины.', limitation=True)
            else:
                measured[scope, channels] = _measure(
                    trace, scope, channels, read, chunk_steps, scope in loss_scopes,
                )
        elif check.goal == 'F02':
            supported = measured.get((scope, channels), set())
            for alternative in sorted(goal.alternatives, key=lambda item: item.priority):
                if alternative.hypothesis not in supported:
                    continue
                hypothesis = hypotheses[alternative.hypothesis]
                children = tuple(Check(name, scope) for name in hypothesis.checks)
                trace.record(check, hypothesis.statement, children=children)
                for child in children:
                    visit(child, channels)
                trace.record(check, hypothesis.limitation + '. Точная доля потерь не установлена.',
                             limitation=True)
        elif check.goal in ('F04', 'F05'):
            if scope not in journals:
                journals[scope] = events(scope) if events else ()
            _journal(trace, check, journals[scope])
        else:
            trace.record(check, 'Нет реализованного маршрута для ' + check.goal,
                         limitation=True)
        active.remove(identity)
        completed[identity] = check

    routes = {}
    loss_scopes = set()
    for check in checks:
        owners = _owners(catalog, check.scope.object_id)
        children = tuple(Check(check.goal, Scope(owner, check.scope.period)) for owner in owners)
        if check.goal not in ('F02', 'F14', 'F04', 'F05') or not children:
            trace.record(check, 'Нет доступного маршрута для ' + check.goal, limitation=True)
            continue
        if children != (check,):
            trace.record(check, 'Переход к турбинам по PART_OF', children=children)
        routes[check] = children
        if check.goal == 'F02':
            loss_scopes.update(child.scope for child in children)
    for parent, children in routes.items():
        for child in children:
            if child.scope in loss_scopes:
                rules = catalog.rules(Check('F02', child.scope))
                inputs = dict.fromkeys(metric.key for rule in rules
                                       for metric in missing_inputs(child, rule, EMPTY))
                channels = tuple(dict.fromkeys((*F02_CHANNELS, *inputs)))
            else:
                original = parent.scope.object_id
                owner = child.scope.object_id if 'Farm' in catalog.classes(original) else original
                channels = tuple(edge.target for edge in catalog.relations(owner, 'CHARACTERIZED_BY')
                                 if edge.target.startswith('turbine_measurements.'))
            visit(child, channels)
        if parent.goal == 'F02' and 'Farm' in catalog.classes(parent.scope.object_id):
            _farm_totals(trace, parent, children)
    return trace.finish(tuple(dict.fromkeys((*completed.values(), *checks))))


def run_analysis(request: Request, catalog: Catalog, database: Engine, *,
                 chunk_steps: int = 144) -> Report:
    """Исполнить план, закрыть снимок и объяснить результат без повторного SQL."""
    checks = plan_checks(request, catalog)
    with read_snapshot(database) as connection:
        memory = infer(checks, catalog, partial(read_facts, connection),
                       events=partial(read_events, connection), chunk_steps=chunk_steps)
    sources = dict.fromkeys(source for fact in memory.facts for source in fact.sources)
    return explain(Analysis(request, (catalog.version(), *sources), memory))
