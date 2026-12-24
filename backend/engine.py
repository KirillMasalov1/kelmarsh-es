"""Очередь обязательных зависимостей и альтернатив из проверенной поставки знаний."""

from collections import defaultdict
from dataclasses import replace
from functools import partial
from heapq import heappop, heappush
from itertools import count

from sqlalchemy.engine import Engine

from .calculations import GoalCalculation, EventReader, FactReader, AnalysisSnapshot, sum_metrics
from .catalog import Catalog
from .domain import (
    Analysis, Check, ContractError, Finding, Memory, Mode, Outcome, Report, Request, Rule, Scope, Source,
)
from .explanation import explain
from .memory import CheckResult, CheckStatus, CheckTask, WorkingMemory
from .postgres_facts import read_events, read_facts, read_snapshot
from .ranking import rank_hypotheses
from .verification import review_rule_decisions, verify_deviation_hypotheses
from .scenario_checks import SCENARIO_CHECKS, review_scenario


# Итог вопроса по нескольким исполнителям — худший из них, в этом порядке.
SEVERITY = (
    CheckStatus.CONFLICT, CheckStatus.INSUFFICIENT, CheckStatus.PARTIAL,
    CheckStatus.EXHAUSTED, CheckStatus.RESOLVED,
)
FINISHED = set(SEVERITY)


def plan_checks(request: Request, catalog: Catalog) -> tuple[Check, ...]:
    """Выбрать корневые цели в порядке запроса или обзорного каталога.

    Args:
        request: Запрос экспертизы с идентификатором запуска.
        catalog: Проверенный каталог оборудования и знаний.

    Returns:
        Начальные проверки в порядке запроса или каталога.

    Raises:
        ContractError: Режим, цель или выбранный объект несовместимы.
    """
    allowed = catalog.checks(request.scope, request.mode, request.workspace)
    if request.mode == Mode.COMPREHENSIVE:
        if request.goals or not allowed:
            raise ContractError('Недоступный комплексный запрос')
        return allowed

    available = {check.goal for check in allowed}
    if not request.goals or not available.issuperset(request.goals):
        raise ContractError('Недоступные цели')
    if len(set(request.goals)) != len(request.goals):
        raise ContractError('Повтор цели')
    return tuple(Check(goal, request.scope) for goal in request.goals)


def _find_check_owners(catalog: Catalog, object_id: str, owner: str) -> tuple[str, ...]:
    """Искать свой класс, ближайшего владельца или подходящие части исходного объекта.

    Args:
        catalog: Проверенный каталог оборудования и знаний.
        object_id: Идентификатор объекта в каталоге.
        owner: Требуемый класс исполнителя.

    Returns:
        Идентификаторы исполнителей в отсортированном порядке.
    """
    current = object_id
    visited = set()
    while current not in visited:
        visited.add(current)
        if owner in catalog.classes(current):
            return (current,)
        parents = catalog.relations(current, 'PART_OF')
        if len(parents) != 1:
            break
        current = parents[0].target

    pending = [object_id]
    matches = []
    visited.clear()
    while pending:
        current = pending.pop()
        if current in visited:
            continue
        visited.add(current)
        if owner in catalog.classes(current):
            matches.append(current)
        else:
            pending.extend(edge.subject for edge in catalog.incoming(current, 'PART_OF'))
    return tuple(sorted(matches))


class _CheckScheduler:
    """Граф одного запроса. При завершении узла пробуждаются только его родители."""

    def __init__(self, catalog: Catalog, data: AnalysisSnapshot, limit: int) -> None:
        """Подготовить очередь одного запроса и граф ожидания подцелей.

        Args:
            catalog: Проверенный каталог оборудования и знаний.
            data: Снимок данных и журналов на время анализа.
            limit: Предел числа уникальных задач запуска.
        """
        self.catalog = catalog
        self.data = data
        self.limit = limit
        self.memory = WorkingMemory(catalog)
        self.hypotheses = {item.id: item for item in catalog.bundle.hypotheses}
        self.plans = {plan.goal: plan for plan in catalog.bundle.execution}
        self.waiting: dict[CheckTask, set[CheckTask]] = defaultdict(set)
        self.parents: dict[CheckTask, set[CheckTask]] = defaultdict(set)
        self.ready = []
        self.sequence = count()
        self.priorities: dict[CheckTask, int] = {}
        self.alternatives = {}
        self.requested: set[CheckTask] = set()
        self.supplements: dict[CheckTask, CheckTask] = {}

    def route_check(self, check: Check, channels: tuple[str, ...] | None = None) -> tuple[CheckTask, ...]:
        """Сохранить область вопроса и определить исполнителей по отношению PART_OF.

        Args:
            check: Цель проверки с объектом и периодом.
            channels: Выбранные каналы для проекции на исполнителя.

        Returns:
            Задачи по подходящим объектам. При отсутствии исполнителей записывается
                ограничение.
        """
        plan = self.plans[check.goal]
        original = check.scope.object_id
        tasks = []
        for owner in _find_check_owners(self.catalog, original, plan.owner):
            selected = plan.channels
            if plan.projection == 'channels':
                # Для узла сохраняем исходную проекцию, для парка берём
                # каналы каждого устройства, а не все каналы сразу.
                if channels is None:
                    target = original if self.catalog.relations(original, 'PART_OF') else owner
                    links = self.catalog.relations(target, 'CHARACTERIZED_BY')
                    selected = tuple(link.target for link in links)
                else:
                    owner_links = self.catalog.relations(owner, 'CHARACTERIZED_BY')
                    tables = {link.target.partition('.')[0] for link in owner_links}
                    selected = tuple(key for key in channels if key.partition('.')[0] in tables)
                    if channels and not selected:
                        continue

            local = Check(check.goal, Scope(owner, check.scope.period))
            tasks.append(CheckTask(local, selected))

        if not tasks:
            question = self.catalog.goal(check.goal).title
            self.memory.record(check, f'«{question}» — нет подходящего оборудования для проверки.',
                               limitation=True)
        elif len(tasks) > 1 or tasks[0].check != check:
            self.memory.record(check, 'Переход по PART_OF',
                               children=tuple(task.check for task in tasks))
        return tuple(tasks)

    def enqueue(self, task: CheckTask, priority: int) -> None:
        """Отдать предпочтение меньшему приоритету, затем ID и области.

        Args:
            task: Проверка с выбранным набором каналов.
            priority: Приоритет очереди. Меньшее число выполняется раньше.

        Raises:
            ContractError: Превышен предел числа проверок.
        """
        if task not in self.memory.states and len(self.memory.states) >= self.limit:
            raise ContractError('Исчерпан предел проверок')
        self.memory.states[task] = CheckStatus.PENDING
        self.priorities[task] = priority
        check = task.check
        heappush(self.ready, (priority, check.goal, check.scope.object_id,
                              check.scope.period.start, next(self.sequence), task))

    def wait_for_dependencies(self, parent: CheckTask, targets: tuple[Check, ...], priority: int) -> bool:
        """Присоединить подцели без обратных рёбер и повторного исполнения.

        Args:
            parent: Родительская проверка.
            targets: Подцели, которые нужно проверить.
            priority: Приоритет очереди. Меньшее число выполняется раньше.

        Returns:
            True, если родитель ожидает хотя бы одну подзадачу.
        """
        for check in targets:
            children = self.route_check(check, parent.channels)
            for child in children:
                if self.memory.states.get(child) in FINISHED:
                    self.receive_child_result(parent, child)
                    continue

                pending = [child]
                visited = set()
                while pending:
                    node = pending.pop()
                    if node not in visited:
                        visited.add(node)
                        pending.extend(self.waiting[node])
                if parent in visited:
                    self.memory.record(parent.check, 'Цикл зависимостей. Повтор пропущен.',
                                       limitation=True)
                    continue

                self.waiting[parent].add(child)
                self.parents[child].add(parent)
                if child not in self.memory.states:
                    self.enqueue(child, priority)

        if self.waiting[parent]:
            self.memory.states[parent] = CheckStatus.WAITING
            return True
        return False

    def receive_child_result(self, parent: CheckTask, child: CheckTask) -> None:
        """Передать результат и ограничения завершённой ветви её потребителю.

        Args:
            parent: Родительская проверка.
            child: Завершившаяся дочерняя задача.
        """
        result = self.memory.results[parent]
        child_result = self.memory.results[child]
        result.available.update(child_result.available)
        result.confirmed.update(child_result.confirmed)
        if child.check.goal in self.catalog.goal(parent.check.goal).required:
            result.limited |= self.memory.states[child] in (
                CheckStatus.PARTIAL, CheckStatus.INSUFFICIENT, CheckStatus.CONFLICT,
            )
        result.conflict |= child_result.conflict

    def advance_check(self, task: CheckTask) -> CheckStatus | None:
        """Пройти AND, вычисление и OR до ближайшего ожидания или завершения.

        Args:
            task: Проверка с выбранным набором каналов.

        Returns:
            Итоговый статус или None, если проверка ожидает продолжения.
        """
        check = task.check
        goal = self.catalog.goal(check.goal)
        plan = self.plans[check.goal]
        first_visit = task not in self.memory.results
        if first_visit:
            self.memory.results[task] = CheckResult()
        result = self.memory.results[task]
        self.memory.current = result
        self.memory.states[task] = CheckStatus.RUNNING

        if first_visit and goal.required:
            dependencies = tuple(Check(name, check.scope) for name in goal.required)
            self.memory.record(check, 'Обязательные проверки', children=dependencies)
            if self.wait_for_dependencies(task, dependencies, self.priorities[task]):
                return None

        if task not in self.alternatives:
            job = GoalCalculation(task, plan, self.data, self.memory)
            hypotheses = tuple(self.hypotheses[item.hypothesis] for item in goal.alternatives
                               if self.hypotheses[item.hypothesis].verification not in ('', 'refinement'))
            if hypotheses:
                self.memory.record(check, 'Версии из БЗ: ' + ', '.join(item.id for item in hypotheses))
            first_decision_index = len(self.memory.decisions)
            job.execute()
            if plan.explanation and result.stop_windows and hypotheses:
                result.verifications = verify_deviation_hypotheses(job, hypotheses)
            elif hypotheses and plan.operation in SCENARIO_CHECKS:
                if task in self.requested:
                    result.verifications = review_scenario(job, hypotheses)
            elif hypotheses and not plan.explanation:
                result.verifications = review_rule_decisions(job, hypotheses, first_decision_index)
                if task in self.requested and any(
                    item.status == 'insufficient' for item in result.verifications
                ):
                    result.limited = True

            self.alternatives[task] = iter(goal.alternatives)

            if result.follow_up and self.wait_for_dependencies(task, tuple(result.follow_up), self.priorities[task]):
                return None

        required = set(plan.required_facts)
        if plan.without_channels and not task.channels:
            required = set(plan.without_channels)
        sufficient = required <= result.available

        proofs = {
            name: result.confirmed[key] for name, key in plan.confirmations
            if name in result.support and name not in result.against and key in result.confirmed
            and not any(item.hypothesis == name and item.status in ('conflict', 'refuted')
                        for item in result.verifications)
        }
        confirmed = bool(proofs) and sufficient and not result.conflict and not result.limited
        alternatives = self.alternatives[task]
        if confirmed:
            for name, proof in proofs.items():
                hypothesis = self.hypotheses[name]
                reason = f'Причина подтверждена. {hypothesis.statement}.'
                self.memory.record(check, reason, (proof,))
                decision_ids = list(result.evidence.get(name, ()))
                if proof.derived_by:
                    decision_ids.append(proof.derived_by)
                decision_ids.append(self.memory.decisions[-1].id)
                self.memory.findings.append(Finding(
                    check.scope, 'hypothesis', reason, tuple(dict.fromkeys(decision_ids)),
                ))
            skipped = [item.hypothesis for item in alternatives if item.hypothesis in result.support]
            if skipped:
                self.memory.record(check, 'Критерий выполнен. Пропущены ' + ', '.join(skipped))
            return CheckStatus.RESOLVED

        for alternative in alternatives:
            name = alternative.hypothesis
            if name not in result.support and not any(
                plan.explanation and item.hypothesis == name
                and item.status in ('confirmed', 'supported', 'conflict')
                for item in result.verifications
            ):
                continue
            hypothesis = self.hypotheses[name]
            children = tuple(Check(target, check.scope) for target in hypothesis.checks)
            self.memory.record(check, hypothesis.statement, children=children)
            if self.wait_for_dependencies(task, children, alternative.priority):
                return None

        if plan.explanation and not result.no_deviation:
            criteria = dict(plan.confirmations)
            for alternative in goal.alternatives:
                name = alternative.hypothesis
                groups = [item for item in result.verifications if item.hypothesis == name]
                if name not in result.evidence and not groups:
                    continue
                hypothesis = self.hypotheses[name]
                evidence = list(result.evidence.get(name, ()))
                evidence.extend(item.decision_id for item in groups)
                if groups:
                    reason = ' '.join(f'{item.reason} Меток — {item.count}.' for item in groups)
                elif name in result.against:
                    reason = 'Есть свидетельства против версии.'
                elif name in criteria:
                    reason = 'Критерий подтверждения за период не выполнен.'
                else:
                    reason = 'Для проверки на отдельных метках не хватает данных.'
                text = (f'Версия: {hypothesis.statement}. {reason} '
                        f'Справочный критерий поддержки: '
                        f'{hypothesis.support[0].lower()}{hypothesis.support[1:]}. '
                        f'{hypothesis.limitation}.')
                self.memory.findings.append(Finding(
                    check.scope, 'hypothesis', text, tuple(dict.fromkeys(evidence)),
                ))
        if result.conflict:
            self.memory.record(check, 'Сохраняются противоречивые основания.', limitation=True)
            return CheckStatus.CONFLICT
        if result.empty:
            self.memory.record(check, 'За выбранный период нет измерений.', limitation=True)
            return CheckStatus.INSUFFICIENT
        if not sufficient:
            question = self.catalog.goal(check.goal).title
            self.memory.record(check, f'«{question}» — для полного ответа не хватает измерений.',
                               limitation=True)
            if required & result.available:
                return CheckStatus.PARTIAL
            return CheckStatus.INSUFFICIENT
        if plan.explanation and result.no_deviation:
            return CheckStatus.RESOLVED
        if plan.explanation and not confirmed:
            reason = ('Оценки относятся к отдельным интервалам.' if result.verifications else
                      'Проверены доступные версии.' if result.evidence or result.aligned else
                      dict(plan.limitations).get('no_evidence', 'Нет подтверждающих данных.'))
            status = CheckStatus.PARTIAL if result.limited else CheckStatus.EXHAUSTED
            self.memory.record(check, f'Причина не доказана. {reason}', limitation=True)
            return status
        return CheckStatus.PARTIAL if result.limited else CheckStatus.RESOLVED

    def run(self, roots: tuple[Check, ...]) -> Memory:
        """Запустить независимые корни и дождаться возврата всех зависимостей.

        Args:
            roots: Начальные проверки запроса.

        Returns:
            Рабочая память с результатами и порядком завершения задач.

        Raises:
            ContractError: Поиск завершился с незакрытыми зависимостями или превышен лимит.
        """
        completed: dict[Check, None] = {}
        routes = {check: self.route_check(check) for check in roots}
        self.requested = {task for tasks in routes.values() for task in tasks}
        for tasks in routes.values():
            for task in tasks:
                if task not in self.memory.states:
                    self.enqueue(task, 0)

        while self.ready:
            *_, task = heappop(self.ready)
            status = self.advance_check(task)
            if status is None:
                continue

            self.memory.record(task.check, f'Состояние проверки — {status.value}')
            completed[task.check] = None
            self.memory.states[task] = status
            # F10 и F12 зависят от уже завершённой выборки. Обратного ожидания нет.
            supplement = self.plans[task.check.goal].supplement
            if task in self.requested and supplement:
                scope = task.check.scope
                target, selection = supplement
                if self.data.has_selection(scope, selection):
                    extra = Check(target, scope)
                    child, = self.route_check(extra)
                    self.supplements[task] = child
                    self.memory.record(task.check, 'Дополнительная сверка по выборке',
                                       children=(extra,))
                    if child not in self.memory.states:
                        self.enqueue(child, self.priorities[task])
            for parent in sorted(self.parents[task], key=lambda item: (
                self.priorities[item], item.check.goal, item.check.scope.object_id, item.channels
            )):
                self.receive_child_result(parent, task)
                self.waiting[parent].remove(task)
                if not self.waiting[parent]:
                    self.enqueue(parent, self.priorities[parent])

        if any(status not in FINISHED for status in self.memory.states.values()):
            raise ContractError('Поиск остановился с незавершёнными зависимостями')
        for root, tasks in routes.items():
            plan = self.plans[root.goal]
            if plan.aggregate and tasks and tasks[0].check != root:
                children = tuple(task.check for task in tasks)
                sum_metrics(self.memory, root, children, plan.sum_slots)
        self.refine_supplemented_versions()
        completed.update(dict.fromkeys(roots))
        outcomes = tuple(self.build_outcome(root, tasks) for root, tasks in routes.items())
        return replace(self.memory.finish(tuple(completed)), outcomes=outcomes)

    def refine_supplemented_versions(self) -> None:
        """Оценить версии по связанным проверкам с сохранением области источника."""
        decisions = {decision.id: decision for decision in self.memory.decisions}
        source = Source('Каталог гипотез', '1', 'knowledge/hypotheses/catalog.yaml')
        for parent, child in self.supplements.items():
            result = self.memory.results[parent]
            self.memory.current = result
            alternatives = self.catalog.goal(parent.check.goal).alternatives
            for alternative in alternatives:
                hypothesis = self.hypotheses[alternative.hypothesis]
                if not hypothesis.from_review:
                    continue
                for review in self.memory.results[child].verifications:
                    if review.hypothesis != hypothesis.from_review:
                        continue
                    scope = parent.check.scope
                    if (review.example.object_id != scope.object_id
                            or review.example.period.start < scope.period.start
                            or review.example.period.end > scope.period.end):
                        continue
                    decision = decisions[review.decision_id]
                    evidence = tuple(self.memory.facts[key] for key in decision.evidence)
                    reasons = {'supported': hypothesis.support, 'against': hypothesis.against}
                    reason = reasons.get(review.status, review.reason).rstrip('.')
                    text = f'{reason}. {hypothesis.limitation}.'
                    rule = Rule(hypothesis.id, str(hypothesis.version), parent.check.goal, (), (), source)
                    self.memory.record(parent.check, text, evidence, (child.check,),
                                       rule=rule, outcome=decision.outcome)
                    result.verifications += (replace(
                        review, hypothesis=hypothesis.id, statement=hypothesis.statement,
                        reason=text, next_step=hypothesis.next_step,
                        decision_id=self.memory.decisions[-1].id,
                    ),)

    def build_outcome(self, root: Check, tasks: tuple[CheckTask, ...]) -> Outcome:
        """Свести состояния исполнителей вопроса. Без маршрута данных недостаточно.

        Args:
            root: Исходный вопрос пользователя.
            tasks: Задачи, выполняющие вопрос на конкретных объектах.

        Returns:
            Итог вопроса с проверками и местами диагностических версий.
        """
        states = {self.memory.states[task] for task in tasks} or {CheckStatus.INSUFFICIENT}
        if CheckStatus.INSUFFICIENT in states and states & {
            CheckStatus.RESOLVED, CheckStatus.PARTIAL, CheckStatus.EXHAUSTED,
        }:
            states.remove(CheckStatus.INSUFFICIENT)
            states.add(CheckStatus.PARTIAL)
        status = next(status for status in SEVERITY if status in states)
        cause = None
        reviews = tuple(
            replace(
                item, role=hypothesis.role,
                highlighted=hypothesis.highlight and item.status in ('confirmed', 'supported'),
            )
            for task in tasks
            for source in ((task, self.supplements[task]) if task in self.supplements else (task,))
            for item in self.memory.results[source].verifications
            for hypothesis in (self.hypotheses[item.hypothesis],)
        )
        if self.plans[root.goal].explanation:
            if status == CheckStatus.CONFLICT or any(item.status == 'conflict' for item in reviews):
                cause = 'conflict'
                status = CheckStatus.CONFLICT
            elif tasks and all(self.memory.results[task].no_deviation for task in tasks):
                cause = 'no_deviation'
            elif status == CheckStatus.RESOLVED:
                cause = 'confirmed'
            elif (any(self.memory.results[task].aligned for task in tasks)
                  or any(item.status in ('supported', 'confirmed') for item in reviews)):
                cause = 'supported'
            else:
                cause = 'unconfirmed'
        return Outcome(root, status.value, cause, verifications=rank_hypotheses(reviews))


def infer(
    checks: tuple[Check, ...],
    catalog: Catalog,
    read: FactReader,
    *,
    events: EventReader | None = None,
    chunk_steps: int = 144,
    max_checks: int = 1024,
) -> Memory:
    """Выполнить проверки с изолированной памятью одного запроса.

    Args:
        checks: Начальные вопросы с объектом и периодом UTC.
        catalog: Проверенная поставка с паспортами оборудования.
        read: Получение совместимых измерений одной порцией.
        events: Чтение журнала. Без него выводы по событиям ограничены.
        chunk_steps: Число десятиминутных интервалов на запрос.
        max_checks: Предел уникальных задач с учётом состава каналов.

    Returns:
        Факты, основания и порядок завершения без общего кэша исходных рядов.

    Raises:
        ContractError: Размер порции меньше одного окна, превышен лимит проверок или
            остались незавершённые зависимости.
    """
    if chunk_steps < 1:
        raise ContractError('Порция должна содержать хотя бы одно окно')
    snapshot = AnalysisSnapshot(catalog, read, events, chunk_steps)
    return _CheckScheduler(catalog, snapshot, max_checks).run(checks)


def run_analysis(
    request: Request,
    catalog: Catalog,
    database: Engine,
    *,
    chunk_steps: int = 144,
) -> Report:
    """Выполнить экспертизу и вернуть отчёт с проверяемыми основаниями.

    Проверка целей предшествует чтению БД. Измерения и журнал читаются
    из одного снимка. Соединение освобождается до формирования отчёта.

    Args:
        request: Объект, период UTC, режим и цели экспертизы.
        catalog: Проверенная версия базы знаний с паспортами.
        database: SQLAlchemy Engine рабочего процесса.
        chunk_steps: Число окон в порции. По умолчанию 144 окна за сутки.

    Raises:
        ContractError: Нарушены условия запроса или связи оснований.
        StorageError: Не удалось прочитать снимок PostgreSQL.
    """
    checks = plan_checks(request, catalog)

    with read_snapshot(database) as connection:
        memory = infer(checks, catalog, partial(read_facts, connection),
                       events=partial(read_events, connection), chunk_steps=chunk_steps)

    sources = dict.fromkeys(source for fact in memory.facts for source in fact.sources)
    return explain(Analysis(request, (catalog.version(), *sources), memory))
