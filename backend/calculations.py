"""Явный реестр предметных операций и общий доступ к рядам одного снимка."""

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from math import fsum
from statistics import median

from knowledge.definitions import Bundle, Execution

from .catalog import Catalog
from .domain import (
    Check, ContractError, Coverage, Fact, Finding, Metric, Period, Quality, Scalar, Scope, Source, WindGroup,
)
from .features import (
    STEP, Event, Sample, angle_gap, bearing, merge_stops, oil_delta,
    pressure_delta, recovery_times, series, stop_counts,
)
from .losses import LossInputs, calculate_losses
from .memory import CheckTask, WorkingMemory

FactReader = Callable[[tuple[Metric, ...]], tuple[Fact, ...]]
EventReader = Callable[[Scope], tuple[tuple[Event, Source], ...]]
TURBINE_CHANNEL_PREFIX = 'turbine_measurements.'
TOTAL_LOSS_CHANNEL = TURBINE_CHANNEL_PREFIX + 'lost_kwh'
# Сколько самых долгих событий хранить в отчёте для показа. На выводы правил не влияет.
LONGEST_EVENTS = 5
QUALITY_VALUES = tuple(Quality)
QUALITY_CODES = {quality: index for index, quality in enumerate(QUALITY_VALUES)}
VALID = QUALITY_CODES[Quality.VALID]
SUSPECT = QUALITY_CODES[Quality.SUSPECT]
MISSING = QUALITY_CODES[Quality.MISSING]
NOT_LOADED = QUALITY_CODES[Quality.NOT_LOADED]


class ChannelSeries:
    """Значения по сетке UTC. Для вывода сохраняем источники по годам и спорные строки."""

    def __init__(self, count: int) -> None:
        """Зарезервировать по позиции на каждую метку, сохраняя незагруженные окна."""
        self.values: list[float | None] = [None] * count
        self.quality_codes = bytearray([NOT_LOADED]) * count
        self.origins: dict[int, tuple[Source, ...]] = {}
        self.conflicts: dict[int, list[Fact]] = {}
        self.unit: str | None = None

    def coverage(self) -> Coverage:
        """Сосчитать пригодные и спорные интервалы без подстановки нулей."""
        usable = self.quality_codes.count(VALID)
        return Coverage(len(self.values), usable + self.quality_codes.count(SUSPECT), usable)

    def iter_qualities(self) -> Iterator[Quality]:
        """Пройти состояния канала в порядке меток без копии массива.

        Yields:
            Признаки качества в порядке меток.
        """
        return (QUALITY_VALUES[code] for code in self.quality_codes)


@dataclass(frozen=True, slots=True)
class LossAttribution:
    """Основания F02 для повторного расчёта на подвыборке той же машины."""

    stopped: set[int]
    order: tuple[str, ...]
    limit_tolerance: float


class AnalysisSnapshot:
    """Переиспользовать измерения, паспорта и журнал только внутри одной экспертизы."""

    def __init__(self, catalog: Catalog, read: FactReader, events: EventReader | None,
                 chunk_steps: int) -> None:
        """Подготовить кэш каналов и журналов одного запроса без обращения к БД.

        Args:
            catalog: Проверенный каталог оборудования и знаний.
            read: Функция порционного чтения измерений.
            events: Функция чтения журнала, если источник доступен.
            chunk_steps: Количество десятиминутных окон в порции.
        """
        self.read = read
        self.events = events
        self.chunk_steps = chunk_steps
        self.series: dict[tuple[Scope, str], ChannelSeries] = {}
        self.journals: dict[Scope, tuple[tuple[Event, Source], ...]] = {}
        self.assets = {
            frame.id: {prop.key: prop.value for prop in frame.properties}
            for frame in catalog.assets
        }
        self.turbines = tuple(device for device, props in self.assets.items()
                              if props.get('kind') == 'turbine')
        self.messages = dict(catalog.bundle.messages)
        self.hot_runs: dict[Scope, list[list[datetime]]] = {}
        self.wind_pairs: dict[Scope, dict[tuple[str, int], list[tuple[float, int]]]] = {}
        self.repeats: dict[Scope, int] = {}
        self.loss_attributions: dict[Scope, LossAttribution] = {}

    def read_journal(self, scope: Scope) -> tuple[tuple[Event, Source], ...]:
        """Один запрос событий для всех проверок машины и периода.

        Args:
            scope: Объект и полуоткрытый период [start, end) в UTC.

        Returns:
            События с источниками. Повторный вызов использует кэш снимка.
        """
        if scope not in self.journals:
            self.journals[scope] = self.events(scope) if self.events else ()
        return self.journals[scope]

    def has_selection(self, scope: Scope, selection: str) -> bool:
        """Проверить, есть ли выборка для дополнительной проверки из БЗ.

        Args:
            scope: Объект и полуоткрытый период [start, end) в UTC.
            selection: Тип сохранённой выборки для дополнительной проверки.

        Returns:
            True при наличии сохранённой выборки нужного типа.

        Raises:
            ContractError: Неизвестный тип выборки.
        """
        if selection == 'hot_runs':
            return bool(self.hot_runs.get(scope))
        if selection == 'wind_pairs':
            return bool(self.wind_pairs.get(scope))
        raise ContractError(f'Неизвестная выборка {selection}')

    def load_channels(self, scope: Scope, keys: tuple[str, ...]) -> dict[str, ChannelSeries]:
        """Читать отсутствующие каналы порциями, сохраняя компактные значения по меткам.

        Args:
            scope: Объект и полуоткрытый период [start, end) в UTC.
            keys: Ключи каналов в порядке запроса.

        Returns:
            Каналы по ключам с пропусками на сетке периода.
        """
        missing = tuple(key for key in keys if (scope, key) not in self.series)
        count = (scope.period.end - scope.period.start) // STEP
        for key in missing:
            self.series[scope, key] = ChannelSeries(count)

        if missing:
            for offset in range(0, count, self.chunk_steps):
                start = scope.period.start + offset * STEP
                end = min(scope.period.end, start + self.chunk_steps * STEP)
                portion = Scope(scope.object_id, Period(start, end))
                metrics = tuple(Metric(key, portion, 600) for key in missing)
                seen = {}
                for fact in self.read(metrics):
                    moment = fact.scope.period.start
                    index = (moment - scope.period.start) // STEP
                    channel = self.series[scope, fact.key]
                    channel.unit = fact.unit
                    channel.origins[moment.year] = fact.sources

                    previous = seen.setdefault((index, fact.key), fact)
                    if (previous.value, previous.quality) != (fact.value, fact.quality):
                        channel.conflicts.setdefault(index, [previous]).append(fact)
                        channel.quality_codes[index] = SUSPECT
                        channel.values[index] = None
                    elif index not in channel.conflicts:
                        channel.quality_codes[index] = QUALITY_CODES[fact.quality]
                        if fact.quality == Quality.VALID:
                            channel.values[index] = fact.value

        return {key: self.series[scope, key] for key in keys}


class GoalCalculation:
    """Контекст операции. Хранит область, правила и версии входов для её результатов."""

    def __init__(self, task: CheckTask, plan: Execution, data: AnalysisSnapshot, memory: WorkingMemory) -> None:
        """Связать проверку с планом БЗ, версиями расчётов и памятью запуска.

        Args:
            task: Проверка с выбранным набором каналов.
            plan: План исполнения цели из базы знаний.
            data: Снимок измерений и журнала текущего запроса.
            memory: Факты и решения текущего запуска.
        """
        self.check = task.check
        self.scope = task.check.scope
        self.period = self.scope.period
        self.device = self.scope.object_id
        self.plan = plan
        self.parameters = dict(plan.parameters)
        self.limitations = dict(plan.limitations)
        self.data = data
        self.memory = memory
        self.rules = memory.catalog.rules(task.check)
        self.sources: dict[Source, None] = {}
        self.channels = task.channels
        self.outputs: dict[str, list[Fact]] = defaultdict(list)
        self.versions = tuple(
            Source(item.name, item.version, 'knowledge/frames/slots.yaml')
            for item in memory.catalog.bundle.schema.calculations if item.name in plan.calculations
        ) + (Source(plan.operation, memory.catalog.version().version,
                    'knowledge/goals/execution.yaml#' + plan.goal),)

    def execute(self) -> None:
        """Выполнить выбранный расчёт и зафиксировать безусловное ограничение цели."""
        CALCULATION_SPECS[self.plan.operation].calculate(self)
        if 'always' in self.limitations:
            # Оговорка о причинности не уменьшает покрытие измерений.
            limited = self.memory.current.limited
            self.record_limitation(self.limitations['always'])
            self.memory.current.limited = limited

    def read_channels(self, device: str, keys: tuple[str, ...]) -> dict[str, ChannelSeries]:
        """Получить ряды за период проверки и запомнить фактические источники.

        Args:
            device: Идентификатор машины для чтения данных.
            keys: Ключи каналов в порядке запроса.

        Returns:
            Каналы по ключам. Источники добавляются к основаниям расчёта.
        """
        channels = self.data.load_channels(Scope(device, self.period), keys)
        for channel in channels.values():
            for origins in channel.origins.values():
                self.sources.update(dict.fromkeys(origins))
        return channels

    def make_metric(self, key: str, value: Scalar | None, unit: str, *,
               scope: Scope | None = None, context: str = '', coverage: Coverage | None = None,
               quality: Quality | None = None, keep: bool = True,
               wind: WindGroup | None = None) -> Fact:
        """Привязать расчёт к области, единице, источникам и контексту сравнения.

        Args:
            key: Имя показателя без префикса цели.
            value: Результат расчёта или None при отсутствии значения.
            unit: Единица измерения.
            scope: Объект и полуоткрытый период [start, end) в UTC.
            context: Контекст для различения результатов одной проверки.
            coverage: Число ожидаемых, полученных и пригодных измерений.
            quality: Признак качества. По умолчанию определяется по наличию значения.
            keep: Сохранять факт и связанные ограничения в рабочей памяти.
            wind: Контекст сравнения по ветру, если он задан.

        Returns:
            Факт с идентификатором, областью и источниками.
        """
        slot = key
        key = f'{self.plan.goal}.{slot}'
        scope = scope or self.scope
        if quality is None:
            quality = Quality.MISSING if value is None else Quality.VALID
        identity = f'{scope.object_id}:{key}:{scope.period.start.isoformat()}:{context}'
        fact = Fact(identity, scope, key, value, unit, quality, coverage,
                    (*self.sources, *self.versions), None, context, wind)
        if keep:
            self.outputs[slot].append(fact)
            self.memory.retain(fact)
            if self.limitations:
                conditions = ['missing'] if value is None else ['present']
                if value == 0:
                    conditions.append('zero')
                for condition in conditions:
                    message = self.limitations.get(f'{condition}.{slot}')
                    if message:
                        self.memory.record(self.check, message, (fact,), limitation=True)
            if context:
                self.memory.contexts[fact.id] = context
        return fact

    def apply_rules(self, *facts: Fact, context: str = '', window: str | None = None) -> set[str]:
        """Проверить один период, эпизод или интервал применимыми правилами.

        window отбирает правила одного окна, когда у цели есть правила разных окон.

        Args:
            context: Контекст для различения результатов одной проверки.
            window: Тип окна для отбора правил. При None используются все правила цели.
            *facts: Факты одной области. Первый задаёт объект и период проверки.

        Returns:
            Идентификаторы сработавших правил. Решения сохраняются в памяти.
        """
        rules = self.rules if window is None else tuple(
            rule for rule in self.rules
            if self.memory.catalog.production(rule).program.window == window
        )
        return self.memory.evaluate(Check(self.check.goal, facts[0].scope), rules, facts, context)

    def record_limitation(self, reason: str) -> None:
        """Указать, почему ответ неполон, сохранив независимые результаты."""
        self.memory.record(self.check, reason, limitation=True)

    def iter_measurement_windows(self) -> Iterator[tuple[Scope, list[Fact], dict[str, float]]]:
        """Восстановить факты конкретного окна только на время применения правил.

        Yields:
            Область очередного окна, факты и доступные значения по именам.
        """
        channels = self.read_channels(self.device, self.channels)
        for index in range((self.period.end - self.period.start) // STEP):
            moment = self.period.start + STEP * index
            scope = Scope(self.device, Period(moment, moment + STEP))
            facts = []
            values = {}
            for key, channel in channels.items():
                if index in channel.conflicts:
                    facts.extend(channel.conflicts[index])
                    continue

                quality = QUALITY_VALUES[channel.quality_codes[index]]
                value = channel.values[index]
                if value is not None:
                    values[key.split('.')[1]] = value
                facts.append(Fact(
                    f'{self.device}:{key}:{moment.isoformat()}', scope, key, value, channel.unit,
                    quality, Coverage(1, int(value is not None), int(quality == Quality.VALID)),
                    channel.origins.get(moment.year, ()), None,
                ))
            yield scope, facts, values


def check_channel_coverage(job: GoalCalculation) -> None:
    """Оценить каждый канал отдельно. Отсутствующий архив не означает пустой датчик.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
    """
    if not job.channels:
        # У событий нет регулярной сетки. Оцениваем наличие записей отдельно.
        entries = _read_device_events(job, job.device)
        if entries:
            job.make_metric('journal_records', len(entries), 'count')
        return

    found = 0
    for key, channel in job.read_channels(job.device, job.channels).items():
        job.sources = dict.fromkeys(source for group in channel.origins.values() for source in group)
        coverage = channel.coverage()
        found += coverage.present
        longest_gap = current_gap = 0
        for code in channel.quality_codes:
            current_gap = 0 if code == VALID else current_gap + 1
            longest_gap = max(longest_gap, current_gap)
        job.make_metric('longest_gap', longest_gap * 600, 's', context=key)
        present = job.make_metric('present', coverage.present, 'count', context=key, coverage=coverage)
        expected = job.make_metric('expected', coverage.expected, 'count', context=key, coverage=coverage)

        if NOT_LOADED not in channel.quality_codes:
            job.apply_rules(present, expected, context=key)
        if coverage.expected == coverage.usable:
            continue

        excluded = Counter(channel.quality_codes)
        excluded.pop(VALID, None)
        details = ', '.join(f'{QUALITY_VALUES[code].value} — {count}'
                            for code, count in excluded.items())
        effect = job.limitations.get(f'channel.{key}', 'ограничена проверка канала')
        job.memory.record(job.check, f'{key}, {details}, {effect}.', (present, expected),
                          limitation=True)
    # Подсчёт «0 значений из N» сам по себе не даёт ответа о качестве данных.
    job.memory.current.empty = not found


def match_stop_intervals(job: GoalCalculation, *, energy: bool) -> set[int]:
    """Сверить отклонения с закрытыми Stop по обеим трактовкам метки SCADA.

    Для метки t требуется покрытие [t − 10 минут, t + 10 минут).
    Засчитываем каждую метку один раз, даже если события перекрываются.
    В F02 дополнительно требуем точного согласования разбивки Total.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
        energy: Учитывать энергетические показатели при сверке остановок.

    Returns:
        Номера меток от начала периода, совпавших с закрытым Stop.
    """
    series = job.data.series
    power = series[job.scope, TURBINE_CHANNEL_PREFIX + 'power_kw'].values
    potential = series[job.scope, TURBINE_CHANNEL_PREFIX + 'potential_kw'].values
    total = series[job.scope, TOTAL_LOSS_CHANNEL].values if energy else ()
    rows = job.data.read_journal(job.scope)
    matched = set()
    bounds = Period(job.period.start - STEP, job.period.end)
    spans = merge_stops((event for event, _ in rows if event.device == job.device), bounds)
    span_index = deviations = matches = 0
    for index, (actual, reference) in enumerate(zip(power, potential)):
        if energy:
            if total[index] is None or total[index] <= 0:
                continue
        elif actual is None or reference is None or actual >= reference:
            continue
        deviations += 1
        moment = job.period.start + index * STEP
        while span_index < len(spans) and spans[span_index].end <= moment - STEP:
            span_index += 1
        window = 'outside'
        if span_index < len(spans):
            stop = spans[span_index]
            if stop.start <= moment - STEP and stop.end >= moment + STEP:
                window = 'closed'
            elif stop.start < moment + STEP:
                window = 'edge'
        job.memory.current.stop_windows[index] = window
        if actual is None or actual > 0 or reference is None or reference <= 0:
            continue
        if energy and (
            series[job.scope, TURBINE_CHANNEL_PREFIX + 'downtime_kwh'].values[index] != total[index]
            or series[job.scope, TURBINE_CHANNEL_PREFIX + 'performance_kwh'].values[index] != 0
            or series[job.scope, TURBINE_CHANNEL_PREFIX + 'curtailment_kwh'].values[index] != 0
        ):
            continue
        if window == 'closed':
            job.memory.current.stop_windows[index] = 'aligned'
            matches += 1
            matched.add(index)

    if not deviations or not rows:
        return matched
    job.sources[Source('Stop и SCADA', '1', 'docs/decisions/014-answer-coverage.md')] = None
    archives = {}
    for event, source in rows:
        if event.status == 'Stop' and event.end is not None:
            archives.setdefault(source.locator.partition('#')[0], source)
    job.sources.update(dict.fromkeys(archives.values()))
    observed = job.make_metric('deviations', deviations, 'count')
    aligned = job.make_metric('stop_intervals', matches, 'count')
    reason = (
        f'В {matches} из {deviations} интервалов с отклонением зарегистрирован закрытый '
        'Stop при неположительной мощности и положительном ориентире. '
        'Для выяснения причины остановки проверьте журнал обслуживания.'
    ) if matches else (
        f'Среди {deviations} меток с отклонением нет полного совпадения с закрытым Stop '
        'по проверенным условиям. Краткие остановки возможны.'
    )
    if matches:
        job.memory.current.aligned = True
    job.memory.record(job.check, 'Сверка SCADA и закрытых Stop за весь период.', (observed, aligned))
    job.memory.findings.append(Finding(
        job.scope, 'observation', reason, (job.memory.decisions[-1].id,),
    ))
    return matched


def _sum_losses_by_cause(job: GoalCalculation, device: str, attribution: LossAttribution,
                       indices: Iterable[int] | None = None) -> dict[str, float]:
    """Суммировать положительный Total по первому признаку в порядке из БЗ.

    Без списка меток используется весь период. Переданные индексы указывают
    на ту же сетку UTC и позволяют пересчитать суммы на общей выборке.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
        device: Идентификатор машины для чтения данных.
        attribution: Порядок отнесения потерь к признакам из базы знаний.
        indices: Индексы выбранных меток или None для всего периода.

    Returns:
        Суммы положительных потерь в кВт·ч по группам.
    """
    names = ('power_kw', 'potential_kw', 'setpoint_kw', 'downtime_kwh', 'curtailment_kwh',
             'performance_kwh')
    channels = job.read_channels(device, (TOTAL_LOSS_CHANNEL, *(TURBINE_CHANNEL_PREFIX + name for name in names)))
    power, potential, setpoint, downtime, curtailment, performance = (
        channels[TURBINE_CHANNEL_PREFIX + name].values for name in names)
    order = attribution.order
    groups = dict.fromkeys((*order, 'unexplained'), 0.0)
    totals = channels[TOTAL_LOSS_CHANNEL].values
    selected_indices = range(len(totals)) if indices is None else indices
    for index in selected_indices:
        total = totals[index]
        if total is None or total <= 0:
            continue
        actual, reference, limit = power[index], potential[index], setpoint[index]
        signs = {
            'stop': index in attribution.stopped,
            'limit': (None not in (actual, reference, limit) and (curtailment[index] or 0) > 0
                      and limit < reference and actual <= limit * (1 + attribution.limit_tolerance)),
            'lagging': (downtime[index] == 0 and curtailment[index] == 0
                        and (performance[index] or 0) > 0),
        }
        group = next((name for name in order if signs[name]), 'unexplained')
        groups[group] += total
    return groups


def record_loss_breakdown(job: GoalCalculation, stopped: set[int], positive_kwh: float,
                     coverage: Coverage, quality: Quality) -> None:
    """Сохранить разбивку F02 и применить правила о долях недовыработки.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
        stopped: Индексы меток с согласованной остановкой.
        positive_kwh: Положительная сумма потерь в кВт·ч для расчёта долей.
        coverage: Покрытие исходного показателя потерь.
        quality: Качество исходного показателя потерь.

    Raises:
        ZeroDivisionError: Сумма потерь равна нулю.
    """
    attribution = LossAttribution(stopped, job.plan.attribution_order,
                                  job.parameters['limit_tolerance'])
    job.data.loss_attributions[job.scope] = attribution
    groups = _sum_losses_by_cause(job, job.device, attribution)

    for name, value in groups.items():
        job.make_metric(f'{name}_kwh', value, 'kWh', coverage=coverage, quality=quality)
    shares = [job.make_metric(f'{name}_share', value / positive_kwh, '1', coverage=coverage,
                         quality=quality) for name, value in groups.items()]
    job.apply_rules(*shares, window='period')


def calculate_energy_losses(job: GoalCalculation) -> None:
    """Применять правила по окнам, суммируя только исходный Total независимо от разбивки.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
    """
    positive_kwh = negative_kwh = 0.0
    largest_residual = None
    components = ('performance_kwh', 'downtime_kwh', 'curtailment_kwh')
    for scope, facts, values in job.iter_measurement_windows():
        inputs = LossInputs(*(values.get(key) for key in LossInputs._fields))
        calculated = calculate_losses(inputs)
        if calculated.loss_residual_kwh is not None:
            if largest_residual is None or abs(calculated.loss_residual_kwh) > abs(largest_residual):
                largest_residual = calculated.loss_residual_kwh
        positive_kwh += calculated.positive_kwh or 0.0
        negative_kwh += calculated.negative_kwh or 0.0

        if inputs.lost_kwh is not None and all(name in values for name in components):
            residual = abs(inputs.lost_kwh - fsum(values[key] for key in components))
            facts.append(job.make_metric('absolute_residual_kwh', residual, 'kWh',
                                    scope=scope, keep=False))
        job.apply_rules(*facts, window='interval')

    job.make_metric('largest_signed_residual_kwh', largest_residual, 'kWh')
    channel = job.data.series[job.scope, TOTAL_LOSS_CHANNEL]
    coverage = channel.coverage()
    quality = Quality.VALID if coverage.usable == coverage.expected else Quality.PARTIAL
    if not coverage.usable:
        quality = Quality.MISSING if MISSING in channel.quality_codes else Quality.NOT_LOADED
    for name, value in [('positive', positive_kwh), ('negative', negative_kwh),
                        ('balance', positive_kwh + negative_kwh)]:
        job.make_metric(f'{name}_kwh', value if coverage.usable else None, 'kWh',
                   coverage=coverage, quality=quality)
    job.memory.current.limited |= coverage.usable != coverage.expected
    if coverage.usable == coverage.expected and positive_kwh == 0:
        job.memory.current.no_deviation = True
    else:
        stopped = match_stop_intervals(job, energy=True)
        if positive_kwh > 0:
            record_loss_breakdown(job, stopped, positive_kwh, coverage, quality)


def _record_power_deficit_episodes(job: GoalCalculation, times: list[datetime]) -> None:
    """Сохранить непрерывные провалы мощности с наибольшей потерей энергии.

    Остановка в журнале важнее уставки: при остановке уставка тоже падает.
    Без остановки контекст называет признак большинства интервалов.
    Совпадение по времени не доказывает причину провала.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
        times: Метки отклонений мощности в порядке времени.
    """
    power, potential, setpoint = (
        job.data.series[job.scope, TURBINE_CHANNEL_PREFIX + key].values
        for key in ('power_kw', 'potential_kw', 'setpoint_kw'))
    tolerance = 1 + job.parameters['limit_tolerance']
    stops = merge_stops((event for event, _ in job.data.read_journal(job.scope)), job.period)
    episodes = []
    for episode in series(times):
        signs = Counter()
        energy_kwh = 0.0
        for time in episode:
            index = (time - job.period.start) // STEP
            energy_kwh += (potential[index] - power[index]) / 6
            limit = setpoint[index]
            if limit is not None and 0 <= limit < potential[index] and power[index] <= limit * tolerance:
                signs['мощность не превышала пониженную уставку с учётом допуска'] += 1
            else:
                signs['явный признак ограничения уставкой не найден'] += 1
        overlaps = any(stop.start < episode[-1] + STEP and stop.end > episode[0] for stop in stops)
        sign = 'в это время была остановка' if overlaps else signs.most_common(1)[0][0]
        episodes.append((energy_kwh, episode, sign))
    episodes.sort(key=lambda item: (-item[0], item[1][0]))
    for energy_kwh, episode, sign in episodes[:LONGEST_EVENTS]:
        job.make_metric('episode_kwh', energy_kwh, 'kWh', context=sign,
                   scope=Scope(job.device, Period(episode[0], episode[-1] + STEP)))


def calculate_power_deficit(job: GoalCalculation) -> None:
    """Сопоставить мощность, потенциал и уставку на идентичных метках.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
    """
    maximum = moment = None
    intervals = 0
    comparable = 0
    rated_kw = job.data.assets[job.device].get('rated_kw') or 0
    lagging = []
    for scope, facts, values in job.iter_measurement_windows():
        job.apply_rules(*facts)
        if 'power_kw' in values and 'potential_kw' in values:
            comparable += 1
            deficit = max(0.0, values['potential_kw'] - values['power_kw'])
            if maximum is None or deficit > maximum:
                maximum, moment = deficit, scope.period.start
            intervals += int(deficit > 0)
            if rated_kw and deficit > rated_kw * job.parameters['load_fraction']:
                lagging.append(scope.period.start)

    expected = (job.period.end - job.period.start) // STEP
    complete = comparable == expected
    job.memory.current.limited |= not complete
    if maximum == 0 and complete:
        job.memory.current.no_deviation = True
    else:
        match_stop_intervals(job, energy=False)
        _record_power_deficit_episodes(job, lagging)
    if maximum is not None and rated_kw:
        job.make_metric('lag_seconds', len(lagging) * STEP.total_seconds(), 's')
    quality = Quality.VALID if complete else Quality.PARTIAL
    job.make_metric('deficit_kw', maximum, 'kW', coverage=Coverage(expected, comparable, comparable),
               quality=quality if comparable else Quality.MISSING)
    if maximum:
        job.make_metric('deficit_at', moment.isoformat(), 'UTC')
    job.make_metric('intervals', intervals if maximum is not None else None, 'count')


def calculate_monthly_energy(job: GoalCalculation) -> None:
    """Разбить период по месяцу UTC. КИУМ допустим только за полный календарный месяц.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
    """
    export = job.read_channels(job.device, job.channels)[TURBINE_CHANNEL_PREFIX + 'export_kwh']
    rated_kw = job.data.assets[job.device].get('rated_kw')
    start = job.period.start

    while start < job.period.end:
        next_month = start.replace(year=start.year + int(start.month == 12),
                                   month=start.month % 12 + 1, day=1, hour=0, minute=0)
        end = min(job.period.end, next_month)
        scope = Scope(job.device, Period(start, end))
        offset = (start - job.period.start) // STEP
        expected = (end - start) // STEP
        values = [value for value in export.values[offset:offset + expected] if value is not None]
        coverage = Coverage(expected, len(values), len(values))
        energy_kwh = fsum(values) if values else None
        factor = None
        if (start.day == 1 and start.hour == start.minute == 0 and end == next_month
                and len(values) == expected and rated_kw and rated_kw > 0):
            factor = energy_kwh / (rated_kw * expected / 6)

        job.make_metric('observed_mwh', energy_kwh / 1000 if values else None, 'MWh',
                   scope=scope, coverage=coverage,
                   quality=Quality.PARTIAL if 0 < len(values) < expected else None)
        job.make_metric('capacity_factor', factor, '1', scope=scope, coverage=coverage)
        job.apply_rules(job.make_metric('present', len(values), 'count', scope=scope),
                  job.make_metric('expected', expected, 'count', scope=scope))
        start = end


def _read_device_events(job: GoalCalculation, device: str) -> list[Event]:
    """Сохранить версии файлов и пример исходной строки каждого журнала."""
    rows = job.data.read_journal(Scope(device, job.period))
    references = {}
    for _, source in rows:
        references.setdefault(source.locator.split('#')[0], source)
    job.sources.update(dict.fromkeys(references.values()))
    if not rows:
        job.record_limitation(f'{job.check.goal}. {device} — нет записей, покрытие журнала неизвестно.')
    return [event for event, _ in rows]


def _format_event_type(job: GoalCalculation, code: str | None, message: str | None) -> str:
    """Назвать тип события: перевод из БЗ, затем код и исходное сообщение."""
    original = ' '.join(part for part in (code, message) if part)
    title = job.data.messages.get(message)
    return ' · '.join(part for part in (title, original) if part) or 'без кода'


def _record_longest_event(job: GoalCalculation, events: list[Event], slot: str) -> None:
    """Сохранить самые долгие закрытые события в границах запроса.

    Событие обрезается по периоду. Открытые записи не продлеваются.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
        events: События для сравнения по длительности.
        slot: Имя выходного показателя цели.
    """
    spans = []
    for event in events:
        if event.end is None:
            continue
        start, end = max(event.start, job.period.start), min(event.end, job.period.end)
        if start < end:
            spans.append((end - start, start, end, _format_event_type(job, event.code, event.message)))
    spans.sort(key=lambda span: (-span[0], span[1], span[3]))
    for duration, start, end, context in spans[:LONGEST_EVENTS]:
        job.make_metric(slot, duration.total_seconds(), 's',
                   scope=Scope(job.device, Period(start, end)), context=context)


def summarize_event_timeline(job: GoalCalculation) -> None:
    """Дать хронологическую сводку, не продолжая открытые события.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
    """
    entries = _read_device_events(job, job.device)
    if not entries:
        return
    # Informational без окончания — обычная отметка. Длительность важна только у Stop.
    open_stops = sum(event.end is None and event.status == 'Stop' for event in entries)
    job.apply_rules(job.make_metric('open_stops', open_stops, 'count'))
    job.memory.current.limited |= open_stops > 0
    job.make_metric('unknown_ends', sum(event.end is None for event in entries), 'count')
    job.make_metric('records', len(entries), 'count')
    for status, records in Counter(event.status for event in entries).most_common():
        job.make_metric('status_records', records, 'count', context=status)
    for label, event in [('first', entries[0]), ('last', entries[-1])]:
        job.make_metric(label, event.start.isoformat(), 'UTC')
    notable = [event for event in entries if event.status not in ('Informational', 'Warning')]
    _record_longest_event(job, notable, 'event_seconds')


def summarize_stops(job: GoalCalculation) -> None:
    """Объединить закрытые Stop в пределах одной турбины и периода запроса.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
    """
    entries = _read_device_events(job, job.device)
    if not entries:
        return
    spans = merge_stops(entries, job.period)
    duration = sum((span.end - span.start).total_seconds() for span in spans)
    job.apply_rules(job.make_metric('union_seconds', duration, 's'))
    job.make_metric('intervals', len(spans), 'count')
    groups = defaultdict(list)
    for event in entries:
        if event.status == 'Stop':
            groups[_format_event_type(job, event.code, event.message)].append(event)
    for context, group in groups.items():
        merged = merge_stops(group, job.period)
        if merged:
            seconds = sum((span.end - span.start).total_seconds() for span in merged)
            job.make_metric('type_seconds', seconds, 's', context=context)
            job.make_metric('type_stops', len(merged), 'count', context=context)
    _record_longest_event(job, [event for event in entries if event.status == 'Stop'], 'longest_seconds')


def group_communication_events(job: GoalCalculation) -> None:
    """Сравнить восстановления разных машин при точном совпадении начала связи.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
    """
    entries = [event for device in job.data.turbines for event in _read_device_events(job, device)]
    if not entries:
        return
    groups = recovery_times(event for event in entries if event.start >= job.period.start)
    group_count = 0
    for start, devices in groups.items():
        last_recovery = max(devices.values())
        spread_seconds = (last_recovery - min(devices.values())).total_seconds()
        scope = Scope(job.device, Period(start, min(last_recovery, job.period.end)))
        for device, restored in devices.items():
            job.make_metric('recovered_at', restored.isoformat(), 'UTC', scope=scope, context=device)

        matched = job.apply_rules(job.make_metric('devices', len(devices), 'count', scope=scope),
                            job.make_metric('spread', spread_seconds, 's', scope=scope))
        if job.plan.selection_rule in matched:
            group_count += 1
            job.make_metric('group_devices', len(devices), 'count', scope=scope)

    job.make_metric('group_count', group_count, 'count')


def _count_previous_stop_starts(job: GoalCalculation) -> dict[tuple[str, str, str], int] | None:
    """Сосчитать остановки за предшествующий период такой же длины.

    Пустой журнал не отличить от незагруженного, поэтому загрузку проверяем
    по каналу мощности. Если период загружен не весь, вернуть None.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.

    Returns:
        Число начал по машине, коду и сообщению или None без доступной истории.
    """
    start = job.period.start
    scope = Scope(job.device, Period(start - (job.period.end - start), start))
    rows = job.data.read_journal(scope)
    if not rows:
        return None
    key = TURBINE_CHANNEL_PREFIX + 'power_kw'
    if NOT_LOADED in job.data.load_channels(scope, (key,))[key].quality_codes:
        return None
    job.sources.update(dict.fromkeys(source for _, source in rows[:1]))
    events = (event for event, _ in rows if event.start >= scope.period.start)
    counts = stop_counts(events, int(job.parameters['days']))
    return {kind: starts for kind, (starts, _) in counts.items()}


def count_repeated_stops(job: GoalCalculation) -> None:
    """Разделять одинаковые коды с разными сообщениями и считать повторные типы.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
    """
    entries = _read_device_events(job, job.device)
    if not entries:
        return
    events = (event for event in entries if event.start >= job.period.start)
    counts = stop_counts(events, int(job.parameters['days']))
    repeated_types = 0
    for (_, code, message), (starts, peak) in counts.items():
        context = _format_event_type(job, code, message)
        job.make_metric('closed_starts', starts, 'count', context=context)
        fact = job.make_metric('peak_stops', peak, 'count', context=context)
        if job.plan.selection_rule in job.apply_rules(fact, context=context):
            repeated_types += 1

    previous = _count_previous_stop_starts(job)
    if previous is not None:
        for (_, code, message) in counts:
            job.make_metric('previous_starts', previous.get((job.device, code, message), 0), 'count',
                       context=_format_event_type(job, code, message))
        job.make_metric('total_starts', sum(starts for starts, _ in counts.values()), 'count')
        job.make_metric('previous_total', sum(previous.values()), 'count')

    job.data.repeats[job.scope] = repeated_types
    job.make_metric('repeated_types', repeated_types, 'count')


def _rank_devices_by_total(totals: dict[str, float]) -> dict[str, int]:
    """Упорядочить машины по убыванию; одинаковым значениям дать одинаковое место.

    Args:
        totals: Итоговые значения по идентификаторам машин.

    Returns:
        Места машин по идентификаторам.
    """
    ranks = {}
    previous = None
    rank = 0
    for position, device in enumerate(sorted(totals, key=totals.__getitem__, reverse=True), 1):
        if totals[device] != previous:
            rank = position
            previous = totals[device]
        ranks[device] = rank
    return ranks


def rank_maintenance_priorities(job: GoalCalculation) -> None:
    """Сопоставить недовыработку на общих метках и отдельно оценить повторы Stop.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
    """
    devices = job.data.turbines
    losses_by_device = {device: job.read_channels(device, job.channels)[TOTAL_LOSS_CHANNEL].values
                        for device in devices}
    totals = {
        device: fsum(max(value, 0) for value in values if value is not None)
        for device, values in losses_by_device.items() if any(value is not None for value in values)
    }
    common_indices = [index for index, row in enumerate(zip(*losses_by_device.values()))
                      if None not in row]

    job.make_metric('common', len(common_indices), 'count')
    changes = overlap = None
    energy_leaders = []
    if common_indices:
        shared = {device: fsum(max(values[index], 0) for index in common_indices)
                  for device, values in losses_by_device.items()}
        original_ranks = _rank_devices_by_total(totals)
        common_ranks = _rank_devices_by_total(shared)
        changes = sum(common_ranks[device] != original_ranks[device] for device in devices)
        for device, rank in common_ranks.items():
            job.make_metric('common_rank', rank, 'count', context=device)
            job.make_metric('common_kwh', shared[device], 'kWh', context=device)
        for device, rank in original_ranks.items():
            job.make_metric('loss_rank', rank, 'count', context=device)

        energy_leaders = [device for device, rank in common_ranks.items()
                          if rank == 1 and shared[device] > 0]
        if len(energy_leaders) == 1:
            leader, = energy_leaders
            attribution = job.data.loss_attributions.get(Scope(leader, job.period))
            if attribution is not None:
                job.sources.update(dict.fromkeys(
                    source for event, source in job.data.read_journal(Scope(leader, job.period))
                    if event.device == leader and event.status == 'Stop'
                ))
                groups = _sum_losses_by_cause(job, leader, attribution, common_indices)
                for group, energy_kwh in groups.items():
                    job.make_metric('leader_group_kwh', energy_kwh, 'kWh', context=group)

    frequencies = {device: job.data.repeats.get(Scope(device, job.period)) for device in devices}
    if frequencies and None not in frequencies.values():
        repeat_ranks = _rank_devices_by_total(frequencies)
        if max(frequencies.values()) > 0:
            for device, rank in repeat_ranks.items():
                job.make_metric('repeat_rank', rank, 'count', context=device)
            if energy_leaders:
                overlap = sum(repeat_ranks[device] == 1 for device in energy_leaders)

    job.apply_rules(job.make_metric('rank_changes', changes, 'count'),
              job.make_metric('shared_leaders', overlap, 'count'))


def _iter_device_samples(job: GoalCalculation, device: str) -> Iterator[Sample]:
    """Построить ряд в порядке полей Sample, сохраняя пропуски на общей сетке.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
        device: Идентификатор машины для чтения данных.

    Yields:
        Измерения машины по десятиминутным меткам.
    """
    columns = ('power_kw', 'rotor_rpm', 'ambient_c', 'oil_c', 'oil_pressure_bar',
               'metal_particles', 'wind_speed_ms', 'wind_sensor_2_ms', 'wind_direction_deg',
               'potential_kw', 'setpoint_kw', 'export_kwh', 'lost_kwh')
    job.read_channels(device, job.channels)
    scope = Scope(device, job.period)
    series_by_column = [job.data.series.get((scope, TURBINE_CHANNEL_PREFIX + column)) for column in columns]
    for index in range((job.period.end - job.period.start) // STEP):
        yield Sample(device, *(channel.values[index] if channel else None
                               for channel in series_by_column))


def detect_oil_heating(job: GoalCalculation) -> None:
    """Найти непрерывные серии нагрева относительно медианы рабочих аналогов.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
    """
    rated_kw = job.data.assets[job.device].get('rated_kw')
    if not rated_kw or rated_kw <= 0:
        job.record_limitation('Нет номинальной мощности для выбора аналогов.')
        return
    devices = job.data.turbines
    target = devices.index(job.device)
    band = rated_kw * job.parameters['load_fraction']
    comparable = 0
    hot_times = []
    samples = [_iter_device_samples(job, device) for device in devices]
    for index, fleet in enumerate(zip(*samples)):
        delta = oil_delta(
            fleet[target], fleet, band, minimum_peers=int(job.parameters['minimum_peers']),
            ambient_band_c=job.parameters['ambient_band_c'],
        )
        if delta is not None:
            comparable += 1
            if delta > job.parameters['delta_c']:
                hot_times.append(job.period.start + STEP * index)

    job.make_metric('comparable_hours', comparable / 6, 'h')
    accepted = []
    for episode in series(hot_times):
        scope = Scope(job.device, Period(episode[0], episode[-1] + STEP))
        fact = job.make_metric('run_length', len(episode), 'count', scope=scope)
        if job.plan.selection_rule in job.apply_rules(fact):
            accepted.append(episode)
            job.make_metric('episode_minutes', (scope.period.end - scope.period.start).total_seconds() / 60,
                       'min', scope=scope)
    job.make_metric('episode_count', len(accepted) if comparable else None, 'count')
    minutes = sum(len(episode) for episode in accepted) * STEP.total_seconds() / 60
    job.make_metric('total_minutes', minutes if comparable else None, 'min')
    job.data.hot_runs[job.scope] = accepted


def compare_oil_pressure(job: GoalCalculation) -> None:
    """Для серий родительской проверки сопоставить давление с предшествующим часом.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
    """
    episodes = job.data.hot_runs.get(job.scope, [])
    if not episodes:
        job.record_limitation('Нет подходящих эпизодов для сопоставления давления.')
        return
    samples = {job.period.start + STEP * index: sample
               for index, sample in enumerate(_iter_device_samples(job, job.device))}
    lower = compared = 0
    for episode in episodes:
        scope = Scope(job.device, Period(episode[0], episode[-1] + STEP))
        delta = pressure_delta(
            samples, episode, prior_steps=int(job.parameters['prior_steps']),
            rotor_band_rpm=job.parameters['rotor_band_rpm'],
        )
        particles = [samples[time].particles for time in episode if samples[time].particles is not None]
        job.make_metric('pressure_delta', delta, 'bar', scope=scope)
        change = None
        if delta is not None:
            before = median(samples[time].pressure for time in episode) - delta
            change = delta / before if before > 0 else None
        matched = job.apply_rules(job.make_metric('pressure_change', change, '1', scope=scope))
        compared += change is not None
        lower += job.plan.selection_rule in matched
        job.make_metric('particle_peak', max(particles, default=None), 'count', scope=scope)
    job.make_metric('lower_episodes', lower if compared else None, 'count')


def _minimum_comparison_size(job: GoalCalculation) -> int:
    """Прочитать проверенный при загрузке порог правила сравнения мощности."""
    return next(int(item.value) for rule in job.rules for item in rule.parameters
                if item.key == 'sample')


def compare_power_by_wind_bin(job: GoalCalculation) -> None:
    """Сравнить машины одинаковой высоты по общему диапазону скорости второго датчика.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
    """
    height = job.data.assets[job.device].get('height_m')
    pairs = defaultdict(list)
    target = list(_iter_device_samples(job, job.device))
    for peer in job.data.turbines:
        if peer == job.device or not height or job.data.assets[peer].get('height_m') != height:
            continue
        for index, (left, right) in enumerate(zip(target, _iter_device_samples(job, peer))):
            if (left.power or 0) <= 0 or (right.power or 0) <= 0:
                continue
            if left.sensor is None or right.sensor is None:
                continue
            if not job.parameters['min_speed'] <= left.sensor < job.parameters['max_speed']:
                continue
            if int(left.sensor) == int(right.sensor):
                pairs[peer, int(left.sensor)].append((left.power - right.power, index))

    minimum = _minimum_comparison_size(job)
    for (peer, speed), values in pairs.items():
        group = WindGroup(peer, speed, len(values), None, len(values) >= minimum)
        context = f'{job.device}–{peer}, ветер {speed}–{speed + 1} м/с'
        difference = median(value for value, _ in values)
        days = {(job.period.start + index * STEP).date() for _, index in values}
        job.make_metric('days', len(days), 'count', context=context)
        job.apply_rules(job.make_metric('median_delta', difference, 'kW', context=context, wind=group),
                  job.make_metric('count', len(values), 'count', context=context),
                  context=context)
    job.data.wind_pairs[job.scope] = pairs


def compare_power_by_sector(job: GoalCalculation) -> None:
    """Сравнить сектор на соседа с поперечным контролем в той же паре и группе ветра.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
    """
    directions = job.read_channels(job.device, job.channels)[TURBINE_CHANNEL_PREFIX + 'wind_direction_deg'].values
    width = job.parameters['width_deg']
    minimum = _minimum_comparison_size(job)
    for (peer, speed), values in job.data.wind_pairs.get(job.scope, {}).items():
        for device in (job.device, peer):
            job.read_channels(device,
                              (TURBINE_CHANNEL_PREFIX + 'power_kw', TURBINE_CHANNEL_PREFIX + 'wind_sensor_2_ms'))
        positions = [(job.data.assets[device].get('latitude'),
                      job.data.assets[device].get('longitude')) for device in (job.device, peer)]
        if any(None in point for point in positions):
            continue
        axis = bearing(*positions)
        sector, control = [], []
        for difference, index in values:
            direction = directions[index]
            if direction is None or not 0 <= direction <= 360:
                continue
            angle_gap_deg = angle_gap(direction, axis)
            if angle_gap_deg <= width:
                sector.append(difference)
            elif abs(angle_gap_deg - 90) <= width:
                control.append(difference)

        if sector and control:
            context = (f'{job.device}–{peer}, ветер {speed}–{speed + 1} м/с, '
                       f'наблюдений {len(sector)} и {len(control)}')
            control_median_kw = median(control)
            group = WindGroup(peer, speed, len(sector), len(control),
                              min(len(sector), len(control)) >= minimum)
            job.make_metric('control_delta', control_median_kw, 'kW', context=context, wind=group)
            job.apply_rules(job.make_metric('sector_delta', median(sector), 'kW', context=context, wind=group),
                      job.make_metric('sector_gap', median(sector) - control_median_kw, 'kW', context=context),
                      job.make_metric('smallest_sample', min(len(sector), len(control)), 'count',
                                 context=context),
                      context=context)


def calculate_energy_balance(job: GoalCalculation) -> None:
    """Сопоставить парк и сетевой счётчик только на общих заполненных окнах.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
    """
    meters = [device for device, props in job.data.assets.items() if props.get('kind') == 'meter']
    if len(meters) != 1 or not job.data.turbines:
        job.record_limitation('Не определён состав парка или сетевой счётчик.')
        return
    meter_key = 'meter_measurements.export_kwh'
    meter = job.read_channels(meters[0], (meter_key,))[meter_key]
    export_key = TURBINE_CHANNEL_PREFIX + 'export_kwh'
    turbines = [job.read_channels(device, (export_key,))[export_key] for device in job.data.turbines]

    common = 0
    farm_kwh = meter_kwh = 0.0
    for measured, *exports in zip(meter.values, *(channel.values for channel in turbines)):
        if measured is not None and None not in exports:
            common += 1
            meter_kwh += measured
            farm_kwh += fsum(exports)

    job.apply_rules(job.make_metric('common', common, 'count'))
    for key, value in [('farm', farm_kwh), ('meter', meter_kwh), ('difference', farm_kwh - meter_kwh)]:
        job.make_metric(f'{key}_kwh', value if common else None, 'kWh')


@dataclass(frozen=True, slots=True)
class CalculationSpec:
    """Контракт функции, включая допустимые показатели, параметры и способ отбора."""

    calculate: Callable[[GoalCalculation], None]
    outputs: tuple[str, ...]
    parameters: tuple[str, ...] = ()
    selection: bool = False
    summable: tuple[str, ...] = ()
    covered: tuple[str, ...] = ()


CALCULATION_SPECS = {
    'monthly_energy': CalculationSpec(
        calculate_monthly_energy, ('observed_mwh', 'capacity_factor', 'present', 'expected'),
        covered=('observed_mwh', 'capacity_factor'),
    ),
    'losses': CalculationSpec(
        calculate_energy_losses, ('positive_kwh', 'negative_kwh', 'balance_kwh', 'largest_signed_residual_kwh',
                 'absolute_residual_kwh', 'deviations', 'stop_intervals', 'verified_windows',
                 'stop_kwh', 'limit_kwh', 'lagging_kwh', 'unexplained_kwh',
                 'stop_share', 'limit_share', 'lagging_share', 'unexplained_share'),
        ('limit_tolerance', 'min_speed', 'max_speed'),
        summable=('positive_kwh', 'negative_kwh', 'balance_kwh',
                  'stop_kwh', 'limit_kwh', 'lagging_kwh', 'unexplained_kwh'),
    ),
    'priorities': CalculationSpec(
        rank_maintenance_priorities,
        ('common', 'common_rank', 'common_kwh', 'loss_rank', 'repeat_rank', 'rank_changes',
                     'shared_leaders', 'leader_group_kwh'),
    ),
    'timeline': CalculationSpec(
        summarize_event_timeline, ('open_stops', 'unknown_ends', 'records', 'status_records', 'first', 'last',
                   'event_seconds'),
    ),
    'stops': CalculationSpec(
        summarize_stops, ('union_seconds', 'intervals', 'type_seconds', 'type_stops', 'longest_seconds'),
    ),
    'communication': CalculationSpec(
        group_communication_events, ('devices', 'spread', 'recovered_at', 'group_devices', 'group_count'),
        selection=True,
    ),
    'low_power': CalculationSpec(
        calculate_power_deficit, ('deficit_kw', 'deficit_at', 'intervals', 'deviations', 'stop_intervals',
                    'lag_seconds', 'episode_kwh', 'verified_windows'),
        ('load_fraction', 'limit_tolerance', 'min_speed', 'max_speed'),
        covered=('deficit_kw',),
    ),
    'repeats': CalculationSpec(
        count_repeated_stops, ('closed_starts', 'peak_stops', 'repeated_types', 'previous_starts', 'total_starts',
                  'previous_total'), ('days',), selection=True,
    ),
    'temperature': CalculationSpec(
        detect_oil_heating, ('comparable_hours', 'run_length', 'episode_count', 'episode_minutes',
                      'total_minutes'),
        ('delta_c', 'load_fraction', 'ambient_band_c', 'minimum_peers'), selection=True,
    ),
    'pressure': CalculationSpec(
        compare_oil_pressure, ('pressure_delta', 'pressure_change', 'particle_peak', 'lower_episodes'),
        ('prior_steps', 'rotor_band_rpm'), selection=True,
    ),
    'wind_bins': CalculationSpec(
        compare_power_by_wind_bin, ('days', 'count', 'median_delta'), ('min_speed', 'max_speed')
    ),
    'sectors': CalculationSpec(
        compare_power_by_sector, ('sector_delta', 'control_delta', 'sector_gap', 'smallest_sample'), ('width_deg',),
    ),
    'balance': CalculationSpec(calculate_energy_balance, ('common', 'farm_kwh', 'meter_kwh', 'difference_kwh')),
    'coverage': CalculationSpec(
        check_channel_coverage, ('journal_records', 'longest_gap', 'present', 'expected'),
        covered=('present', 'expected'),
    ),
}


def sum_metrics(memory: WorkingMemory, parent: Check, children: tuple[Check, ...],
                slots: tuple[str, ...]) -> None:
    """Суммировать выбранные показатели одного периода и объединить покрытие.

    Args:
        memory: Факты и решения текущего запуска.
        parent: Родительская проверка.
        children: Дочерние проверки.
        slots: Показатели для суммирования по дочерним проверкам.
    """
    scopes = {child.scope for child in children}
    for slot in slots:
        key = f'{parent.goal}.{slot}'
        parts = [fact for fact in memory.facts.values() if fact.key == key and fact.scope in scopes]
        if (len(parts) != len(scopes) or any(part.coverage is None for part in parts)
                or len({part.unit for part in parts}) != 1):
            memory.record(parent, f'Нет сопоставимых итогов для {key}.', limitation=True)
            return
        coverage = Coverage(sum(part.coverage.expected for part in parts),
                            sum(part.coverage.present for part in parts),
                            sum(part.coverage.usable for part in parts))
        quality = Quality.VALID if coverage.usable == coverage.expected else Quality.PARTIAL
        if not coverage.usable:
            has_missing = any(part.quality == Quality.MISSING for part in parts)
            quality = Quality.MISSING if has_missing else Quality.NOT_LOADED
        value = fsum(part.value for part in parts if part.value is not None)
        sources = tuple(dict.fromkeys(source for part in parts for source in part.sources))
        memory.retain(Fact(f'{parent.scope.object_id}:{key}:{parent.scope.period.start}',
                           parent.scope, key, value if coverage.usable else None, parts[0].unit,
                           quality, coverage, sources, None))


def validate_operations(bundle: Bundle) -> None:
    """Проверить исполнимость поставки до приёма запросов и открытия снимка.

    Args:
        bundle: Проверенная поставка базы знаний.

    Raises:
        ContractError: План цели несовместим с доступными операциями или параметрами.
    """
    channels = {signal.key for signal in bundle.signals}
    for plan in bundle.execution:
        operation = CALCULATION_SPECS.get(plan.operation)
        if operation is None:
            raise ContractError(f'Неизвестная операция {plan.operation}')

        slots = operation.outputs
        available = {f'{plan.goal}.{slot}' for slot in slots}
        if plan.without_channels and plan.projection != 'channels':
            raise ContractError(f'Не задана проекция каналов {plan.goal}')
        if not available.issuperset((*plan.required_facts, *plan.without_channels)):
            raise ContractError(f'Неизвестный критерий результата {plan.goal}')
        answer_keys = {'answer.missing', 'answer.partial', 'answer.no_deviation'}
        supplied = answer_keys.intersection(dict(plan.templates))
        formatter = dict(plan.templates).get('display.formatter')
        if (supplied or formatter in ('low_power', 'losses')) and supplied != answer_keys:
            raise ContractError(f'Неполное описание ответа {plan.goal}')
        for slot, template in plan.templates:
            if slot == 'display.formatter':
                if template != plan.operation:
                    raise ContractError(f'Формат ответа не соответствует операции {plan.goal}')
                continue
            if slot == 'display.verdict_summary':
                if template != 'association':
                    raise ContractError(f'Неизвестный вид итога {plan.goal}')
                continue
            if slot in ('display.order', 'display.highlight', 'display.limit', 'display.remaining'):
                continue
            if slot in ('display.monthly', 'display.fields'):
                if not set(template.split()).issubset(slots):
                    raise ContractError(f'Неизвестное поле ответа {plan.goal}')
                continue
            if slot.startswith('text.'):
                continue
            if plan.explanation and slot in ('cause.confirmed', 'cause.supported',
                                              'cause.unconfirmed', 'cause.conflict'):
                continue
            if plan.explanation and slot in answer_keys:
                continue
            if slot not in slots:
                raise ContractError(f'Неизвестный показатель сводки {plan.goal}')
            uses_coverage = any(placeholder in template for placeholder in ('{channels}', '{usable}', '{expected}'))
            if uses_coverage and slot not in operation.covered + operation.summable:
                raise ContractError(f'У показателя {slot} нет покрытия')
        if not set(operation.summable).issuperset(plan.sum_slots):
            raise ContractError(f'Недопустимое суммирование {plan.goal}')
        if operation.selection != bool(plan.selection_rule):
            raise ContractError(f'Не задано правило отбора {plan.goal}')
        for condition, _ in plan.limitations:
            operator, _, slot = condition.partition('.')
            if condition == 'always' or (condition == 'no_evidence' and plan.explanation):
                continue
            if operator == 'channel' and slot in channels and plan.projection == 'channels':
                continue
            if operator not in {'zero', 'missing', 'present'} or slot not in slots:
                raise ContractError(f'Неизвестное условие ограничения {condition}')

        parameters = dict(plan.parameters)
        for name in ('days', 'minimum_peers', 'prior_steps'):
            if name in parameters and type(parameters[name]) is not int:
                raise ContractError(f'Ожидается целое значение {name}')
        if parameters.keys() != set(operation.parameters):
            raise ContractError(f'Неверный состав параметров {plan.goal}')
        expected_attribution = {'stop', 'limit', 'lagging'} if plan.operation == 'losses' else set()
        if (set(plan.attribution_order) != expected_attribution
                or len(plan.attribution_order) != len(expected_attribution)):
            raise ContractError(f'Некорректный порядок признаков {plan.goal}')
        if plan.aggregate not in (None, 'sum'):
            raise ContractError(f'Неизвестная агрегация {plan.aggregate}')
        if plan.operation in ('wind_bins', 'sectors'):
            minimums = [item.value for production in bundle.productions
                        if production.rule.goal == plan.goal
                        for item in production.rule.parameters if item.key == 'sample']
            if len(minimums) != 1 or minimums[0] <= 0 or int(minimums[0]) != minimums[0]:
                raise ContractError(f'Требуется один порог размера выборки {plan.goal}')
        if 'min_speed' in parameters and parameters['min_speed'] >= parameters['max_speed']:
            raise ContractError('Пустой диапазон скоростей ветра')
