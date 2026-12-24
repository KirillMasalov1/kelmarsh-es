"""Состояния проверок и компактные основания в пределах одного запуска."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from enum import StrEnum

from .catalog import Catalog
from .domain import (
    Check, Decision, Fact, Finding, HypothesisEvidence, Memory, Quality, Rule, Source, Verification,
)
from .evaluator import RuleEvaluator

ROUTING = Source('Kelmarsh ES', '1', 'knowledge/goals/execution.yaml')


class CheckStatus(StrEnum):
    """Состояние одного вопроса, отличное от исхода отдельного правила."""

    PENDING = 'pending'
    WAITING = 'waiting'
    RUNNING = 'running'
    RESOLVED = 'resolved'
    PARTIAL = 'partial'
    INSUFFICIENT = 'insufficient'
    CONFLICT = 'conflict'
    EXHAUSTED = 'exhausted'


@dataclass(frozen=True, slots=True)
class CheckTask:
    """Ключ повторного использования, включая проекцию исходных каналов."""

    check: Check
    channels: tuple[str, ...] = ()


@dataclass(slots=True)
class CheckResult:
    """Накопленные результаты и запросы уточнений одной проверки."""

    available: set[str] = field(default_factory=set)
    confirmed: dict[str, Fact] = field(default_factory=dict)
    evidence: dict[str, list[str]] = field(default_factory=dict)
    support: set[str] = field(default_factory=set)
    against: set[str] = field(default_factory=set)
    follow_up: dict[Check, None] = field(default_factory=dict)
    conflict: bool = False
    limited: bool = False
    aligned: bool = False
    stop_windows: dict[int, str] = field(default_factory=dict)
    verifications: tuple[Verification, ...] = ()
    no_deviation: bool = False
    empty: bool = False


class WorkingMemory:
    """Хранить основания одного запуска до формирования отчёта.

    Для каждого сочетания объекта, правила, исхода и контекста сохраняются
    счётчик повторов и первый значимый пример. Контекст различает каналы
    одного устройства. Исходные ряды остаются в кэше до завершения запроса.
    """

    def __init__(self, catalog: Catalog) -> None:
        """Создать пустые индексы для одной экспертизы."""
        self.catalog = catalog
        self.review_rule_decisions = {item.verification for item in catalog.bundle.hypotheses
                             if item.verification and '.' in item.verification}
        self.states: dict[CheckTask, CheckStatus] = {}
        self.results: dict[CheckTask, CheckResult] = {}
        self.current = CheckResult()

        self.evaluator = RuleEvaluator()
        self.facts: dict[str, Fact] = {}
        self.contexts: dict[str, str] = {}
        self.decisions: list[Decision] = []
        self.findings: list[Finding] = []
        self.testimony: list[HypothesisEvidence] = []
        self.outcome_counts: Counter[tuple[str, str, str, str]] = Counter()
        self.example_outcomes: dict[str, tuple[str, str, str, str]] = {}

    def retain(self, *facts: Fact) -> None:
        """Добавить выходы операции. Пропуск нельзя засчитать как доступный результат.

        Args:
            *facts: Факты, на которых основано решение.
        """
        for fact in facts:
            self.facts[fact.id] = fact
            if fact.wind is not None and not fact.wind.eligible:
                continue
            if fact.value is not None and fact.quality in (Quality.VALID, Quality.PARTIAL):
                self.current.available.add(fact.key)
                if fact.value is True and fact.quality == Quality.VALID:
                    self.current.confirmed.setdefault(fact.key, fact)

    def record(self, check: Check, reason: str, facts: tuple[Fact, ...] = (),
               children: tuple[Check, ...] = (), *, limitation: bool = False,
               rule: Rule | None = None, outcome: str | None = None) -> None:
        """Записать переход между целями или причину остановки ветви.

        children связывает родительский вопрос с подцелями. При limitation
        причина также попадает в список ограничений итогового отчёта.

        Args:
            check: Цель проверки с объектом и периодом.
            reason: Пояснение к решению или ограничению.
            facts: Факты, на которых основано решение.
            children: Связанные проверки, на которые ссылается решение.
            limitation: Отметить результат как ограничение.
            rule: Описание правила с идентификатором и версией.
            outcome: Результат применения правила для записи решения.
        """
        rule = rule or Rule(check.goal + '.route', '1', check.goal, (), (), ROUTING)
        decision_id = f'route:{len(self.decisions)}'
        self.decisions.append(Decision(
            decision_id, check, rule, outcome or ('insufficient' if limitation else 'matched'),
            tuple(fact.id for fact in facts), reason, children,
        ))
        self.facts.update((fact.id, fact) for fact in facts)
        if limitation:
            self.current.limited = True
            self.findings.append(Finding(check.scope, 'limitation', reason, (decision_id,)))

    def evaluate(self, check: Check, rules: tuple[Rule, ...], facts: tuple[Fact, ...],
                 context: str = '') -> set[str]:
        """Применить правила к фактам одной области в порядке зависимостей.

        Каждое следующее правило получает факты, выведенные предыдущими.
        Противоположные свидетельства сохраняются для объяснения конфликта.

        Args:
            check: Цель проверки с объектом и периодом.
            rules: Правила в порядке зависимостей.
            facts: Факты, на которых основано решение.
            context: Контекст для различения результатов одной проверки.

        Returns:
            Идентификаторы сработавших правил для зависимых вычислений.
            Поддержка сама по себе не подтверждает причину потерь.
        """
        matched_rules = set()
        hypothesis_directions = defaultdict(set)
        evidence_by_hypothesis = defaultdict(list)

        # Производители повторных фактов понадобятся, только если другое
        # правило сохранит пример из этого же окна.
        pending_producers = []
        window_memory = Memory(facts, (), (), ())
        for rule in rules:
            evaluation = self.evaluator.evaluate(check, rule, window_memory, self.catalog)
            decision = evaluation.decision
            outcome_key = (check.scope.object_id, rule.id, decision.outcome, context)
            self.outcome_counts[outcome_key] += 1
            first_occurrence = self.outcome_counts[outcome_key] == 1
            if evaluation.facts:
                for fact in evaluation.facts:
                    if fact.value is True and fact.quality == Quality.VALID and first_occurrence:
                        self.current.confirmed.setdefault(fact.key, fact)
                self.current.available.update(fact.key for fact in evaluation.facts)
                window_memory = Memory((*window_memory.facts, *evaluation.facts), (), (), ())

            if decision.outcome == 'matched':
                matched_rules.add(rule.id)
            self.current.follow_up.update(dict.fromkeys(decision.follow_up))
            self.current.conflict |= decision.outcome == 'conflict'

            for statement in evaluation.testimony:
                hypothesis_directions[statement.hypothesis].add(statement.direction)
                if statement.direction == 'support':
                    self.current.support.add(statement.hypothesis)
                else:
                    self.current.against.add(statement.hypothesis)
                if first_occurrence:
                    evidence_by_hypothesis[statement.hypothesis].append(statement.decision_id)
                    self.current.evidence.setdefault(statement.hypothesis, []).append(decision.id)

            if not first_occurrence:
                if evaluation.facts:
                    pending_producers.append(decision)
                continue
            if not (evaluation.facts or evaluation.findings or evaluation.testimony
                    or decision.outcome == 'conflict' or rule.id in self.review_rule_decisions):
                continue

            self.decisions.extend(pending_producers)
            pending_producers.clear()
            self.example_outcomes[decision.id] = outcome_key
            self.decisions.append(decision)
            self.facts.update((fact.id, fact) for fact in window_memory.facts)
            self.testimony.extend(evaluation.testimony)
            for finding in evaluation.findings:
                text = finding.text
                if context and finding.kind != 'recommendation':
                    text = f'{context}. {text}'
                self.findings.append(replace(finding, text=text))
            if decision.outcome == 'conflict' and not evaluation.findings:
                self.findings.append(Finding(
                    check.scope, 'limitation', 'Входы противоречат друг другу.', (decision.id,),
                ))

        for hypothesis, directions in hypothesis_directions.items():
            if len(directions) <= 1:
                continue
            self.current.conflict = True
            if evidence_by_hypothesis[hypothesis]:
                self.findings.append(Finding(
                    check.scope, 'limitation',
                    'Есть основания за и против версии. Однозначный вывод невозможен.',
                    tuple(evidence_by_hypothesis[hypothesis]),
                ))

        return matched_rules

    def finish(self, completed: tuple[Check, ...]) -> Memory:
        """Собрать неизменяемую рабочую память с завершёнными проверками.

        Для повторяющихся исходов дополнить причину числом окон.
        Время примера относится к первому сохранённому интервалу.

        Args:
            completed: Проверки в порядке завершения.

        Returns:
            Снимок памяти с основаниями и итогами проверок.
        """
        decisions = []
        for decision in self.decisions:
            outcome_key = self.example_outcomes.get(decision.id)
            if outcome_key and self.outcome_counts[outcome_key] > 1:
                repetitions = self.outcome_counts[outcome_key]
                reason = f'{decision.reason}. Окон с этим исходом — {repetitions}. Первый пример'
                decision = replace(decision, reason=reason)
            decisions.append(decision)

        goals = {check.goal for check in completed}
        templates = tuple(
            (f'{plan.goal}.{slot}', template)
            for plan in self.catalog.bundle.execution if plan.goal in goals
            for slot, template in plan.templates
        )
        templates += tuple((f'verdict.{key}', text) for key, text in self.catalog.bundle.verdicts)
        return Memory(tuple(self.facts.values()), tuple(decisions), tuple(self.findings),
                      completed, tuple(self.testimony), templates, tuple(self.contexts.items()))
