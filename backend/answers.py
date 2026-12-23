"""Прямые ответы на вопросы F01–F14 по фактам завершённого запуска.

Модуль только пересказывает готовые факты: не читает БД, не применяет пороги
и не делает новых выводов. Какие типы событий считать повторами или нагревом,
решают правила базы знаний, здесь используются их исходы.
"""

import re
from collections import defaultdict
from collections.abc import Callable
from datetime import datetime

from .domain import Fact, Memory, Outcome, Period

MONTHS = ('января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа',
          'сентября', 'октября', 'ноября', 'декабря')
MONTH_NAMES = ('январь', 'февраль', 'март', 'апрель', 'май', 'июнь', 'июль', 'август',
               'сентябрь', 'октябрь', 'ноябрь', 'декабрь')
STATUSES = {
    'Informational': 'информационные', 'Warning': 'предупреждения', 'Stop': 'остановки',
    'Communication': 'потеря связи', 'Curtailment': 'ограничение мощности',
}
LOSS_GROUPS = {
    'lagging': 'потери, отнесённые поставщиком к производительности',
    'stop': 'совпадение с закрытой остановкой',
    'limit': 'признаки ограничения мощности',
    'unexplained': 'без явного признака',
}
SHOWN = 5


def number(value: float, digits: int = 0) -> str:
    """Записать число по-русски: запятая, неразрывные разряды, настоящий минус."""
    text = f'{abs(value):,.{digits}f}'.replace(',', '\u00a0').replace('.', ',')
    if ',' in text:
        text = text.rstrip('0').rstrip(',')
    return ('−' if value < 0 and text != '0' else '') + text


def plural(count: int, one: str, few: str, many: str) -> str:
    """Согласовать существительное с целым числом."""
    tail = count % 100
    if tail in range(11, 15) or count % 10 in (0, *range(5, 10)):
        word = many
    else:
        word = one if count % 10 == 1 else few
    return f'{number(count)}\u00a0{word}'


def energy(kwh: float) -> str:
    """Показать энергию из кВт·ч, начиная с тысячи — в МВт·ч."""
    if abs(kwh) >= 1000:
        return number(kwh / 1000, 1) + '\u00a0МВт·ч'
    return number(kwh, 1) + '\u00a0кВт·ч'


def duration(seconds: float) -> str:
    """Показать длительность двумя старшими единицами."""
    if seconds < 60:
        return f'{number(seconds)}\u00a0с'
    minutes = round(seconds / 60)
    days, rest = divmod(minutes, 1440)
    hours, minutes = divmod(rest, 60)
    parts = [(days, 'сут'), (hours, 'ч'), (minutes, 'мин')]
    return ' '.join(f'{value}\u00a0{unit}' for value, unit in parts if value)


def moment(value: datetime | str) -> str:
    """Записать дату и время UTC, например «4 января 2022, 22:51»."""
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return f'{value.day}\u00a0{MONTHS[value.month - 1]} {value.year}, {value:%H:%M}'


def percent(share: float, digits: int = 0) -> str:
    """Записать долю в процентах, не превращая неполные данные в 100 %."""
    text = number(share * 100, digits)
    if share < 1 and text == '100':
        text = number(int(share * 10000) / 100, 2)
        text = 'почти 100' if text == '100' else text
    return text + '\u00a0%'


def turbine(device: str) -> str:
    """Назвать машину по идентификатору каталога."""
    return f'турбина {device}' if device.isdigit() else device


def more(items: list[str]) -> list[str]:
    """Ограничить перечень, прямо сообщив, сколько строк не показано."""
    if len(items) <= SHOWN + 1:
        return items
    return [*items[:SHOWN], f'И ещё {len(items) - SHOWN}: полный список в показателях.']


def title(text: str) -> str:
    """Начать строку с заглавной буквы, не меняя остальные."""
    return text[:1].upper() + text[1:]


class Facts:
    """Факты одного вопроса. Чужие машины того же запуска в ответ не попадают."""

    def __init__(self, outcome: Outcome, memory: Memory) -> None:
        """Определить исполнителей вопроса по записи маршрута в памяти."""
        self.outcome = outcome
        self.scope = outcome.check.scope
        self.goal = outcome.check.goal
        self.memory = memory
        self.devices = sorted({
            child.scope.object_id for decision in memory.decisions
            if decision.check == outcome.check and decision.rule.id.endswith('.route')
            for child in decision.follow_up if child.goal == self.goal
        } or {self.scope.object_id})
        self.several = len(self.devices) > 1
        self.index: dict[str, list[Fact]] = defaultdict(list)
        for fact in memory.facts:
            if fact.value is not None and fact.scope.object_id in (*self.devices, self.scope.object_id):
                self.index[fact.key].append(fact)

    def rows(self, slot: str, device: str | None = None) -> list[Fact]:
        """Найти известные значения показателя. Ключ с точкой относится к другой цели."""
        key = slot if '.' in slot else f'{self.goal}.{slot}'
        return [fact for fact in self.index[key]
                if device is None or fact.scope.object_id == device]

    def value(self, slot: str, device: str | None = None) -> float | None:
        """Взять единственный показатель за весь период запроса."""
        for fact in self.rows(slot, device):
            if fact.scope.period == self.scope.period and not fact.context:
                return fact.value
        return None

    def by_device(self, slot: str) -> list[tuple[str, float]]:
        """Упорядочить машины по убыванию показателя за период."""
        pairs = [(device, self.value(slot, device)) for device in self.devices]
        return sorted((pair for pair in pairs if pair[1] is not None),
                      key=lambda pair: (-pair[1], pair[0]))

    def matched(self) -> list[Fact]:
        """Вернуть входы сработавших правил этой цели.

        Память хранит один пример на машину, правило и контекст. Поэтому метод
        годится для показателей с контекстом, а эпизоды считает сама операция.
        """
        facts = {fact.id: fact for fact in self.memory.facts}
        result = []
        for decision in self.memory.decisions:
            if (decision.outcome == 'matched' and not decision.rule.id.endswith('.route')
                    and decision.check.goal == self.goal
                    and decision.check.scope.object_id in self.devices):
                result.extend(facts[item] for item in decision.evidence)
        return result

    def owner(self, fact: Fact) -> str:
        """Подписать строку машиной, только если их несколько."""
        return title(turbine(fact.scope.object_id)) + ': ' if self.several else ''


def _output(data: Facts) -> list[str]:
    """F01. Сумма, лучший и худший месяц, неполные месяцы."""
    months = data.rows('observed_mwh')
    if not months:
        return ['Данных о выработке за этот период нет.']
    lines = [f'За период выработано {energy(1000 * sum(fact.value for fact in months))}.']
    totals = defaultdict(float)
    periods = defaultdict(float)
    for fact in months:
        totals[fact.scope.object_id] += fact.value
        periods[fact.scope.period] += fact.value
    if len(totals) > 1:
        order = sorted(totals, key=totals.get, reverse=True)
        lines.append(f'Больше всех — {turbine(order[0])}, {energy(1000 * totals[order[0]])}. '
                     f'Меньше всех — {turbine(order[-1])}, {energy(1000 * totals[order[-1]])}.')
    if len(periods) > 1:
        def month(period: Period) -> str:
            start = period.start
            return (f'{MONTH_NAMES[start.month - 1]} {start.year}, '
                    f'{energy(1000 * periods[period])}')
        lines.append(f'Лучший месяц — {month(max(periods, key=periods.get))}. '
                     f'Худший — {month(min(periods, key=periods.get))}.')
    factors = data.rows('capacity_factor')
    if len(factors) == 1:
        lines.append(f'Это {percent(factors[0].value, 1)} от выработки на полной мощности (КИУМ).')
    elif factors:
        low = min(factors, key=lambda fact: fact.value)
        high = max(factors, key=lambda fact: fact.value)
        lines.append(f'КИУМ по месяцам и машинам — от {percent(low.value, 1)} '
                     f'до {percent(high.value, 1)}.')
    gaps = [fact for fact in months if fact.coverage and fact.coverage.usable < fact.coverage.expected]
    if gaps:
        worst = min(gaps, key=lambda fact: fact.coverage.usable / fact.coverage.expected)
        start = worst.scope.period.start
        lines.append(
            f'Сумма занижена: данные неполные в {len(gaps)} из {len(months)} месячных рядов. Хуже всего — '
            f'{data.owner(worst).lower()}{MONTH_NAMES[start.month - 1]} {start.year}, есть '
            f'{percent(worst.coverage.usable / worst.coverage.expected, 1)} значений.')
    return lines


def _losses(data: Facts) -> list[str]:
    """F02. Сколько потеряно, на что пришлось, какая машина теряет больше."""
    target = data.scope.object_id if data.several else data.devices[0]
    positive = data.value('positive_kwh', target)
    if positive is None:
        return ['Посчитать недовыработку нельзя: за этот период нет данных о потерях.']
    if positive == 0:
        lines = ['На доступных метках недовыработки нет.']
    else:
        groups = {name: data.value(f'{name}_kwh', target) or 0 for name in LOSS_GROUPS}
        order = sorted((name for name in groups if groups[name] > 0), key=groups.get, reverse=True)
        lines = [f'Недовыработка за период — {energy(positive)}.']
        lines.extend(f'{title(LOSS_GROUPS[name])} — {energy(groups[name])}, '
                     f'{percent(groups[name] / positive)}.' for name in order)
        if 'stop' in order and not data.several:
            types = sorted(data.rows('F05.type_seconds', target), key=lambda fact: -fact.value)
            if types:
                lines.append(f'Больше всего времени в журнале остановок занимает запись «{types[0].context}», '
                             f'{duration(types[0].value)}.')
    if data.several and positive:
        ranking = data.by_device('positive_kwh')
        lines.append('По турбинам: ' + ', '.join(
            f'{device} — {energy(value)}' for device, value in ranking) + '.')
    negative = data.value('negative_kwh', target)
    if negative:
        lines.append(f'В остальное время выработка была выше модельной, всего на {energy(-negative)}. '
                     'Из недовыработки эта энергия не вычтена.')
    balance = next(iter(data.rows('balance_kwh', target)), None)
    if balance and balance.coverage and balance.coverage.usable < balance.coverage.expected:
        share = balance.coverage.usable / balance.coverage.expected
        lines.append(f'Данные о потерях есть за {percent(share, 1)} времени, остальное не учтено.')
    return lines


def _priorities(data: Facts) -> list[str]:
    """F03. С какой машины начать и почему."""
    totals = {fact.scope.object_id: fact.value for fact in data.memory.facts
              if fact.key == 'F02.positive_kwh' and fact.value is not None
              and fact.scope.object_id != data.scope.object_id}
    order = [fact.context for fact in sorted(data.rows('common_rank'), key=lambda fact: fact.value)]
    if not order:
        return ['Очередь не построить: нет интервалов с данными о потерях по всем турбинам.']
    first = order[0]
    loss = f': у неё наибольшая недовыработка, {energy(totals[first])}' if first in totals else ''
    lines = [f'Начните с турбины {first}{loss}.']
    lines.append('Очередь по недовыработке: ' + ', '.join(
        f'{device} ({energy(totals[device])})' if device in totals else device
        for device in order) + '.')
    repeats = {fact.scope.object_id: fact.value for fact in data.memory.facts
               if fact.key == 'F08.repeated_types' and fact.value}
    if repeats:
        top = max(repeats.values())
        leaders = sorted(device for device, count in repeats.items() if count == top)
        lines.append(f'Повторяющихся остановок больше всего у {"турбин" if len(leaders) > 1 else "турбины"} '
                     f'{", ".join(leaders)}: {plural(int(top), "тип", "типа", "типов")}.')
    changes = data.value('rank_changes')
    if changes:
        lines.append('Очередь построена по интервалам, где есть данные всех турбин. '
                     'Без этого условия порядок другой.')
    return lines


def _events(data: Facts) -> list[str]:
    """F04. Состав журнала и самые долгие события по порядку времени."""
    records = data.by_device('records')
    if not records:
        return ['Записей в журнале за этот период нет.']
    count = int(sum(value for _, value in records))
    first = min(fact.value for fact in data.rows('first'))
    last = max(fact.value for fact in data.rows('last'))
    lines = [f'В журнале {plural(count, "запись", "записи", "записей")}: '
             f'первая {moment(first)}, последняя {moment(last)}.']
    statuses = defaultdict(int)
    for fact in data.rows('status_records'):
        statuses[fact.context] += fact.value
    lines.append('Из них ' + ', '.join(
        f'{STATUSES.get(name, name)} — {number(statuses[name])}'
        for name in sorted(statuses, key=statuses.get, reverse=True)) + '.')
    longest = sorted(data.rows('event_seconds'), key=lambda fact: -fact.value)[:SHOWN]
    if longest:
        lines.append('Самые долгие события по порядку:')
        lines.extend(
            f'{moment(fact.scope.period.start)} — {data.owner(fact)}{fact.context}, '
            f'{duration(fact.value)}'
            for fact in sorted(longest, key=lambda fact: fact.scope.period.start))
    opened = int(sum(value for _, value in data.by_device('open_stops')))
    if opened:
        lines.append(f'Без времени окончания — {plural(opened, "остановка", "остановки", "остановок")}.')
    return lines


def _stops(data: Facts) -> list[str]:
    """F05. Время простоя и на что оно ушло."""
    ranking = data.by_device('union_seconds')
    if not ranking:
        return ['Записей в журнале за этот период нет, поэтому длительность остановок неизвестна.']
    total = sum(value for _, value in ranking)
    if not total:
        if any(fact.value for fact in data.rows('F04.open_stops')):
            return ['Есть остановки без окончания. Длительность по ним неизвестна.']
        return ['Остановок за этот период в журнале нет.']
    count = int(sum(value for _, value in data.by_device('intervals')))
    stops = plural(count, 'остановка', 'остановки', 'остановок')
    if data.several:
        lines = [f'Турбины простояли в сумме {duration(total)}, {stops}.',
                 'По турбинам: ' + ', '.join(
                     f'{device} — {duration(value) if value else "без остановок"}'
                     for device, value in ranking) + '.']
    else:
        lines = [f'{title(turbine(data.devices[0]))} простояла {duration(total)}, {stops}.']
    types = defaultdict(float)
    counts = defaultdict(int)
    for fact in data.rows('type_seconds'):
        types[fact.context] += fact.value
    for fact in data.rows('type_stops'):
        counts[fact.context] += fact.value
    lines.extend(more([
        f'{context} — {duration(types[context])}, '
        f'{plural(counts[context], "остановка", "остановки", "остановок")}'
        for context in sorted(types, key=types.get, reverse=True)]))
    longest = max(data.rows('longest_seconds'), key=lambda fact: fact.value, default=None)
    if longest:
        device = f'{turbine(longest.scope.object_id)}, ' if data.several else ''
        lines.append(f'Самая долгая началась {moment(longest.scope.period.start)} — '
                     f'{device}{longest.context}, {duration(longest.value)}.')
    return lines


def _communication(data: Facts) -> list[str]:
    """F06. Когда связь терялась сразу у нескольких машин."""
    count = data.value('group_count')
    if count is None:
        return ['Записей в журнале за этот период нет, поэтому о потерях связи судить нельзя.']
    if not count:
        return ['В закрытых записях не найдено одновременных групповых потерь связи.']
    lines = [f'Связь пропадала сразу у нескольких турбин '
             f'{plural(int(count), "раз", "раза", "раз")}.']
    groups = {fact.scope.period for fact in data.rows('group_devices')}
    recovered = defaultdict(list)
    for fact in data.rows('recovered_at'):
        recovered[fact.scope.period].append(fact)
    episodes = []
    for period in sorted(groups, key=lambda period: period.start):
        rows = sorted(recovered[period], key=lambda fact: fact.value)
        names = ', '.join(sorted(fact.context for fact in rows))
        text = (f'{moment(period.start)} — турбины {names}, до {duration((period.end - period.start).total_seconds())}')
        if rows and rows[0].value != rows[-1].value:
            text += f'; последней вернулась турбина {rows[-1].context}'
        episodes.append(text)
    return lines + more(episodes)


def _low_power(data: Facts) -> list[str]:
    """F07. Насколько и когда мощность отставала от модели."""
    deficit = data.value('deficit_kw')
    if deficit is None:
        return ['Сравнить мощность с модельной нельзя: за этот период нет данных.']
    if not deficit:
        return ['На доступных метках мощность не опускалась ниже модельной.']
    lines = [f'Сильнее всего турбина отстала от модели {moment(data.value("deficit_at"))}: '
             f'не хватало {number(deficit)}\u00a0кВт.']
    lagging = data.value('lag_seconds')
    if lagging == 0:
        lines.append('Заметных провалов мощности не было, остальные расхождения мелкие.')
    elif lagging:
        lines.append(f'Заметные провалы мощности заняли в сумме {duration(lagging)}.')
        episodes = sorted(data.rows('episode_kwh'), key=lambda fact: -fact.value)
        if episodes:
            lines.append('Самые дорогие провалы:')
        for fact in episodes:
            period = fact.scope.period
            lines.append(f'{moment(period.start)} — {duration((period.end - period.start).total_seconds())}, '
                         f'не выработано {energy(fact.value)}, {fact.context}')
    return lines


def _frequency(data: Facts) -> list[str]:
    """Сравнить число остановок с предшествующим периодом той же длины."""
    current, previous = data.by_device('total_starts'), data.by_device('previous_total')
    if not previous or len(previous) < len(data.by_device('repeated_types')):
        return ['С предыдущим периодом сравнить нельзя: он загружен не полностью.']
    now, before = (int(sum(value for _, value in pairs)) for pairs in (current, previous))
    word = 'больше' if now > before else 'меньше'
    lines = [f'Остановок {word}, чем за предыдущий период такой же длины: {number(now)} против '
             f'{number(before)}.' if now != before else
             f'Остановок столько же, сколько за предыдущий период такой же длины: {number(now)}.']
    earlier = {(fact.scope.object_id, fact.context): fact.value for fact in data.rows('previous_starts')}
    changes = [(fact.value - earlier.get((fact.scope.object_id, fact.context), 0), fact)
               for fact in data.rows('closed_starts')]
    growth, fact = max(changes, key=lambda item: item[0], default=(0, None))
    if growth > 0:
        lines.append(f'Сильнее всего выросло: {data.owner(fact)}{fact.context}, было '
                     f'{number(fact.value - growth)}, стало {number(fact.value)}.')
    return lines


def _repeats(data: Facts) -> list[str]:
    """F08. Какие остановки повторялись, по исходам правила отбора."""
    if not data.by_device('repeated_types'):
        return ['Записей в журнале за этот период нет, поэтому о повторах судить нельзя.']
    peaks = [fact for fact in data.matched() if fact.key == 'F08.peak_stops']
    if not peaks:
        return ['Частых повторов одной и той же остановки нет.',
                *_frequency(data)]
    peaks.sort(key=lambda fact: (-fact.value, fact.scope.object_id, fact.context))
    totals = {(fact.scope.object_id, fact.context): fact.value for fact in data.rows('closed_starts')}
    top = peaks[0]
    total = number(totals[top.scope.object_id, top.context])
    lines = [f'Чаще всего повторялась остановка «{top.context}»: до '
             f'{number(top.value)} за неделю, всего {total} за период'
             + (f' у турбины {top.scope.object_id}.' if data.several else '.')]
    lines.extend(more([
        f'{data.owner(fact)}{fact.context} — до {number(fact.value)} за неделю, '
        f'всего {number(totals[fact.scope.object_id, fact.context])}' for fact in peaks[1:]]))
    return lines + _frequency(data)


def _heating(data: Facts) -> list[str]:
    """F09. Серии нагрева, принятые правилом."""
    hours = data.by_device('comparable_hours')
    if not any(value for _, value in hours):
        return ['Оценить нагрев нельзя: соседние турбины не работали в похожем режиме.']
    episodes = sorted(data.rows('episode_minutes'), key=lambda fact: -fact.value)
    compared = f'Сравнение возможно за {duration(3600 * sum(value for _, value in hours))} работы'
    compared += ' всех турбин в сумме.' if data.several else '.'
    if not episodes:
        return ['Масло не было заметно теплее, чем у соседних турбин в похожем режиме.', compared]
    total = sum(fact.value for fact in episodes)
    lines = [f'Масло редуктора было заметно теплее, чем у соседних турбин: '
             f'{plural(len(episodes), "раз", "раза", "раз")}, всего {duration(60 * total)}.']
    if data.several:
        lines.append('По турбинам: ' + ', '.join(
            f'{device} — {duration(60 * value) if value else "не было"}'
            for device, value in data.by_device('total_minutes')) + '.')
    lines.extend(more([
        f'{moment(fact.scope.period.start)} — {data.owner(fact)}{duration(60 * fact.value)}'
        for fact in episodes]))
    return [*lines, compared]


def _pressure(data: Facts) -> list[str]:
    """F10. Что происходило с давлением и частицами во время нагрева."""
    episodes = data.rows('F09.episode_minutes')
    if not episodes and not any(value for _, value in data.by_device('F09.comparable_hours')):
        return ['Нет сопоставимых температурных наблюдений для проверки давления.']
    if not episodes:
        return ['Проверять нечего: заметного нагрева масла за этот период не было.']
    changes = sorted(data.rows('pressure_change'), key=lambda fact: fact.value)
    lower = int(data.value('lower_episodes') or 0)
    cases = plural(len(episodes), 'случая', 'случаев', 'случаев')
    if not changes:
        lines = [f'Связь нагрева с давлением не проверить: ни для одного из {cases} нет сравнимого '
                 'часа до нагрева.']
    elif lower:
        lines = [f'Давление масла при нагреве было заметно ниже, чем за час до него, '
                 f'в {lower} из {plural(len(changes), "проверенного случая", "проверенных случаев", "проверенных случаев")}.']
    else:
        lines = ['Заметного снижения давления масла при нагреве не было.']
    lines.extend(more([f'{moment(fact.scope.period.start)} — {percent(abs(fact.value))} {"ниже" if fact.value < 0 else "выше"}'
                       for fact in changes]))
    if changes and len(changes) < len(episodes):
        lines.append(f'Ещё для {len(episodes) - len(changes)} сравнить не с чем: '
                     'за час до нагрева обороты были другими или данных нет.')
    if changes:
        lines.append('Изменение дано в процентах: масштаб давления в исходном файле вызывает сомнения.')
    particles = data.rows('particle_peak')
    if particles:
        peak = max(fact.value for fact in particles)
        lines.append(f'Счётчик металлических частиц показывал до {number(peak)}.' if peak
                     else 'Счётчик металлических частиц во время нагрева показывал ноль.')
    return lines


def _compared(delta: float) -> str:
    """Назвать разницу мощностей словом вместо знака."""
    return f'на {number(abs(delta), 1)}\u00a0кВт {"меньше" if delta < 0 else "больше"}'


def _pair(context: str) -> tuple[str, str, str]:
    """Разобрать подпись сравнения «1–2, ветер 6–7 м/с»."""
    match = re.match(r'(.+?)–(.+?), ветер (\S+ м/с)', context)
    return match.groups() if match else ('', context, '')


def _wind(data: Facts) -> list[str]:
    """F11. Сравнение с каждой соседней машиной при одинаковом ветре."""
    counts = {(fact.scope.object_id, fact.context): fact.value for fact in data.rows('count')}
    pairs = defaultdict(list)
    for fact in data.rows('median_delta'):
        left, right, wind = _pair(fact.context)
        pairs[left, right].append((counts[fact.scope.object_id, fact.context], fact.value, wind))
    if not pairs:
        return ['Сравнить не с чем: нет времени, когда соседние турбины той же высоты работали '
                'при одинаковом ветре.']
    incomplete = sum(row.count for row in data.outcome.verifications
                     if row.hypothesis == 'H_BIN' and row.status == 'insufficient'
                     and row.unit == 'comparison')
    if incomplete == len(data.rows('median_delta')):
        return ['Для вывода об отставании в каждом диапазоне слишком мало наблюдений.']
    worse = defaultdict(int)
    for context in {fact.context for fact in data.matched()}:
        left, right, _ = _pair(context)
        worse[left, right] += 1
    lines = [f'Сравнений с малой выборкой без оценки — {incomplete}.'] if incomplete else []
    for (left, right), rows in sorted(pairs.items()):
        if (right, left) in pairs and left > right:
            continue
        common = max(rows)
        ranges = plural(len(rows), 'диапазона', 'диапазонов', 'диапазонов')
        parts = [f'{turbine(device)} заметно отстаёт в {count} из {ranges} ветра'
                 for device, count in ((left, worse[left, right]), (right, worse[right, left])) if count]
        lines.append(f'{title(turbine(left))} и {right}: {"; ".join(parts) or "заметное отставание не установлено"}. '
                     f'При самом частом ветре {common[2]} турбина {left} выдаёт {_compared(common[1])}.')
    if data.several:
        laggards = sorted({left for (left, _), count in worse.items() if count})
        if not laggards:
            return ['На проверенных диапазонах заметное отставание не установлено.', *lines]
        return [f'При одинаковом ветре от соседних заметно отстают турбины: {", ".join(laggards)}.', *lines]
    name = title(turbine(data.devices[0]))
    rivals = sorted(right for (_, right), count in worse.items() if count)
    if rivals:
        return [f'{name} при одинаковом ветре заметно отстаёт от соседних: {", ".join(rivals)}.', *lines]
    return [f'{name}. В проверенных диапазонах заметное отставание не установлено.', *lines]


def _sectors(data: Facts) -> list[str]:
    """F12. Зависит ли отставание от того, что ветер дует со стороны соседа."""
    rows = data.rows('sector_delta')
    if not rows:
        return ['Проверить нельзя: не было ветра со стороны соседних турбин или поперечного ветра '
                'для сравнения.']
    control = {(fact.scope.object_id, fact.context): fact.value for fact in data.rows('control_delta')}
    worse = {(fact.scope.object_id, fact.context) for fact in data.matched()}
    unavailable = sum(item.count for item in data.outcome.verifications
                      if item.status in ('insufficient', 'conflict'))
    if unavailable == len(rows):
        return ['Сравнений с достаточным числом наблюдений нет. Влияние направления не оценено.']
    if unavailable and not worse:
        return [f'В доступных сравнениях усиление отставания не выявлено. '
                f'Без оценки осталось сравнений: {unavailable}.']
    if not worse:
        return ['Когда ветер дует со стороны соседней турбины, отставание не становится заметно больше.']
    lines = [f'Когда ветер дует со стороны соседней турбины, отставание заметно больше в {len(worse)} из '
             f'{plural(len(rows) - unavailable, "сравнения", "сравнений", "сравнений")}.']

    if unavailable:
        lines.append(f'Сравнений без оценки из-за недостатка данных — {unavailable}.')

    def sizes(fact: Fact) -> list[int]:
        return [int(part) for part in re.findall(r'\d+', fact.context.partition('наблюдений')[2])]

    # Сначала сравнения, где меньшая из двух выборок больше: им можно верить сильнее.
    ranked = sorted((fact for fact in rows if (fact.scope.object_id, fact.context) in worse),
                    key=lambda fact: -min(sizes(fact), default=0))
    for fact in ranked[:SHOWN]:
        left, right, wind = _pair(fact.context)
        usual = control[fact.scope.object_id, fact.context]
        lines.append(f'Ветер {wind} со стороны {right}: турбина {left} выдаёт '
                     f'{_compared(fact.value)}, чем {right}, а при поперечном ветре — '
                     f'{_compared(usual)}. Наблюдений {" и ".join(map(str, sizes(fact)))}.')
    if len(ranked) > SHOWN:
        lines.append('Показаны сравнения с наибольшим числом наблюдений.')
    return lines


def _balance(data: Facts) -> list[str]:
    """F13. Сходится ли отдача турбин с показаниями счётчика."""
    difference = data.value('difference_kwh')
    if difference is None:
        meters = [fact for fact in data.memory.facts if fact.key == 'F14.present'
                  and fact.context == 'meter_measurements.export_kwh']
        if meters and not any(fact.value for fact in meters):
            return ['Сверить нельзя: сетевой счётчик за этот период не передал ни одного '
                    'значения отдачи.']
        return ['Сверить нельзя: нет интервалов, где есть показания и счётчика, и всех турбин.']
    farm, meter = data.value('farm_kwh'), data.value('meter_kwh')
    share = f', {percent(abs(difference) / farm, 1)} от отдачи турбин' if farm else ''
    side = 'меньше' if difference >= 0 else 'больше'
    common = data.value('common')
    expected = (data.scope.period.end - data.scope.period.start).total_seconds() / 600
    return [f'Счётчик показал на {energy(abs(difference))} {side}, чем отдали турбины{share}.',
            f'Турбины отдали {energy(farm)}, счётчик насчитал {energy(meter)}.',
            f'Сравнение охватывает {percent(common / expected, 1)} периода.']


def _quality(data: Facts) -> list[str]:
    """F14. Какие каналы неполны и где самый длинный разрыв."""
    rows = data.rows('present')
    if not rows:
        return ['Данных за этот период нет.']
    gaps = {(fact.scope.object_id, fact.context): fact.value for fact in data.rows('longest_gap')}
    partial = [fact for fact in rows if fact.coverage.usable < fact.coverage.expected]
    empty = [fact for fact in partial if not fact.coverage.usable]
    total = plural(len(rows), 'канала', 'каналов', 'каналов')
    if len(empty) == len(rows):
        return ['Данных за этот период нет ни по одному каналу.']
    if not partial:
        return [f'Данные полные: пропусков нет ни в одном из {total}.']
    lines = [f'Пропуски есть в {len(partial)} из {total}, остальные заполнены полностью.'
             if len(partial) < len(rows) else 'Пропуски есть во всех каналах.']
    partial.sort(key=lambda fact: (fact.coverage.usable / fact.coverage.expected,
                                   fact.scope.object_id, fact.context))
    details = []
    for fact in partial:
        share = fact.coverage.usable / fact.coverage.expected
        if not fact.coverage.usable:
            details.append(f'{data.owner(fact)}{fact.context} — нет ни одного значения')
        else:
            gap = duration(gaps[fact.scope.object_id, fact.context])
            details.append(f'{data.owner(fact)}{fact.context} — есть {percent(share, 1)} значений, '
                           f'самый длинный разрыв {gap}')
    return lines + more(details)


ANSWERS: dict[str, Callable[[Facts], list[str]]] = {
    'F01': _output, 'F02': _losses, 'F03': _priorities, 'F04': _events, 'F05': _stops,
    'F06': _communication, 'F07': _low_power, 'F08': _repeats, 'F09': _heating,
    'F10': _pressure, 'F11': _wind, 'F12': _sectors, 'F13': _balance, 'F14': _quality,
}


def compose_answer(outcome: Outcome, memory: Memory) -> tuple[str, ...]:
    """Составить ответ: первая строка отвечает на вопрос, остальные уточняют.

    Для цели без своего составителя вернуть пустой ответ. Клиент тогда
    показывает показатели и выводы правил.
    """
    composer = ANSWERS.get(outcome.check.goal)
    return tuple(composer(Facts(outcome, memory))) if composer else ()


def scenario_verdict(outcome: Outcome) -> tuple[str, ...]:
    """Сводить только однородные наблюдения внутри версии, включая пропуски."""
    groups = defaultdict(list)
    for review in outcome.verifications:
        groups[review.hypothesis].append(review)
    lines = []
    order = ('conflict', 'supported', 'against', 'insufficient', 'unchecked')
    primary = min(outcome.verifications, key=lambda row: order.index(row.status))
    if primary.status == 'conflict' or outcome.status == 'conflict':
        lines.append('Есть противоречия. Сверьте спорные показания перед выводом о причине.')
    units = {'period': 'объектов', 'comparison': 'сравнений', 'episode': 'эпизодов'}
    for rows in sorted(groups.values(), key=lambda items: min(
            order.index(row.status) for row in items)):
        chosen = min(rows, key=lambda row: order.index(row.status))
        available = [row for row in rows if row.status in ('supported', 'against', 'conflict')]
        if not available:
            lines.append(f'{chosen.statement} — {chosen.reason[0].lower()}{chosen.reason[1:]}')
            continue
        if len(rows) == 1 and chosen.count == 1:
            lines.append(f'{chosen.reason} {chosen.measurements}')
            continue
        count = sum(row.count for row in available if row.status == chosen.status)
        total = sum(row.count for row in available)
        detail = f'Таких {units[chosen.unit]} — {count} из {total} с оценкой.'
        if len(rows) > len(available):
            detail += ' Часть данных осталась без оценки.'
        lines.append(f'{chosen.reason} {detail}')
    if outcome.status in ('partial', 'insufficient'):
        lines.append('Вывод ограничен доступными данными.')
    if all(row.status == 'unchecked' for row in outcome.verifications):
        lines.append('Следующий шаг. Выберите период, в котором зарегистрированы нужные события.')
    else:
        lines.append(f'Следующий шаг. {primary.next_step}')
    return tuple(dict.fromkeys(lines))


def compose_verdict(outcome: Outcome) -> tuple[str, ...]:
    """Свести версии по всем машинам, считая каждую группу только внутри своей версии."""
    reviews = outcome.verifications
    if not reviews:
        if outcome.cause == 'no_deviation':
            return ('Отклонений вниз за выбранный период нет. Проверять причины не требуется.',)
        if outcome.cause == 'confirmed':
            return ('Причина подтверждена по критерию проверки за период.',)
        if outcome.cause == 'conflict':
            return ('Данные противоречивы. Сначала сверьте исходные измерения.',)
        if outcome.cause:
            return ('Недостаточно оснований для вывода о причине. Проверьте покрытие данных.',)
        if outcome.status in ('insufficient', 'partial', 'conflict'):
            return ('Данных для проверки версий недостаточно.',
                    'Следующий шаг. Проверьте охват объекта и доступность источников за период.')
        return ()

    priority = ('conflict', 'confirmed', 'supported', 'insufficient', 'against', 'refuted',
                'unchecked')
    main = min(reviews, key=lambda item: (priority.index(item.status), -item.count))
    if outcome.check.goal not in ('F02', 'F07', 'F10', 'F12'):
        return scenario_verdict(outcome)
    if outcome.status == 'conflict' or outcome.cause == 'conflict' or main.status == 'conflict':
        conclusion = 'Есть противоречия. Вывод по спорным наблюдениям отложен до сверки данных.'
    elif outcome.cause == 'confirmed':
        conclusion = 'Причина подтверждена по критерию проверки за период.'
    elif main.unit != 'interval':
        if main.status == 'supported':
            conclusion = 'Есть свидетельства связи. Причинность не установлена.'
        elif all(item.status == 'insufficient' for item in reviews):
            conclusion = 'Оценить связь пока невозможно. Сопоставимых данных недостаточно.'
        else:
            conclusion = 'В доступных сравнениях версия не получила поддержки.'
    elif main.status == 'confirmed':
        conclusion = ('Остановка ротора подтверждена на уровне измерений. '
                      'Причина потерь за весь период не установлена.')
    elif main.status == 'supported':
        conclusion = 'Есть косвенные свидетельства. Установить причину за весь период пока нельзя.'
    else:
        conclusion = 'Ни одна из проверенных версий не получила достаточной поддержки.'

    lines = [conclusion]
    groups = defaultdict(list)
    for item in reviews:
        groups[item.hypothesis].append(item)
    for items in groups.values():
        total = sum(item.count for item in items)
        decisive = [item for item in items if item.status in ('conflict', 'confirmed', 'supported')]
        chosen = (min(decisive, key=lambda item: (priority.index(item.status), -item.count))
                  if decisive else max(items, key=lambda item: item.count))
        count = sum(item.count for item in items if item.reason == chosen.reason)
        if chosen.unit == 'period':
            lines.append(chosen.reason)
            continue
        unit = {'interval': 'меток', 'episode': 'эпизодов', 'comparison': 'сравнений'}[chosen.unit]
        lines.append(f'{chosen.reason} Таких {unit} — {count} из {total}.')
    if outcome.status in ('partial', 'insufficient'):
        lines.append('Вывод ограничен доступными данными.')
    lines.append(f'Следующий шаг. {main.next_step}')
    return tuple(lines)
