"""Подготовка данных для строк ответа из фактов завершённой экспертизы."""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass

from .domain import Check, Fact, Memory, Outcome, Period, Scalar, Verification

SHOWN = 5


@dataclass(frozen=True, slots=True)
class DisplayValue:
    """Значение с указанием способа отображения, без округления или локализации."""

    style: str
    arguments: tuple['AnswerValue', ...]


@dataclass(frozen=True, slots=True)
class AnswerRow:
    """Параметры шаблона, подготовленные из снимка, и группа в отчёте."""

    section: str
    template: str
    values: tuple[tuple[str, 'AnswerValue'], ...] = ()


AnswerValue = Scalar | DisplayValue | AnswerRow


def format_as(style: str, *arguments: AnswerValue) -> DisplayValue:
    """Указать представление числового значения, даты или списка.

    Args:
        style: Способ отображения значения.
        *arguments: Аргументы выбранного форматирования.

    Returns:
        Значение с указанием способа форматирования.
    """
    return DisplayValue(style, arguments)


def row(key: str, *, section: str | None = None, **values: AnswerValue) -> AnswerRow:
    """Передать параметры текста БЗ без подстановки.

    Args:
        key: Ключ текста в базе знаний.
        section: Раздел ответа. По умолчанию используется ключ шаблона.
        **values: Именованные параметры для подстановки в шаблон.

    Returns:
        Строка с ключом шаблона и параметрами.
    """
    return AnswerRow(section or key, f'text.{key}', tuple(values.items()))


class AnswerIndex:
    """Общие для всех вопросов одного запуска факты, маршруты и примеры правил."""

    def __init__(self, memory: Memory) -> None:
        """Индексировать сохранённые факты и решения в порядке выдачи."""
        self.rows: dict[str, list[Fact]] = defaultdict(list)
        self.devices: dict[Check, set[str]] = defaultdict(set)
        self.matches: dict[str, list[Fact]] = defaultdict(list)
        by_id = {fact.id: fact for fact in memory.facts}
        for fact in memory.facts:
            if fact.value is not None:
                self.rows[fact.key].append(fact)
        for decision in memory.decisions:
            goal = decision.check.goal
            if decision.rule.id.endswith('.route'):
                self.devices[decision.check].update(
                    child.scope.object_id for child in decision.follow_up if child.goal == goal
                )
            elif decision.outcome == 'matched':
                self.matches[goal].extend(by_id[key] for key in decision.evidence)


class OutcomeFacts:
    """Факты одного вопроса. Чужие машины того же запуска в ответ не попадают."""

    def __init__(
        self, outcome: Outcome, memory: Memory, index: AnswerIndex | None = None,
    ) -> None:
        """Определить исполнителей вопроса по записи маршрута в памяти.

        Args:
            outcome: Результат одного вопроса.
            memory: Факты и решения текущего запуска.
            index: Индекс фактов и решений текущего запуска.
        """
        self.outcome = outcome
        self.scope = outcome.check.scope
        self.goal = outcome.check.goal
        self.memory = memory
        self.index = index or AnswerIndex(memory)
        self.devices = sorted(self.index.devices[outcome.check] or {self.scope.object_id})
        self.owners = {*self.devices, self.scope.object_id}
        self.several = len(self.devices) > 1

    def rows(self, slot: str, device: str | None = None) -> list[Fact]:
        """Найти известные значения показателя. Ключ с точкой относится к другой цели.

        Args:
            slot: Имя выходного показателя цели.
            device: Идентификатор машины. При None фильтр по машине не применяется.

        Returns:
            Факты с известными значениями в порядке записи.
        """
        key = slot if '.' in slot else f'{self.goal}.{slot}'
        return [fact for fact in self.index.rows[key] if fact.scope.object_id in self.owners
                and (device is None or fact.scope.object_id == device)]

    def period_fact(self, slot: str, device: str | None = None) -> Fact | None:
        """Найти итог за весь период запроса, исключая эпизоды и группы.

        Args:
            slot: Имя выходного показателя цели.
            device: Идентификатор машины. При None фильтр по машине не применяется.

        Returns:
            Итог без дополнительного контекста или None при отсутствии.
        """
        for fact in self.rows(slot, device):
            if fact.scope.period == self.scope.period and not fact.context:
                return fact
        return None

    def value(self, slot: str, device: str | None = None) -> Scalar | None:
        """Получить значение за период, сохраняя пропуски.

        Args:
            slot: Имя выходного показателя цели.
            device: Идентификатор машины. При None фильтр по машине не применяется.

        Returns:
            Значение итогового факта или None при отсутствии.
        """
        fact = self.period_fact(slot, device)
        return fact.value if fact else None

    def by_device(self, slot: str) -> list[tuple[str, float]]:
        """Упорядочить машины по убыванию показателя за период.

        Args:
            slot: Имя выходного показателя цели.

        Returns:
            Пары идентификатора машины и числового значения.
        """
        pairs = [(device, self.value(slot, device)) for device in self.devices]
        return sorted((pair for pair in pairs if pair[1] is not None),
                      key=lambda pair: (-pair[1], pair[0]))

    def matched(self) -> list[Fact]:
        """Вернуть входы сработавших правил этой цели.

        Память хранит один пример на машину, правило и контекст. Поэтому метод
        годится для показателей с контекстом, а эпизоды считает сама операция.

        Returns:
            Факты, использованные в сохранённых примерах сработавших правил.
        """
        return [fact for fact in self.index.matches[self.goal]
                if fact.scope.object_id in self.devices]

    def owner(self, fact: Fact) -> str:
        """Идентификатор машины для подписи в отчёте парка.

        Args:
            fact: Факт с областью, значением и качеством.

        Returns:
            Идентификатор объекта для группового ответа или пустая строка.
        """
        return fact.scope.object_id if self.several else ''


def _monthly_energy(data: OutcomeFacts) -> list[AnswerRow]:
    """F01. Сумма, лучший и худший месяц, неполные месяцы."""
    months = data.rows('observed_mwh')
    if not months:
        return [row('missing')]
    total = sum(fact.value for fact in months)
    lines = [row('total', energy=format_as('energy', 1000 * total))]
    totals = defaultdict(float)
    periods = defaultdict(float)
    for fact in months:
        totals[fact.scope.object_id] += fact.value
        periods[fact.scope.period] += fact.value

    expected_months = (data.scope.period.end.year - data.scope.period.start.year) * 12
    expected_months += data.scope.period.end.month - data.scope.period.start.month
    end = data.scope.period.end
    expected_months += int((end.day, end.hour, end.minute) != (1, 0, 0))
    complete = len(months) == expected_months * len(data.devices) and all(
        fact.coverage and fact.coverage.usable == fact.coverage.expected for fact in months
    )
    if complete and len(set(totals.values())) > 1:
        order = sorted(totals, key=totals.get, reverse=True)
        best, worst = order[0], order[-1]
        lines.append(row(
            'machines', best=format_as('turbine', best), worst=format_as('turbine', worst),
            best_energy=format_as('energy', 1000 * totals[best]),
            worst_energy=format_as('energy', 1000 * totals[worst]),
        ))

    def month(period: Period) -> DisplayValue:
        """Данные для подписи календарного месяца и его наблюдаемой энергии.

        Args:
            period: Период для подписи месяца.

        Returns:
            Месяц с годом и границами неполного периода.
        """
        return format_as('pattern', '{}, {}', format_as('month', period.start),
                       format_as('energy', 1000 * periods[period]))

    boundaries = (data.scope.period.start, end)
    full_months = all((date.day, date.hour, date.minute) == (1, 0, 0) for date in boundaries)
    if complete and full_months and len(set(periods.values())) > 1:
        lines.append(row('months', best=month(max(periods, key=periods.get)),
                               worst=month(min(periods, key=periods.get))))
    if not complete:
        lines.append(row('limited'))
    factors = data.rows('capacity_factor')
    if len(factors) == 1:
        factor = factors[0]
        start = factor.scope.period.start
        lines.append(row('factor', owner=format_as('owner', data.owner(factor)),
                         month=format_as('month_name', start), year=start.year,
                         share=format_as('percent', factor.value, 1)))
    elif factors:
        low = min(factors, key=lambda fact: fact.value)
        high = max(factors, key=lambda fact: fact.value)
        lines.append(row('factor_range', low=format_as('percent', low.value, 1),
                         high=format_as('percent', high.value, 1)))
    gaps = [fact for fact in months if fact.coverage and fact.coverage.usable < fact.coverage.expected]
    if gaps:
        worst = min(gaps, key=lambda fact: fact.coverage.usable / fact.coverage.expected)
        start = worst.scope.period.start
        share = worst.coverage.usable / worst.coverage.expected
        lines.append(row('gaps', count=len(gaps), total=len(months),
                         owner=format_as('owner_lower', data.owner(worst)),
                         month=format_as('month_name', start), year=start.year,
                         share=format_as('percent', share, 1)))
    return lines


def _zero_answer(data: OutcomeFacts, metric: Fact | None) -> list[AnswerRow]:
    """Выбрать текст БЗ по итогу движка и покрытию нулевого показателя.

    Args:
        data: Факты и результаты проверок для текущего вопроса.
        metric: Показатель для уточнения ответа, если он доступен.

    Returns:
        Строки о нулевом отклонении или ограниченном покрытии.
    """
    if metric is None:
        return [AnswerRow('missing', 'answer.missing')]
    if data.outcome.cause == 'no_deviation':
        return [AnswerRow('no_deviation', 'answer.no_deviation')]

    coverage = metric.coverage
    if coverage and 0 < coverage.usable < coverage.expected:
        return [AnswerRow('partial', 'answer.partial',
                          (('usable', coverage.usable), ('expected', coverage.expected)))]
    return []


def _losses(data: OutcomeFacts) -> list[AnswerRow]:
    """F02. Сколько потеряно, на что пришлось, какая машина теряет больше."""
    target = data.scope.object_id if data.several else data.devices[0]
    total = data.period_fact('positive_kwh', target)
    if total is None:
        return _zero_answer(data, None)

    positive = total.value
    if positive == 0:
        lines = _zero_answer(data, total)
    else:
        names = ('lagging', 'stop', 'limit', 'unexplained')
        groups = {name: data.value(f'{name}_kwh', target) for name in names}
        available = [name for name, value in groups.items() if value is not None and value > 0]
        order = sorted(available, key=groups.get, reverse=True)
        lines = [row('total', energy=format_as('energy', positive))]
        lines.extend(row('group', name=format_as('loss_group', name),
                         energy=format_as('energy', groups[name]),
                         share=format_as('percent', groups[name] / positive))
                     for name in order)
        if 'stop' in order and not data.several:
            longest = max(data.rows('F05.longest_seconds', target),
                          key=lambda fact: fact.value, default=None)
            if longest:
                lines.append(row('journal', event=longest.context,
                                       duration=format_as('duration', longest.value)))
    if data.several and positive:
        ranking = data.by_device('positive_kwh')
        items = [format_as('pattern', '{} — {}', device, format_as('energy', value))
                 for device, value in ranking]
        lines.append(row('devices', items=format_as('join', ', ', *items)))
    negative = data.value('negative_kwh', target)
    if negative:
        lines.append(row('surplus', energy=format_as('energy', -negative)))
    coverage = total.coverage
    if positive and coverage and coverage.usable < coverage.expected:
        share = coverage.usable / coverage.expected
        lines.append(row('coverage', share=format_as('percent', share, 1)))
    return lines


def _priorities(data: OutcomeFacts) -> list[AnswerRow]:
    """F03. С какой машины начать и почему."""
    totals = {fact.context: fact.value for fact in data.rows('common_kwh')}
    ranks = sorted(data.rows('common_rank'), key=lambda fact: (fact.value, fact.context))
    if not ranks:
        lines = [row('missing')]
    elif not any(totals.values()):
        lines = [row('no_loss')]
    else:
        leaders = [fact.context for fact in ranks if fact.value == 1]
        energy = format_as('energy', totals[leaders[0]])
        if len(leaders) == 1:
            lines = [row('leader', device=leaders[0], loss=row('leader_loss', energy=energy))]
        else:
            lines = [row('tied', devices=', '.join(leaders), energy=energy)]
        items = (format_as('pattern', '{} ({})', fact.context,
                           format_as('energy', totals[fact.context])) for fact in ranks)
        lines.append(row('ordering', items=format_as('join', ', ', *items)))
    repeats = {fact.scope.object_id: fact.value for fact in data.memory.facts
               if fact.key == 'F08.repeated_types' and fact.value}
    if repeats:
        top = max(repeats.values())
        leaders = sorted(device for device, count in repeats.items() if count == top)
        lines.append(row('repeats', devices=', '.join(leaders),
                               count=format_as('plural', int(top), 'тип', 'типа', 'типов')))
    changes = data.value('rank_changes')
    if changes:
        lines.append(row('changed'))
    return lines


def _timeline(data: OutcomeFacts) -> list[AnswerRow]:
    """F04. Состав журнала и самые долгие события по порядку времени."""
    records = data.by_device('records')
    if not records:
        return [row('missing')]
    count = int(sum(value for _, value in records))
    first = min(fact.value for fact in data.rows('first'))
    last = max(fact.value for fact in data.rows('last'))
    records_text = format_as('plural', count, 'запись', 'записи', 'записей')
    lines = [row('total', records=records_text, first=format_as('moment', first), last=format_as('moment', last))]
    statuses = defaultdict(int)
    for fact in data.rows('status_records'):
        statuses[fact.context] += fact.value
    lines.append(row('statuses', items=format_as('join', ', ', *(
        format_as('pattern', '{} — {}', format_as('journal_status', name), format_as('number', statuses[name]))
        for name in sorted(statuses, key=statuses.get, reverse=True)))))
    longest = sorted(data.rows('event_seconds'), key=lambda fact: -fact.value)[:SHOWN]
    if longest:
        lines.append(row('longest'))
        lines.extend(
            row('event', time=format_as('moment', fact.scope.period.start), owner=format_as('owner', data.owner(fact)),
                      event=fact.context, duration=format_as('duration', fact.value))
            for fact in sorted(longest, key=lambda fact: fact.scope.period.start))
    opened = int(sum(value for _, value in data.by_device('open_stops')))
    if opened:
        lines.append(row('open', count=format_as('plural', opened, 'остановка', 'остановки', 'остановок')))
    return lines


def _stops(data: OutcomeFacts) -> list[AnswerRow]:
    """F05. Время простоя и на что оно ушло."""
    ranking = data.by_device('union_seconds')
    if not ranking:
        return [row('missing')]
    total = sum(value for _, value in ranking)
    if not total:
        return [row('empty')]
    count = int(sum(value for _, value in data.by_device('intervals')))
    stops = format_as('plural', count, 'остановка', 'остановки', 'остановок')
    if data.several:
        lines = [row('fleet', duration=format_as('duration', total), stops=stops),
                 row('devices', items=format_as('join', ', ', *(
                     format_as('pattern', '{} — {}', device, format_as('duration', value))
                     for device, value in ranking)))]
    else:
        lines = [row('single', device=format_as('title', format_as('turbine', data.devices[0])),
                           duration=format_as('duration', total), stops=stops)]
    types = defaultdict(float)
    counts = defaultdict(int)
    for fact in data.rows('type_seconds'):
        types[fact.context] += fact.value
    for fact in data.rows('type_stops'):
        counts[fact.context] += fact.value
    lines.extend([
        row('kind', event=context, duration=format_as('duration', types[context]),
                  count=format_as('plural', counts[context], 'остановка', 'остановки', 'остановок'))
        for context in sorted(types, key=types.get, reverse=True)])
    longest = max(data.rows('longest_seconds'), key=lambda fact: fact.value, default=None)
    if longest:
        device = format_as('pattern', '{}, ', format_as('turbine', longest.scope.object_id)) if data.several else ''
        lines.append(row('longest', time=format_as('moment', longest.scope.period.start), owner=device,
                               event=longest.context, duration=format_as('duration', longest.value)))
    return lines


def _communication(data: OutcomeFacts) -> list[AnswerRow]:
    """F06. Когда связь терялась сразу у нескольких машин."""
    count = data.value('group_count')
    if count is None:
        return [row('missing')]
    if not count:
        return [row('empty')]
    lines = [row('total', count=format_as('plural', int(count), 'раз', 'раза', 'раз'))]
    groups = {fact.scope.period for fact in data.rows('group_devices')}
    recovered = defaultdict(list)
    for fact in data.rows('recovered_at'):
        recovered[fact.scope.period].append(fact)
    episodes = []
    for period in sorted(groups, key=lambda period: period.start):
        rows = sorted(recovered[period], key=lambda fact: fact.value)
        names = ', '.join(sorted(fact.context for fact in rows))
        recovery = ''
        if rows and rows[0].value != rows[-1].value:
            recovery = row('recovered', device=rows[-1].context)
        episodes.append(row('episode', time=format_as('moment', period.start), devices=names,
                            duration=format_as('duration', (period.end - period.start).total_seconds()),
                            recovery=recovery))
    return lines + episodes


def _low_power(data: OutcomeFacts) -> list[AnswerRow]:
    """F07. Насколько и когда мощность отставала от модели."""
    maximum = data.period_fact('deficit_kw')
    if maximum is None or maximum.value == 0:
        return _zero_answer(data, maximum)

    deficit = maximum.value
    lines = [row('peak', power=format_as('number', deficit), time=format_as('moment', data.value('deficit_at')))]
    lagging = data.value('lag_seconds')
    if lagging == 0:
        lines.append(row('minor'))
    elif lagging:
        lines.append(row('duration', duration=format_as('duration', lagging)))
        episodes = sorted(data.rows('episode_kwh'), key=lambda fact: -fact.value)
        if episodes:
            lines.append(row('episodes'))
        for fact in episodes:
            period = fact.scope.period
            lines.append(row('episode', time=format_as('moment', period.start),
                                   duration=format_as('duration', (period.end - period.start).total_seconds()),
                                   energy=format_as('energy', fact.value), context=fact.context))
    return lines


def _frequency(data: OutcomeFacts) -> list[AnswerRow]:
    """Сравнить число остановок с предшествующим периодом той же длины."""
    current, previous = data.by_device('total_starts'), data.by_device('previous_total')
    if not previous or len(previous) < len(data.by_device('repeated_types')):
        return [row('missing_previous')]
    now, before = (int(sum(value for _, value in pairs)) for pairs in (current, previous))
    word = 'больше' if now > before else 'меньше'
    if now == before:
        lines = [row('equal', count=format_as('number', now))]
    else:
        lines = [row('changed', direction=word, now=format_as('number', now),
                     before=format_as('number', before))]
    earlier = {(fact.scope.object_id, fact.context): fact.value for fact in data.rows('previous_starts')}
    changes = [(fact.value - earlier.get((fact.scope.object_id, fact.context), 0), fact)
               for fact in data.rows('closed_starts')]
    growth, fact = max(changes, key=lambda item: item[0], default=(0, None))
    if growth > 0:
        lines.append(row('growth', owner=format_as('owner', data.owner(fact)), event=fact.context,
                               before=format_as('number', fact.value - growth), now=format_as('number', fact.value)))
    return lines


def _repeats(data: OutcomeFacts) -> list[AnswerRow]:
    """F08. Какие остановки повторялись, по исходам правила отбора."""
    if not data.by_device('repeated_types'):
        return [row('missing')]
    peaks = [fact for fact in data.matched() if fact.key == 'F08.peak_stops']
    if not peaks:
        return [row('empty'),
                *_frequency(data)]
    peaks.sort(key=lambda fact: (-fact.value, fact.scope.object_id, fact.context))
    totals = {(fact.scope.object_id, fact.context): fact.value for fact in data.rows('closed_starts')}
    top = peaks[0]
    total = format_as('number', totals[top.scope.object_id, top.context])
    owner = row('peak_owner', device=top.scope.object_id) if data.several else ''
    lines = [row('peak', event=top.context, peak=format_as('number', top.value), total=total, owner=owner)]
    lines.extend([
        row('event', owner=format_as('owner', data.owner(fact)), event=fact.context, peak=format_as('number', fact.value),
                  count=format_as('number', totals[fact.scope.object_id, fact.context])) for fact in peaks[1:]])
    return lines + _frequency(data)


def _heating(data: OutcomeFacts) -> list[AnswerRow]:
    """F09. Серии нагрева, принятые правилом."""
    hours = data.by_device('comparable_hours')
    if not any(value for _, value in hours):
        return [row('missing')]
    episodes = sorted(data.rows('episode_minutes'), key=lambda fact: -fact.value)
    compared = row('fleet_compared' if data.several else 'compared',
                         duration=format_as('duration', 3600 * sum(value for _, value in hours)))
    if not episodes:
        return [row('empty'), compared]
    total = sum(fact.value for fact in episodes)
    count = format_as('plural', len(episodes), 'раз', 'раза', 'раз')
    lines = [row('total', count=count, duration=format_as('duration', 60 * total))]
    if data.several:
        lines.append(row('devices', items=format_as('join', ', ', *(
            format_as('pattern', '{} — {}', device, format_as('duration', 60 * value))
            for device, value in data.by_device('total_minutes')))))
    lines.extend([
        row('episode', time=format_as('moment', fact.scope.period.start), owner=format_as('owner', data.owner(fact)),
                  duration=format_as('duration', 60 * fact.value))
        for fact in episodes])
    return [*lines, compared]


def _pressure(data: OutcomeFacts) -> list[AnswerRow]:
    """F10. Что происходило с давлением и частицами во время нагрева."""
    episodes = data.rows('F09.episode_minutes')
    if not episodes:
        return [row('missing')]
    changes = sorted(data.rows('pressure_change'), key=lambda fact: fact.value)
    lower = int(data.value('lower_episodes') or 0)
    cases = format_as('plural', len(episodes), 'случая', 'случаев', 'случаев')
    if not changes:
        lines = [row('unavailable', cases=cases)]
    elif lower:
        lines = [row('lower', lower=lower, count=len(changes))]
    else:
        lines = [row('empty')]
    lines.extend([row('change', time=format_as('moment', fact.scope.period.start), share=format_as('percent', abs(fact.value)),
                                  direction='ниже' if fact.value < 0 else 'выше')
                       for fact in changes])
    if changes and len(changes) < len(episodes):
        lines.append(row('excluded', count=len(episodes) - len(changes)))
    if changes:
        lines.append(row('units'))
    particles = data.rows('particle_peak')
    if particles:
        peak = max(fact.value for fact in particles)
        lines.append(row('particles', peak=format_as('number', peak)) if peak
                     else row('no_particles'))
    return lines


def _wind_comparison(data: OutcomeFacts) -> list[AnswerRow]:
    """Показать срабатывания только среди пригодных групп направления или скорости."""
    rows = data.rows('sector_delta') or data.rows('median_delta')
    usable = [fact for fact in rows if fact.wind and fact.wind.eligible]
    if not usable:
        return [row('missing')]

    matched = {fact.id for fact in data.matched()}
    hits = [fact for fact in usable if fact.id in matched]
    if hits:
        lines = [row('hits', hits=len(hits), count=len(usable))]
    else:
        lines = [row('empty', count=len(usable))]
    if len(usable) < len(rows):
        lines.append(row('excluded', count=len(rows) - len(usable)))

    controls = {(fact.scope.object_id, fact.wind): fact.value
                for fact in data.rows('control_delta')}
    details = []
    for fact in hits or usable:
        group = fact.wind
        device = fact.scope.object_id
        control = ''
        if group.control is not None:
            control = row('control', difference=format_as('compared', controls[device, group]),
                          count=group.control)
        details.append(row('group', device=device, peer=group.peer_id, low=group.speed_ms,
                           high=group.speed_ms + 1, difference=format_as('compared', fact.value),
                           count=group.observations, control=control))
    return lines + details


def _balance(data: OutcomeFacts) -> list[AnswerRow]:
    """F13. Сходится ли отдача турбин с показаниями счётчика."""
    difference = data.value('difference_kwh')
    if difference is None:
        meters = [fact for fact in data.memory.facts if fact.key == 'F14.present'
                  and fact.context == 'meter_measurements.export_kwh']
        if meters and not any(fact.value for fact in meters):
            return [row('meter_missing')]
        return [row('missing')]
    farm, meter = data.value('farm_kwh'), data.value('meter_kwh')
    share = row('export_share', share=format_as('percent', abs(difference) / farm, 1)) if farm else ''
    side = 'меньше' if difference >= 0 else 'больше'
    common = data.value('common')
    expected = (data.scope.period.end - data.scope.period.start).total_seconds() / 600
    lead = row('difference', energy=format_as('energy', abs(difference)), side=side, share=share)
    return [lead if difference else row('equal'),
            row('exports', farm=format_as('energy', farm), meter=format_as('energy', meter)),
            row('coverage', share=format_as('percent', common / expected, 1))]


def _quality(data: OutcomeFacts) -> list[AnswerRow]:
    """F14. Какие каналы неполны и где самый длинный разрыв."""
    rows = data.rows('present')
    if not rows:
        return [row('missing')]
    gaps = {(fact.scope.object_id, fact.context): fact.value for fact in data.rows('longest_gap')}
    partial = [fact for fact in rows if fact.coverage.usable < fact.coverage.expected]
    empty = [fact for fact in partial if not fact.coverage.usable]
    total = format_as('plural', len(rows), 'канала', 'каналов', 'каналов')
    if len(empty) == len(rows):
        return [row('empty')]
    if not partial:
        return [row('complete', total=total)]
    lines = [row('gaps', count=len(partial), total=total)]
    partial.sort(key=lambda fact: (fact.coverage.usable / fact.coverage.expected,
                                   fact.scope.object_id, fact.context))
    details = []
    for fact in partial:
        share = fact.coverage.usable / fact.coverage.expected
        if not fact.coverage.usable:
            details.append(row('channel_empty', section='channel',
                               owner=format_as('owner', data.owner(fact)), channel=fact.context))
        else:
            gap = format_as('duration', gaps[fact.scope.object_id, fact.context])
            details.append(row('channel_gap', section='channel', owner=format_as('owner', data.owner(fact)),
                               channel=fact.context, share=format_as('percent', share, 1), gap=gap))
    return lines + details


_PREPARERS: dict[str, Callable[[OutcomeFacts], list[AnswerRow]]] = {
    'monthly_energy': _monthly_energy, 'losses': _losses, 'priorities': _priorities,
    'timeline': _timeline, 'stops': _stops, 'communication': _communication,
    'low_power': _low_power, 'repeats': _repeats, 'temperature': _heating,
    'pressure': _pressure, 'wind_bins': _wind_comparison, 'sectors': _wind_comparison,
    'balance': _balance, 'coverage': _quality,
}


def prepare_answer(
    outcome: Outcome, memory: Memory, operation: str, index: AnswerIndex | None = None,
) -> tuple[AnswerRow, ...]:
    """Подготовить строки известной операции, сохраняя исходные значения.

    Args:
        outcome: Результат одного вопроса.
        memory: Факты и решения текущего запуска.
        operation: Имя обработчика ответа из базы знаний.
        index: Индекс фактов и решений текущего запуска.

    Returns:
        Строки ответа до подстановки значений в шаблоны.
    """
    prepare = _PREPARERS.get(operation)
    return tuple(prepare(OutcomeFacts(outcome, memory, index))) if prepare else ()


_VERDICT_PRIORITY = {
    status: index for index, status in enumerate((
        'conflict', 'confirmed', 'supported', 'insufficient', 'against', 'refuted', 'unchecked',
    ))
}


def _verification_order(item: Verification) -> tuple[int, int]:
    """Сначала существенный статус, затем самая большая группа этого статуса."""
    return _VERDICT_PRIORITY[item.status], -item.count


def prepare_verdict(outcome: Outcome, *, association_summary: bool = False) -> tuple[AnswerRow, ...]:
    """Подготовить итог и сгруппировать свидетельства внутри каждой версии.

    Счётчики по разным версиям и единицам не складываются. Подтверждение
    состояния ротора на метке сохраняется отдельно от причины за период.

    Args:
        outcome: Результат одного вопроса.
        association_summary: Добавить общий вывод о связи признаков.

    Returns:
        Строки заключения с основаниями и следующим шагом, если он доступен.
    """
    reviews = outcome.verifications
    if not reviews:
        if outcome.cause:
            key = outcome.cause if outcome.cause != 'supported' else 'unconfirmed'
            return (AnswerRow(key, key),)
        if outcome.status == 'conflict':
            return (AnswerRow('conflict', 'conflict'),)
        if outcome.status in ('insufficient', 'partial'):
            return (AnswerRow('insufficient', 'insufficient'),
                    AnswerRow('inspect_sources', 'inspect_sources'))
        return ()

    # Места в разных выборках несопоставимы. Для парка сохраняем сводку по статусам.
    separate = len({(row.example.object_id, row.unit) for row in reviews if row.rank}) > 1

    def priority(item: Verification) -> tuple[int, int, int]:
        """Выбрать порядок вывода с учётом конфликтов и сопоставимости мест.

        Args:
            item: Группа результатов проверки одной версии.

        Returns:
            Ключ сортировки по конфликту, месту версии или статусу группы.
        """
        status, size = _verification_order(item)
        if item.status == 'conflict':
            return (0, status, size)
        if not separate and item.rank and item.status in ('confirmed', 'supported'):
            return (1, item.rank, status)
        return (2, status, size)

    main = min(reviews, key=priority)
    scoped = outcome.cause is not None or association_summary
    conclusion = None
    if outcome.cause == 'conflict' or outcome.status == 'conflict' or main.status == 'conflict':
        conclusion = 'scoped_conflict'
    elif outcome.cause == 'confirmed':
        conclusion = 'confirmed'
    elif scoped:
        if any(row.unit == 'interval' and row.status == 'confirmed' for row in reviews):
            conclusion = 'rotor_stopped'
        elif main.status == 'supported':
            conclusion = 'scoped_support' if main.unit == 'interval' else 'association'
        elif all(item.status == 'insufficient' for item in reviews):
            conclusion = 'small_sample'
        else:
            conclusion = 'no_support'

    lines = [AnswerRow(conclusion, conclusion)] if conclusion else []
    groups = defaultdict(list)
    for item in reviews:
        groups[item.hypothesis, item.unit].append(item)
    for items in sorted(groups.values(), key=lambda items: min(map(priority, items))):
        chosen = min(items, key=priority)
        if chosen.status in ('insufficient', 'unchecked') and not scoped:
            values = (('statement', chosen.statement), ('reason', chosen.reason))
            lines.append(AnswerRow('unavailable', 'unavailable', values))
            continue
        if chosen.unit == 'period' or (not scoped and len(items) == 1 and chosen.count == 1):
            values = (('reason', chosen.reason), ('measurements', chosen.measurements))
            lines.append(AnswerRow('example', 'example' if chosen.measurements else 'reason', values))
            continue
        total = sum(item.count for item in items)
        count = sum(item.count for item in items if item.status == chosen.status and
                    (not scoped or item.reason == chosen.reason))
        values = (('reason', chosen.reason), ('unit', format_as('verification_unit', chosen.unit)),
                  ('count', count), ('total', total))
        lines.append(AnswerRow('counted', 'counted', values))
        if not scoped and any(item.status in ('insufficient', 'unchecked') for item in items):
            lines.append(AnswerRow('partly_unavailable', 'partly_unavailable'))

    if outcome.status in ('partial', 'insufficient'):
        lines.append(AnswerRow('limited', 'limited'))
    if all(item.status == 'unchecked' for item in reviews):
        lines.append(AnswerRow('choose_period', 'choose_period'))
    elif main.next_step:
        lines.append(AnswerRow('next_step', 'next_step', (('action', main.next_step),)))
    return tuple(lines)
