"""Дополнительные проверки по рассчитанным фактам и исходным рядам одного вопроса."""

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from math import fsum
from statistics import median

from knowledge.definitions import Hypothesis

from .calculations import TURBINE, Calculation
from .domain import Period, Quality, Scope, Source, Verification
from .features import STEP, merge_stops


@dataclass(frozen=True, slots=True)
class Observation:
    """Результат одной проверки. Без сравнения признак остаётся неизвестным."""

    key: str
    matches: bool | None
    detail: str
    sample: int = 0
    slots: tuple[str, ...] = ()
    period: Period | None = None
    skip: bool = False
    conflict: bool = False


def output(job: Calculation) -> Iterator[Observation]:
    """Сравнить половины периода на парных метках. Лишнюю центральную метку исключить."""
    columns = ('export_kwh', 'wind_speed_ms', 'power_kw')
    channels = job.read(job.device, tuple(TURBINE + key for key in columns))
    energy, wind, power = (channels[TURBINE + key].values for key in columns)
    half = len(energy) // 2
    for key, values, unit in [('OUTPUT_WIND', wind, 'м/с'), ('OUTPUT_IDLE', power, 'меток')]:
        pairs = [(left, right) for left, right in zip(range(half), range(len(energy) - half, len(energy)))
                 if None not in (energy[left], energy[right], values[left], values[right])]
        if not pairs:
            yield Observation(key, None, 'Не нашлось полных пар в двух половинах периода.')
            continue
        before, after = zip(*pairs)
        first = fsum(energy[index] for index in before)
        last = fsum(energy[index] for index in after)

        def indicator(indices: tuple[int, ...]) -> float:
            if key == 'OUTPUT_WIND':
                return fsum(values[index] for index in indices) / len(indices)
            return sum(values[index] <= 0 for index in indices)

        initial, final = indicator(before), indicator(after)
        change = final < initial if key == 'OUTPUT_WIND' else final > initial
        label = 'Средний ветер' if key == 'OUTPUT_WIND' else 'Без генерации'
        yield Observation(key, last < first and change,
                          f'Первая и вторая половины, пар меток {len(pairs)} из {half}. '
                          f'Отдача {first:.2f} → {last:.2f} кВт·ч. '
                          f'{label} {initial:g} → {final:g} {unit}.',
                          len(pairs), ('observed_mwh',))


def priorities(job: Calculation) -> Iterator[Observation]:
    """Проверить два независимых основания рейтинга парка."""
    for key, slot, label in [('RANK', 'rank_changes', 'Изменили место'),
                             ('LEADER', 'shared_leaders', 'Общих лидеров')]:
        value = job.outputs[slot][0].value
        if value is None:
            yield Observation(key, None, 'Нет общей выборки или рейтинга повторов.', slots=(slot,))
        else:
            yield Observation(key, value > 0, f'{label} — {value}. '
                              f'Общих меток — {job.outputs["common"][0].value}.',
                              len(job.data.turbines), (slot, 'common'))

    leaders = [fact.context for fact in job.outputs['common_rank'] if fact.value == 1]
    if leaders:
        leader = Scope(leaders[0], job.period)
        shares = [fact for fact in job.memory.facts.values()
                  if fact.scope == leader and fact.key in ('F02.stop_kwh', 'F02.lagging_kwh',
                                                          'F02.limit_kwh', 'F02.unexplained_kwh')]
        if len(shares) == 4 and all(fact.value is not None for fact in shares):
            stopped = next(fact.value for fact in shares if fact.key == 'F02.stop_kwh')
            others = max(fact.value for fact in shares if fact.key != 'F02.stop_kwh')
            job.outputs['leader_groups'] = shares
            yield Observation('LEADER_STOP', stopped > others,
                              f'Турбина {leaders[0]}. Совпадает с простоем {stopped:.2f} кВт·ч, '
                              f'крупнейшая другая группа {others:.2f} кВт·ч.',
                              slots=('leader_groups', 'common_rank'))


def timeline(job: Calculation) -> Iterator[Observation]:
    """Искать одинаковые соседние пары перед Stop без произвольного порядка равных меток."""
    events = [event for event, _ in job.data.journal(job.scope) if event.start >= job.period.start]
    if job.outputs['open_stops']:
        count = job.outputs['open_stops'][0].value
        yield Observation('OPEN', count > 0, f'Остановок без окончания — {count}.',
                          len(events), ('open_stops', 'records'))
    frequencies = Counter(event.start for event in events)
    pairs = Counter()
    for previous, current in zip(events, events[1:]):
        if current.status != 'Stop' or max(frequencies[current.start], frequencies[previous.start]) > 1:
            continue
        if (previous.code or previous.message) and (current.code or current.message):
            pairs[(previous.status, previous.code, previous.message,
                   current.code, current.message)] += 1
    if pairs:
        (status, code, message, stop, text), count = pairs.most_common(1)[0]
        yield Observation('SEQUENCE', count > 1, f'{status} {code or ""} {message or ""} → '
                          f'Stop {stop or ""} {text or ""}. Встречено {count} раз. '
                          'Совпадающие метки исключены.', pairs.total(), ('records',))
    else:
        yield Observation('SEQUENCE', None, 'Нет однозначно упорядоченных пар перед Stop.')


def stops(job: Calculation) -> Iterator[Observation]:
    """Сопоставить типы закрытых остановок и генерацию внутри объединённых интервалов."""
    types = job.outputs['type_stops']
    if not types:
        if job.outputs['intervals']:
            for key in ('STOP_REPEAT', 'STOP_POWER'):
                yield Observation(key, None, 'Нет закрытых остановок для проверки.',
                                  slots=('intervals',), skip=True)
        return
    frequent = max(types, key=lambda fact: fact.value)
    yield Observation('STOP_REPEAT', frequent.value > 1,
                      f'{frequent.context}. Раздельных эпизодов — {frequent.value}.',
                      len(types), ('type_stops',))
    events = (event for event, _ in job.data.journal(job.scope) if event.device == job.device)
    spans = merge_stops(events, job.period)
    key = TURBINE + 'power_kw'
    power = job.read(job.device, (key,))[key].values
    positive = usable = inside = 0
    first = None
    for span in spans:
        left = (span.start - job.period.start) // STEP
        right = (span.end - job.period.start) // STEP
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
    detail = f'Внутренних меток — {inside}, с мощностью — {usable}, с генерацией — {positive}.'
    if first:
        detail += f' Первое расхождение {first.isoformat()}.'
    yield Observation('STOP_POWER', positive == 0 if usable else None, detail, usable,
                      ('union_seconds',), conflict=positive > 0)


def communication(job: Calculation) -> Iterator[Observation]:
    """Сравнить только группы, отобранные LINK.01."""
    if not job.outputs['group_count']:
        return
    groups = {fact.scope for fact in job.outputs['group_devices']}
    count = len(groups)
    yield Observation('LINK_GROUP', bool(count), f'Групп в журнале — {count}.',
                      len(job.outputs['devices']), ('group_count',))
    if not groups:
        yield Observation('LINK_RECOVERY', None, 'Нет групп для сверки восстановления.',
                          slots=('group_count',), skip=True)
        return
    spreads = [row.value for row in job.outputs['spread'] if row.scope in groups]
    yield Observation('LINK_RECOVERY', max(spreads) > 0,
                      f'Максимальный разброс восстановления {max(spreads):g} с.',
                      count, ('group_count', 'spread'))


def repeats(job: Calculation) -> Iterator[Observation]:
    """Различать серию внутри периода и увеличение частоты между периодами."""
    if not job.outputs['repeated_types']:
        return
    count = job.outputs['repeated_types'][0].value
    yield Observation('RECURRENCE', count > 0, f'Повторяющихся типов — {count}.',
                      len(job.outputs['peak_stops']), ('repeated_types',))
    if not job.outputs['previous_total']:
        yield Observation('FREQUENCY', None, 'Нет сопоставимого журнала за предыдущий период.')
        return
    before = job.outputs['previous_total'][0].value
    after = job.outputs['total_starts'][0].value
    yield Observation('FREQUENCY', after > before,
                      f'За равные периоды было {before}, стало {after}.',
                      2, ('previous_total', 'total_starts'))


def temperature(job: Calculation) -> Iterator[Observation]:
    """Сравнить нагрузку и температуру на входе с полным часом перед каждой серией."""
    episodes = job.data.hot_runs.get(job.scope, [])
    if not episodes:
        observed = job.outputs['comparable_hours']
        if observed and observed[0].value:
            for key in ('HOT_LOAD', 'HOT_INLET', 'HOT_GAP'):
                yield Observation(key, None, 'На сопоставимых метках нет серий нагрева.',
                                  slots=('episode_count',), skip=True)
        return
    keys = ('power_kw', 'oil_inlet_c', 'oil_c')
    channels = job.read(job.device, tuple(TURBINE + key for key in keys))
    for episode in episodes:
        start = (episode[0] - job.period.start) // STEP
        period = Period(episode[0], episode[-1] + STEP)
        length = 3600 // int(STEP.total_seconds())
        if start >= length:
            gaps = channels[TURBINE + 'oil_c'].values[start - length:start].count(None)
            yield Observation('HOT_GAP', gaps > 0, f'Пропущено меток за час — {gaps} из {length}.',
                              length, ('episode_minutes',), period)
        else:
            yield Observation('HOT_GAP', None, 'Начало окна не покрывает час перед серией.',
                              period=period)
        for key, slot, unit in [('HOT_LOAD', 'power_kw', 'кВт'), ('HOT_INLET', 'oil_inlet_c', '°C')]:
            values = channels[TURBINE + slot].values
            before = values[max(0, start - length):start]
            during = values[start:start + len(episode)]
            if len(before) < length or None in before or None in during:
                yield Observation(key, None, 'Нет полного часа до нагрева или пропущены измерения.',
                                  period=period)
                continue
            left, right = median(before), median(during)
            yield Observation(key, right > left, f'Медиана до нагрева {left:g} {unit}, '
                              f'во время нагрева {right:g} {unit}.', len(before) + len(during),
                              ('episode_minutes',), period)


def balance(job: Calculation) -> Iterator[Observation]:
    """Проверить сдвиг на ±1 метку на одном и том же наборе троек, не менять баланс."""
    if not job.outputs['common']:
        return
    total = (job.period.end - job.period.start) // STEP
    common = job.outputs['common'][0].value
    yield Observation('EXPORT_GAPS', common < total, f'Общих меток {common} из {total}.',
                      total, ('common',))
    if not common:
        yield Observation('SHIFT', None, 'Без общих меток проверить сдвиг невозможно.',
                          slots=('common',))
        return
    meter = next(key for key, props in job.data.assets.items() if props.get('kind') == 'meter')
    measured = job.data.series[Scope(meter, job.period), 'meter_measurements.export_kwh'].values
    exports = [job.data.series[Scope(device, job.period), TURBINE + 'export_kwh'].values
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
    yield Observation('SHIFT', min(previous, following) < current,
                      f'На {count} метках среднее абсолютное расхождение при выборе показания '
                      f'счётчика за −10, 0 и +10 минут — {previous:g}, {current:g}, '
                      f'{following:g} кВт·ч.', count, ('difference_kwh', 'common'))


def coverage(job: Calculation) -> Iterator[Observation]:
    """Разделить отсутствие источника, изолированные и общие пропуски на одном устройстве."""
    if not job.channels:
        return
    channels = job.read(job.device, job.channels)
    unloaded = isolated = common = comparable = 0
    for row in zip(*(channel.qualities() for channel in channels.values())):
        unloaded += int(Quality.NOT_LOADED in row)
        available = len(row) - row.count(Quality.NOT_LOADED)
        if available < 2:
            continue
        comparable += 1
        gaps = row.count(Quality.MISSING)
        isolated += int(gaps == 1 and row.count(Quality.VALID) == available - 1)
        common += int(gaps == available)
    total = (job.period.end - job.period.start) // STEP
    yield Observation('ARCHIVE', unloaded > 0, f'Меток с незагруженным источником {unloaded} '
                      f'из {total}.', total, ('present',))
    for key, count in [('CHANNEL', isolated), ('COMMON_GAP', common)]:
        yield Observation(key, count > 0 if comparable else None,
                          f'Меток с таким пропуском {count} из {comparable} сопоставимых.'
                          if comparable else 'Для сравнения нужны два загруженных канала.',
                          comparable, ('present',))


CHECKS = {
    'monthly_energy': output, 'priorities': priorities, 'timeline': timeline,
    'stops': stops, 'communication': communication, 'repeats': repeats,
    'temperature': temperature, 'balance': balance, 'coverage': coverage,
}


def review_scenario(job: Calculation, hypotheses: tuple[Hypothesis, ...]) -> tuple[Verification, ...]:
    """Связать результаты проверки с определениями БЗ и сохранёнными основаниями."""
    definitions = {item.id: item for item in hypotheses}
    observations = list(CHECKS[job.plan.operation](job))
    if job.plan.operation == 'stops' and job.outputs['intervals']:
        closed = [event for event, _ in job.data.journal(job.scope)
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
            observations.append(Observation(item.id[2:], bool(hits) if closed else None, detail,
                                            len(closed), ('intervals',), skip=not closed))
    seen = {'H_' + row.key for row in observations}
    for name in definitions:
        if name in seen:
            continue
        observations.append(Observation(name[2:], None, 'Нет пригодных записей для сравнения.'))
    results = []
    job.sources[Source('Проверки сценария', '1', 'docs/decisions/019-scenario-verdicts.md')] = None
    for row in observations:
        item = definitions.get('H_' + row.key)
        if item is None:
            continue
        scope = Scope(job.device, row.period) if row.period else job.scope
        status = 'supported' if row.matches else 'against'
        reason = item.support if row.matches else item.against
        if row.conflict:
            status = 'conflict'
        elif row.matches is None:
            status = 'unchecked' if row.skip else 'insufficient'
            reason = row.detail.rstrip('.')
        action = item.next_step
        if status == 'insufficient':
            action = {
                'temperature': 'Выберите окно с полным часом до нагрева и проверьте покрытие каналов.',
                'balance': 'Проверьте экспорт счётчика и всех машин на совпадающих метках UTC.',
                'coverage': 'Сверьте состав загруженных каналов и период наблюдений.',
                'monthly_energy': 'Выберите более длинный период с полными парами измерений.',
                'priorities': 'Проверьте наличие общих меток и журналов остановок у всех машин.',
                'stops': 'Сопоставьте границы закрытых Stop с доступными измерениями мощности.',
            }.get(job.plan.operation, 'Проверьте полноту журнала и соседний период.')
        inputs = [fact for slot in row.slots for fact in job.outputs[slot]
                  if row.period is None or fact.scope == scope]
        if row.sample:
            inputs.append(job.metric('review_sample', row.sample, 'count', scope=scope,
                                     context=item.id))
        job.memory.record(job.check, f'{item.statement}. {row.detail}', tuple(inputs))
        results.append(Verification(item.id, item.statement, status, 1, scope,
                                    reason + '. ' + item.limitation + '.',
                                    row.detail if row.matches is not None else '',
                                    action, job.memory.decisions[-1].id,
                                    'episode' if row.period else 'period'))
    return tuple(results)
