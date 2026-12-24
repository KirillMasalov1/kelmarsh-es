"""Дополнительные проверки по рассчитанным фактам и исходным рядам одного вопроса."""

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from math import fsum
from operator import eq, gt
from statistics import median

from knowledge.definitions import Hypothesis

from .calculations import TURBINE_CHANNEL_PREFIX, GoalCalculation
from .domain import Period, Property, Quality, Rule, Scope, Source, Verification
from .features import STEP, merge_stops


WIND_PAIR_CHANNELS = tuple(TURBINE_CHANNEL_PREFIX + key for key in (
    'wind_sensor_1_ms', 'wind_sensor_2_ms', 'power_kw',
))
COMPARISONS = {'gt': gt, 'eq': eq}


@dataclass(frozen=True, slots=True)
class Observation:
    """Результат одной проверки. Без сравнения признак остаётся неизвестным."""

    key: str
    value: float | tuple[float, ...] | None
    detail: str
    sample: int = 0
    slots: tuple[str, ...] = ()
    period: Period | None = None
    skip: bool = False


def check_output_change(job: GoalCalculation) -> Iterator[Observation]:
    """Сравнить половины периода на парных метках. Лишнюю центральную метку исключить.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.

    Yields:
        Наблюдения по версиям с основанием, размером выборки и результатом сравнения.
    """
    columns = ('export_kwh', 'wind_speed_ms', 'power_kw')
    channels = job.read_channels(job.device, tuple(TURBINE_CHANNEL_PREFIX + key for key in columns))
    energy, wind, power = (channels[TURBINE_CHANNEL_PREFIX + key].values for key in columns)
    # Сравниваем генерацию без зарегистрированных потерь от ограничения и простоя.
    exclusions = job.read_channels(job.device,
                                       (TURBINE_CHANNEL_PREFIX + 'downtime_kwh', TURBINE_CHANNEL_PREFIX + 'curtailment_kwh'))
    downtime = exclusions[TURBINE_CHANNEL_PREFIX + 'downtime_kwh'].values
    curtailed = exclusions[TURBINE_CHANNEL_PREFIX + 'curtailment_kwh'].values
    comparable = [value if stopped == limited == 0 else None
                  for value, stopped, limited in zip(power, downtime, curtailed)]
    yield sustained_output(comparable, wind)
    half = len(energy) // 2
    for key, values, unit in [('OUTPUT_WIND', wind, 'м/с'), ('OUTPUT_IDLE', power, 'меток')]:
        pairs = [(left, right) for left, right in zip(range(half), range(len(energy) - half, len(energy)))
                 if None not in (energy[left], energy[right], values[left], values[right])]
        if not pairs:
            yield Observation(key, None, 'Не нашлось полных пар в двух половинах периода.')
            continue
        before, after = zip(*pairs)
        first_half_kwh = fsum(energy[index] for index in before)
        second_half_kwh = fsum(energy[index] for index in after)

        def half_period_indicator(indices: tuple[int, ...]) -> float:
            """Вычислить показатель для одной половины периода на парных метках.

            Args:
                indices: Индексы меток с полными парами измерений.

            Returns:
                Средняя скорость ветра в м/с или число меток без генерации.
            """
            if key == 'OUTPUT_WIND':
                return fsum(values[index] for index in indices) / len(indices)
            return sum(values[index] <= 0 for index in indices)

        first_indicator, second_indicator = half_period_indicator(before), half_period_indicator(after)
        change = first_indicator - second_indicator if key == 'OUTPUT_WIND' else second_indicator - first_indicator
        label = 'Средний ветер' if key == 'OUTPUT_WIND' else 'Без генерации'
        yield Observation(key, (first_half_kwh - second_half_kwh, change),
                          f'Первая и вторая половины, пар меток {len(pairs)} из {half}. '
                          f'Отдача {first_half_kwh:.2f} → {second_half_kwh:.2f} кВт·ч. '
                          f'{label} {first_indicator:g} → {second_indicator:g} {unit}.',
                          len(pairs), ('observed_mwh',))


def sustained_output(power: list[float | None], wind: list[float | None]) -> Observation:
    """Сравнить две половины по парам работающих интервалов в одной полосе ветра.

    Каждую половину делим на три последовательные части. Нужны хотя бы
    две сопоставимые пары в каждой части. Возвращаем доли снижения мощности.

    Args:
        power: Мощность в кВт по меткам. None обозначает пропуск.
        wind: Скорость ветра в м/с по тем же меткам. None обозначает пропуск.

    Returns:
        Доли снижения по частям периода или наблюдение без оценки при нехватке пар.
    """
    half = len(power) // 2
    groups: list[list[float]] = [[], [], []]
    for left in range(half):
        right = len(power) - half + left
        before, after = power[left], power[right]
        initial, final = wind[left], wind[right]
        if None in (before, after, initial, final) or min(before, after, initial, final) <= 0:
            continue
        if int(initial) == int(final):
            groups[3 * left // half].append((before - after) / before)
    counts = [len(group) for group in groups]
    if min(counts) < 2:
        return Observation('SUSTAINED', None, 'Для каждой трети нужны хотя бы две пары '
                           'рабочих интервалов при схожем ветре.', sum(counts))
    changes = tuple(median(group) for group in groups)
    detail = ', '.join(f'{value:+.1%}' for value in changes)
    return Observation('SUSTAINED', changes, f'Снижение мощности по третям — {detail}. '
                       f'Сравнено пар — {sum(counts)}.', sum(counts), ('observed_mwh',))


def check_priority_ranking(job: GoalCalculation) -> Iterator[Observation]:
    """Проверить два независимых основания рейтинга парка.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.

    Yields:
        Наблюдения по версиям с основанием, размером выборки и результатом сравнения.
    """
    for key, slot, label in [('RANK', 'rank_changes', 'Изменили место'),
                             ('LEADER', 'shared_leaders', 'Общих лидеров')]:
        value = job.outputs[slot][0].value
        if value is None:
            yield Observation(key, None, 'Нет общей выборки или рейтинга повторов.', slots=(slot,))
        else:
            yield Observation(key, value, f'{label} — {value}. '
                              f'Общих меток — {job.outputs["common"][0].value}.',
                              len(job.data.turbines), (slot, 'common'))

    groups = {fact.context: fact.value for fact in job.outputs['leader_group_kwh']}
    if not groups:
        yield Observation('LEADER_STOP', None,
                          'Для сравнения нужен единственный лидер с недовыработкой '
                          'и разбивкой потерь на общих метках.',
                          slots=('common', 'common_rank', 'common_kwh'))
        return
    leader = next(fact.context for fact in job.outputs['common_rank'] if fact.value == 1)
    stopped = groups['stop']
    others = max(value for group, value in groups.items() if group != 'stop')
    yield Observation('LEADER_STOP', stopped - others,
                      f'Турбина {leader}, только общие метки. '
                      f'Совпадает с простоем {stopped:.2f} кВт·ч, '
                      f'крупнейшая другая группа {others:.2f} кВт·ч.',
                      job.outputs['common'][0].value,
                      ('leader_group_kwh', 'common_rank', 'common_kwh', 'common'))


def check_event_sequences(job: GoalCalculation) -> Iterator[Observation]:
    """Искать одинаковые соседние пары перед Stop без произвольного порядка равных меток.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.

    Yields:
        Наблюдения по версиям с основанием, размером выборки и результатом сравнения.
    """
    events = [event for event, _ in job.data.read_journal(job.scope) if event.start >= job.period.start]
    if job.outputs['open_stops']:
        count = job.outputs['open_stops'][0].value
        yield Observation('OPEN', count, f'Остановок без окончания — {count}.',
                          len(events), ('open_stops', 'records'))
    frequencies = Counter(event.start for event in events)
    pairs = Counter()
    before_stop = Counter()
    controls = Counter()
    for previous, current in zip(events, events[1:]):
        if max(frequencies[current.start], frequencies[previous.start]) > 1:
            continue
        if previous.status != 'Stop' and (previous.code or previous.message):
            group = before_stop if current.status == 'Stop' else controls
            group[previous.status, previous.code, previous.message] += 1
        if current.status != 'Stop':
            continue
        if (previous.code or previous.message) and (current.code or current.message):
            pairs[(previous.status, previous.code, previous.message,
                   current.code, current.message)] += 1
    if controls and before_stop and max(before_stop.values()) >= 2:
        signature, hits = before_stop.most_common(1)[0]
        difference = hits / before_stop.total() - controls[signature] / controls.total()
        label = ' '.join(part for part in signature if part)
        yield Observation('PRECURSOR', difference,
                          f'{label}. Перед остановкой — {hits} из {before_stop.total()}, '
                          f'перед другими событиями — {controls[signature]} из {controls.total()}.',
                          before_stop.total() + controls.total(), ('records',))
    else:
        yield Observation('PRECURSOR', None, 'Нужны повтор сообщения перед остановками '
                          'и последовательности для сравнения без остановки.', slots=('records',))
    if pairs:
        (status, code, message, stop, text), count = pairs.most_common(1)[0]
        yield Observation('SEQUENCE', count, f'{status} {code or ""} {message or ""} → '
                          f'Stop {stop or ""} {text or ""}. Встречено {count} раз. '
                          'Совпадающие метки исключены.', pairs.total(), ('records',))
    else:
        yield Observation('SEQUENCE', None, 'Нет однозначно упорядоченных пар перед Stop.')


def check_stop_evidence(job: GoalCalculation) -> Iterator[Observation]:
    """Сопоставить типы закрытых остановок и генерацию внутри объединённых интервалов.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.

    Yields:
        Наблюдения по версиям с основанием, размером выборки и результатом сравнения.
    """
    types = job.outputs['type_stops']
    if not types:
        if job.outputs['intervals']:
            for key in ('STOP_REPEAT', 'STOP_POWER', 'RECOVERY'):
                yield Observation(key, None, 'Нет закрытых остановок для проверки.',
                                  slots=('intervals',), skip=True)
        return
    frequent = max(types, key=lambda fact: fact.value)
    yield Observation('STOP_REPEAT', frequent.value,
                      f'{frequent.context}. Раздельных эпизодов — {frequent.value}.',
                      len(types), ('type_stops',))
    events = (event for event, _ in job.data.read_journal(job.scope) if event.device == job.device)
    spans = merge_stops(events, job.period)
    channels = job.read_channels(job.device,
                                     (TURBINE_CHANNEL_PREFIX + 'power_kw', TURBINE_CHANNEL_PREFIX + 'wind_speed_ms'))
    power = channels[TURBINE_CHANNEL_PREFIX + 'power_kw'].values
    wind = channels[TURBINE_CHANNEL_PREFIX + 'wind_speed_ms'].values
    drops = []
    positive = usable = inside = 0
    first = None
    for position, span in enumerate(spans):
        left = (span.start - job.period.start) // STEP
        right = (span.end - job.period.start) // STEP
        # Оба полных окна должны быть вне остановок при любой привязке метки.
        before = left - 1
        after = right + 1 if job.period.start + right * STEP == span.end else right + 2
        if before >= 0 and after < len(power):
            previous = job.period.start + before * STEP
            following = job.period.start + after * STEP
            separated = ((not position or spans[position - 1].end <= previous - STEP)
                         and (position + 1 == len(spans) or spans[position + 1].start >= following + STEP))
            if (separated and None not in (wind[before], wind[after], power[before], power[after])
                    and min(wind[before], wind[after], power[before]) > 0
                    and int(wind[before]) == int(wind[after])):
                drops.append((power[before] - max(power[after], 0)) / power[before])
        for index in range(left + 1, right):
            moment = job.period.start + index * STEP
            if moment - STEP < span.start:
                continue
            inside += 1
            if power[index] is None:
                continue
            usable += 1
            if power[index] > 0:
                positive += 1
                first = first or moment
    if drops:
        change = median(drops)
        yield Observation('RECOVERY', change, f'Сопоставимых остановок — {len(drops)}. '
                          f'Медианное снижение мощности после запуска — {change:+.1%}.',
                          len(drops), ('union_seconds',))
    else:
        yield Observation('RECOVERY', None, 'Нет полных интервалов со схожим ветром '
                          'до и после остановки.', slots=('union_seconds',))
    detail = f'Внутренних меток — {inside}, с мощностью — {usable}, с генерацией — {positive}.'
    if first:
        detail += f' Первое расхождение {first.isoformat()}.'
    yield Observation('STOP_POWER', positive if usable else None, detail, usable,
                      ('union_seconds',))


def check_communication_groups(job: GoalCalculation) -> Iterator[Observation]:
    """Сравнить только группы, отобранные LINK.01.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.

    Yields:
        Наблюдения по версиям с основанием, размером выборки и результатом сравнения.
    """
    if not job.outputs['group_count']:
        return
    groups = {fact.scope for fact in job.outputs['group_devices']}
    count = len(groups)
    yield Observation('LINK_GROUP', count, f'Групп в журнале — {count}.',
                      len(job.outputs['devices']), ('group_count',))
    if not groups:
        yield Observation('LINK_RECOVERY', None, 'Нет групп для сверки восстановления.',
                          slots=('group_count',), skip=True)
        return
    spreads = [row.value for row in job.outputs['spread'] if row.scope in groups]
    yield Observation('LINK_RECOVERY', max(spreads),
                      f'Максимальный разброс восстановления {max(spreads):g} с.',
                      count, ('group_count', 'spread'))


def check_stop_frequency(job: GoalCalculation) -> Iterator[Observation]:
    """Различать серию внутри периода и увеличение частоты между периодами.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.

    Yields:
        Наблюдения по версиям с основанием, размером выборки и результатом сравнения.
    """
    if not job.outputs['repeated_types']:
        return
    count = job.outputs['repeated_types'][0].value
    yield Observation('RECURRENCE', count, f'Повторяющихся типов — {count}.',
                      len(job.outputs['peak_stops']), ('repeated_types',))
    if not job.outputs['previous_total']:
        yield Observation('FREQUENCY', None, 'Нет сопоставимого журнала за предыдущий период.')
        return
    before = job.outputs['previous_total'][0].value
    after = job.outputs['total_starts'][0].value
    yield Observation('FREQUENCY', after - before,
                      f'За равные периоды было {before}, стало {after}.',
                      2, ('previous_total', 'total_starts'))


def check_heating_conditions(job: GoalCalculation) -> Iterator[Observation]:
    """Сравнить нагрузку и температуру на входе с полным часом перед каждой серией.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.

    Yields:
        Наблюдения по версиям с основанием, размером выборки и результатом сравнения.
    """
    episodes = job.data.hot_runs.get(job.scope, [])
    if not episodes:
        observed = job.outputs['comparable_hours']
        if observed and observed[0].value:
            for key in ('HOT_LOAD', 'HOT_INLET', 'HOT_GAP', 'HOT_ROTOR'):
                yield Observation(key, None, 'На сопоставимых метках нет серий нагрева.',
                                  slots=('episode_count',), skip=True)
        return
    keys = ('power_kw', 'oil_inlet_c', 'oil_c', 'rotor_rpm')
    channels = job.read_channels(job.device, tuple(TURBINE_CHANNEL_PREFIX + key for key in keys))
    for episode in episodes:
        start = (episode[0] - job.period.start) // STEP
        period = Period(episode[0], episode[-1] + STEP)
        length = 3600 // int(STEP.total_seconds())
        if start >= length:
            gaps = channels[TURBINE_CHANNEL_PREFIX + 'oil_c'].values[start - length:start].count(None)
            yield Observation('HOT_GAP', gaps, f'Пропущено меток за час — {gaps} из {length}.',
                              length, ('episode_minutes',), period)
        else:
            yield Observation('HOT_GAP', None, 'Начало окна не покрывает час перед серией.',
                              period=period)
        for key, slot, unit in [('HOT_LOAD', 'power_kw', 'кВт'), ('HOT_INLET', 'oil_inlet_c', '°C'),
                                ('HOT_ROTOR', 'rotor_rpm', 'об/мин')]:
            values = channels[TURBINE_CHANNEL_PREFIX + slot].values
            before = values[max(0, start - length):start]
            during = values[start:start + len(episode)]
            if len(before) < length or None in before or None in during:
                yield Observation(key, None, 'Нет полного часа до нагрева или пропущены измерения.',
                                  period=period)
                continue
            left, right = median(before), median(during)
            yield Observation(key, right - left, f'Медиана до нагрева {left:g} {unit}, '
                              f'во время нагрева {right:g} {unit}.', len(before) + len(during),
                              ('episode_minutes',), period)


def check_balance_alignment(job: GoalCalculation) -> Iterator[Observation]:
    """Проверить сдвиг на ±1 метку на одном и том же наборе троек, не менять баланс.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.

    Yields:
        Наблюдения по версиям с основанием, размером выборки и результатом сравнения.
    """
    if not job.outputs['common']:
        return
    total = (job.period.end - job.period.start) // STEP
    common = job.outputs['common'][0].value
    yield Observation('EXPORT_GAPS', total - common, f'Общих меток {common} из {total}.',
                      total, ('common',))
    if not common:
        yield Observation('SHIFT', None, 'Без общих меток проверить сдвиг невозможно.',
                          slots=('common',))
        return
    meter = next(key for key, props in job.data.assets.items() if props.get('kind') == 'meter')
    measured = job.data.series[Scope(meter, job.period), 'meter_measurements.export_kwh'].values
    exports = [job.data.series[Scope(device, job.period), TURBINE_CHANNEL_PREFIX + 'export_kwh'].values
               for device in job.data.turbines]
    errors = [0.0, 0.0, 0.0]
    count = 0
    for index in range(1, total - 1):
        readings = measured[index - 1:index + 2]
        row = [column[index] for column in exports]
        if None in row or None in readings:
            continue
        generated = fsum(row)
        for offset, reading in enumerate(readings):
            errors[offset] += abs(generated - reading)
        count += 1
    if not count:
        yield Observation('SHIFT', None, 'Нет полных троек соседних меток счётчика.')
        return
    previous, current, following = (value / count for value in errors)
    yield Observation('SHIFT', current - min(previous, following),
                      f'На {count} метках среднее абсолютное расхождение при выборе показания '
                      f'счётчика за −10, 0 и +10 минут — {previous:g}, {current:g}, '
                      f'{following:g} кВт·ч.', count, ('difference_kwh', 'common'))


def wind_pair(first: list[float | None], second: list[float | None],
              power: list[float | None]) -> Iterator[Observation]:
    """Сопоставить два датчика при генерации, прерывая серии при пропусках.

    Args:
        first: Первый ряд скорости ветра в м/с.
        second: Второй ряд скорости ветра в м/с.
        power: Мощность в кВт по меткам. None обозначает пропуск.

    Yields:
        Наблюдения по версиям с основанием, размером выборки и результатом сравнения.
    """
    previous = None
    maximum = jump = 0.0
    sample = transitions = 0
    runs = [0, 0]
    longest = 0
    for left, right, output_kw in zip(first, second, power):
        if None in (left, right, output_kw) or output_kw <= 0 or min(left, right) < 0:
            previous = None
            runs = [0, 0]
            continue
        sample += 1
        maximum = max(maximum, abs(left - right))
        if previous:
            transitions += 1
            changes = (left - previous[0], right - previous[1])
            jump = max(jump, abs(changes[0] - changes[1]))
            for sensor in (0, 1):
                if changes[sensor] == 0 and changes[1 - sensor] != 0:
                    runs[sensor] += 1
                    longest = max(longest, runs[sensor])
                else:
                    runs[sensor] = 0
        previous = (left, right)
    if not sample:
        return
    yield Observation('WIND_PAIR', maximum, f'Максимальная разница — {maximum:g} м/с.',
                      sample, ('present',))
    if transitions:
        yield Observation('WIND_JUMP', jump,
                          f'Наибольшая разница изменений за 10 минут — {jump:g} м/с.',
                          transitions, ('present',))
        yield Observation('WIND_FLAT', longest,
                          f'Дольше всего один датчик не менялся при изменении второго '
                          f'в течение {longest * 10} мин.', transitions, ('present',))


def check_channel_gaps(job: GoalCalculation) -> Iterator[Observation]:
    """Разделить отсутствие источника, изолированные и общие пропуски на одном устройстве.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.

    Yields:
        Наблюдения по версиям с основанием, размером выборки и результатом сравнения.
    """
    if not job.channels:
        return
    channels = job.read_channels(job.device, job.channels)
    sensors = WIND_PAIR_CHANNELS
    if all(key in channels for key in sensors):
        yield from wind_pair(*(channels[key].values for key in sensors))
    unloaded = isolated = common = comparable = 0
    for row in zip(*(channel.iter_qualities() for channel in channels.values())):
        unloaded += int(Quality.NOT_LOADED in row)
        available = len(row) - row.count(Quality.NOT_LOADED)
        if available < 2:
            continue
        comparable += 1
        gaps = row.count(Quality.MISSING)
        isolated += int(gaps == 1 and row.count(Quality.VALID) == available - 1)
        common += int(gaps == available)
    total = (job.period.end - job.period.start) // STEP
    yield Observation('ARCHIVE', unloaded, f'Меток с незагруженным источником {unloaded} '
                      f'из {total}.', total, ('present',))
    for key, count in [('CHANNEL', isolated), ('COMMON_GAP', common)]:
        yield Observation(key, count if comparable else None,
                          f'Меток с таким пропуском {count} из {comparable} сопоставимых.'
                          if comparable else 'Для сравнения нужны два загруженных канала.',
                          comparable, ('present',))


SCENARIO_CHECKS = {
    'monthly_energy': check_output_change, 'priorities': check_priority_ranking, 'timeline': check_event_sequences,
    'stops': check_stop_evidence, 'communication': check_communication_groups, 'repeats': check_stop_frequency,
    'temperature': check_heating_conditions, 'balance': check_balance_alignment, 'coverage': check_channel_gaps,
}


def review_scenario(job: GoalCalculation, hypotheses: tuple[Hypothesis, ...]) -> tuple[Verification, ...]:
    """Связать результаты проверки с определениями БЗ и сохранёнными основаниями.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
        hypotheses: Версии, разрешённые для текущей цели.

    Returns:
        Оценки версий со ссылками на сохранённые решения.
    """
    definitions = {item.id: item for item in hypotheses}
    observations = list(SCENARIO_CHECKS[job.plan.operation](job))
    if job.plan.operation == 'stops' and job.outputs['intervals']:
        closed = [event for event, _ in job.data.read_journal(job.scope)
                  if event.status == 'Stop' and event.end and event.end > event.start
                  and event.end > job.period.start and event.start < job.period.end]
        for item in hypotheses:
            if not item.messages:
                continue
            hits = [event for event in closed if event.message in item.messages]
            detail = f'Совпадений по тексту сообщения — {len(hits)} из {len(closed)} записей.'
            if hits:
                detail += f' Пример — {hits[0].message}, {hits[0].start.isoformat()}.'
            if not closed:
                detail = 'Нет закрытых остановок для проверки.'
            observations.append(Observation(item.id[2:], len(hits) if closed else None, detail,
                                            len(closed), ('intervals',), skip=not closed))
    seen = {'H_' + row.key for row in observations}
    for name in definitions:
        if name in seen:
            continue
        if (name in ('H_WIND_PAIR', 'H_WIND_JUMP', 'H_WIND_FLAT')
                and not set(WIND_PAIR_CHANNELS).issubset(job.channels)):
            continue
        observations.append(Observation(name[2:], None, 'Нет пригодных записей для сравнения.'))
    results = []
    source = Source('Критерии проверки версий', '1', 'knowledge/hypotheses/catalog.yaml')
    job.sources[source] = None
    for row in observations:
        item = definitions.get('H_' + row.key)
        if item is None:
            continue
        scope = Scope(job.device, row.period) if row.period else job.scope
        operator, bound = item.comparison
        values = row.value if isinstance(row.value, tuple) else (row.value,)
        matches = all(value is not None and COMPARISONS[operator](value, bound)
                      for value in values)
        status = 'supported' if matches else item.mismatch
        reason = item.support if matches else item.against
        if row.value is None:
            status = 'unchecked' if row.skip else 'insufficient'
            reason = row.detail.rstrip('.')
        action = (item.missing_step or item.next_step
                  if status == 'insufficient' else item.next_step)
        inputs = [fact for slot in row.slots for fact in job.outputs[slot]
                  if row.period is None or fact.scope == scope]
        if row.sample:
            inputs.append(job.make_metric('review_sample', row.sample, 'count', scope=scope,
                                     context=item.id))
        rule = Rule(item.id, str(item.version), job.check.goal, (),
                    (Property('bound', bound, item.comparison_unit, source),), source)
        outcome = {'supported': 'matched', 'insufficient': 'insufficient',
                   'conflict': 'conflict'}.get(status, 'unmatched')
        detail = row.detail
        if row.value is not None and item.comparison_unit:
            unit = item.comparison_unit
            if unit == '1':
                threshold = f'{bound:.1%}'
            elif unit == 'steps':
                threshold = f'{bound * STEP.total_seconds() / 60:g} мин'
            else:
                threshold = f'{bound:g} ' + {'m/s': 'м/с', 'rpm': 'об/мин'}[unit]
            detail += f' Признак учитывается при превышении {threshold}.'
        job.memory.record(job.check, f'{item.statement}. {detail}', tuple(inputs),
                          rule=rule, outcome=outcome)
        results.append(Verification(item.id, item.statement, status, 1, scope,
                                    reason + '. ' + item.limitation + '.',
                                    detail if row.value is not None else '',
                                    action, job.memory.decisions[-1].id,
                                    'episode' if row.period else 'period'))
    return tuple(results)
