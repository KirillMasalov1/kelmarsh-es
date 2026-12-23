"""Проверка версий F02 и F07 на совпадающих метках одного снимка SCADA."""

from collections import defaultdict
from dataclasses import dataclass
from statistics import median

from knowledge.definitions import Hypothesis

from .calculations import TURBINE, Calculation, Channel
from .domain import HypothesisEvidence, Period, Scope, Source, Verification
from .features import STEP

SOURCE = Source('Проверка версий', '1', 'docs/decisions/018-verification.md')


@dataclass(frozen=True, slots=True)
class OperatingPoint:
    """Измерения одной машины на метке отклонения, мощность в кВт, вращение в об/мин."""

    power: float | None
    potential: float | None
    setpoint: float | None
    rotor: float | None
    curtailed: float | None
    downtime: float | None
    stop: str
    command: bool


def check_stop(point: OperatingPoint) -> tuple[str, str]:
    """Отличить состояние остановки от причины остановки и от пограничной метки."""
    if point.power is None:
        return 'insufficient', 'Нет пригодного измерения мощности.'
    if point.stop in ('closed', 'aligned'):
        if point.power > 0:
            return 'conflict', 'Закрытый Stop покрывает метку, но измерена положительная мощность.'
        if point.stop == 'aligned' and point.rotor == 0:
            return 'confirmed', 'Подтверждена остановка ротора при закрытом Stop и отсутствии генерации.'
        return 'supported', 'Закрытый Stop совпал с отсутствием генерации. Полной сверки нет.'
    if point.stop == 'edge':
        return 'insufficient', 'Stop пересекает только часть проверяемого окна.'
    if point.power > 0 and point.rotor is not None and point.rotor > 0:
        return 'against', 'Есть генерация и вращение. Краткую остановку внутри окна исключить нельзя.'
    return 'insufficient', 'Нет закрытого Stop, покрывающего окно, или данных о вращении.'


def check_limit(point: OperatingPoint, tolerance: float) -> tuple[str, str]:
    """Проверить ограничение записанной уставкой, не приписывая его оператору."""
    limit, reference, power = point.setpoint, point.potential, point.power
    if limit is None or limit < 0 or reference is None or reference <= 0 or power is None:
        return 'insufficient', 'Нужны пригодная уставка, мощность и положительный ориентир.'
    recorded = point.command or (point.curtailed is not None and point.curtailed > 0)
    if limit >= reference:
        if recorded:
            return 'conflict', 'Записано ограничение, но уставка не ниже ориентира.'
        return 'refuted', 'Записанная уставка не ниже ориентира и не объясняет отставание.'
    if point.stop != 'outside' or (point.downtime is not None and point.downtime > 0):
        return 'unchecked', 'Есть признак простоя. Низкая уставка могла сопровождать остановку.'
    if power > limit * (1 + tolerance):
        return 'conflict', 'Мощность выше записанной уставки с учётом допуска.'
    if power < limit * (1 - tolerance) or power < 0:
        return 'against', 'Мощность ниже полосы уставки. Одной уставкой разрыв не объяснить.'
    if not recorded:
        return 'insufficient', 'Мощность близка к уставке, но нет записи об ограничении.'
    return 'supported', 'Пониженная уставка совпала с мощностью в пределах допуска и признаком ограничения.'


def compare_power(point: OperatingPoint, sensors: tuple[float | None, float | None],
                  peers: dict[str, dict[str, Channel]], index: int,
                  speed_range: tuple[float, float]) -> tuple[tuple[str, str], tuple[str, str], str]:
    """Сравнить с медианой машин той же высоты в каждой корзине S1 и S2.

    Оба отбора используют одну метку. Различие состава групп при смене датчика
    показывает чувствительность сравнения, но не неисправность датчика.
    """
    if (point.stop != 'outside' or (point.downtime is not None and point.downtime > 0)
            or (point.curtailed is not None and point.curtailed > 0)
            or point.command or (point.power is not None and point.power <= 0)
            or (point.setpoint is not None and point.potential is not None
                and 0 <= point.setpoint < point.potential)):
        excluded = ('unchecked', 'Остановка, ограничение или отсутствие генерации мешают сравнению.')
        return excluded, excluded, ''
    if (point.power is None or point.potential is None or point.setpoint is None
            or point.setpoint < 0 or point.downtime is None or point.curtailed is None):
        missing = ('insufficient', 'Недостаточно данных о мощности, простое или ограничении.')
        return missing, missing, ''
    incomplete_pair = False
    deltas = []
    details = []
    for sensor, speed in enumerate(sensors, start=1):
        matches = {}
        if speed is not None and speed_range[0] <= speed < speed_range[1]:
            for device, channels in peers.items():
                wind = channels[TURBINE + f'wind_sensor_{sensor}_ms'].values[index]
                power = channels[TURBINE + 'power_kw'].values[index]
                if (power is not None and power > 0 and wind is not None
                        and int(speed) <= wind < int(speed) + 1):
                    matches[device] = power
                    other = channels[TURBINE + f'wind_sensor_{3 - sensor}_ms'].values[index]
                    if other is None or not speed_range[0] <= other < speed_range[1]:
                        incomplete_pair = True
        delta = point.power - median(matches.values()) if matches else None
        deltas.append(delta)
        if delta is not None:
            details.append(f'S{sensor} {speed:g} м/с, машины {", ".join(matches)}, Δ {delta:g} кВт')
        else:
            details.append(f'S{sensor} без сравнения')
    first, second = deltas
    unavailable = ('insufficient', 'Нет сопоставимой работающей машины или показаний ветра.')
    if second is None:
        performance = unavailable
    elif second < 0:
        performance = ('supported', 'Мощность ниже медианы работающих аналогов по второму датчику.')
    else:
        performance = ('against', 'На втором датчике отставания от медианы аналогов нет.')
    if incomplete_pair:
        wind = ('insufficient', 'У части аналогов нет второго пригодного канала ветра.')
    elif first is None or second is None:
        wind = unavailable
    elif (first < 0) != (second < 0):
        wind = ('supported', 'При смене канала ветра отставание от группы исчезает или появляется.')
    elif first < 0:
        wind = ('against', 'Отставание от аналогов сохраняется на обоих каналах.')
    else:
        wind = ('against', 'Оба канала дают сравнение без отставания от аналогов.')
    return performance, wind, ', '.join(details)


def verify(job: Calculation, hypotheses: tuple[Hypothesis, ...],
           speed_range: tuple[float, float]) -> tuple[Verification, ...]:
    """Сверить каждое отклонение с версиями, сохранить счётчики и первый пример.

    Внутри версии группы непересекающиеся. Между версиями одна метка может
    иметь несколько признаков. Входы читаются порциями из общего Snapshot.
    """
    windows = job.memory.current.stop_windows
    if not windows or not hypotheses:
        return ()
    columns = ('power_kw', 'potential_kw', 'setpoint_kw', 'rotor_rpm',
               'curtailment_kwh', 'downtime_kwh', 'wind_sensor_1_ms', 'wind_sensor_2_ms')
    channels = job.read(job.device, tuple(TURBINE + key for key in columns))
    values = [channels[TURBINE + key].values for key in columns]
    height = job.data.assets[job.device].get('height_m')
    peers = {}
    if height and any(item.verification in ('performance', 'wind') for item in hypotheses):
        keys = tuple(TURBINE + key for key in ('power_kw', *columns[-2:]))
        for device in job.data.turbines:
            if device != job.device and job.data.assets[device].get('height_m') == height:
                peers[device] = job.read(device, keys)

    commands = set()
    records = []
    for event, source in job.data.journal(job.scope):
        if event.device != job.device or event.status not in ('Stop', 'Curtailment'):
            continue
        if event.end is None or event.end <= event.start:
            continue
        records.append((event, source))
        if event.status == 'Curtailment':
            start = max(event.start, job.period.start)
            end = min(event.end, job.period.end)
            first = (start - job.period.start) // STEP
            if job.period.start + first * STEP < start:
                first += 1
            commands.update(range(first, (end - job.period.start) // STEP))
    job.sources[SOURCE] = None
    base_sources = dict(job.sources)
    tolerance = job.parameters['limit_tolerance']
    counts = defaultdict(int)
    examples = {}
    for index, stop in windows.items():
        point = OperatingPoint(*(column[index] for column in values[:6]), stop, index in commands)
        sensors = (values[6][index], values[7][index])
        performance, wind, comparison = compare_power(point, sensors, peers, index, speed_range)
        checks = {'stop': check_stop(point), 'limit': check_limit(point, tolerance),
                  'performance': performance, 'wind': wind}
        for item in hypotheses:
            status, reason = checks[item.verification]
            key = item.id, status, reason
            counts[key] += 1
            if key not in examples:
                examples[key] = (index, point, comparison)

    results = []
    for item in hypotheses:
        for (name, status, reason), count in counts.items():
            if item.id != name:
                continue
            index, point, comparison = examples[name, status, reason]
            moment = job.period.start + index * STEP
            example = Scope(job.device, Period(moment, moment + STEP))
            measurements = describe(point, tolerance)
            job.sources = base_sources.copy()
            for event, source in records:
                if event.start < moment + STEP and event.end > moment - STEP:
                    job.sources[source] = None
            if job.plan.operation == 'losses':
                total = job.data.series[job.scope, TURBINE + 'lost_kwh'].values[index]
                measurements += f' Недовыработка на метке {total:g} кВт·ч.'
            if comparison and item.verification in ('wind', 'performance'):
                measurements += ' ' + comparison + '.'
            fact = job.metric('verified_windows', count, 'count', context=f'{name} · {reason}')
            job.memory.record(job.check, f'{item.statement}. {reason} Первый пример '
                              f'{moment.isoformat()}. {measurements}', (fact,))
            decision_id = job.memory.decisions[-1].id
            if status in ('supported', 'confirmed', 'against', 'refuted'):
                direction = 'support' if status in ('supported', 'confirmed') else 'against'
                job.memory.testimony.append(HypothesisEvidence(name, direction, decision_id))
            action = item.next_step
            if status == 'conflict':
                action = 'Сверьте время UTC, команды и показания мощности на спорных метках.'
            elif status == 'insufficient':
                action = 'Сначала проверьте покрытие каналов и полноту журнала по указанным меткам.'
            results.append(Verification(name, item.statement, status, count, example,
                                        reason, measurements, action, decision_id))
    windows.clear()
    return tuple(results)


def describe(point: OperatingPoint, tolerance: float) -> str:
    """Показать данные одной метки, сохраняя различие между нулём и пропуском."""
    def value(number: float | None) -> str:
        return 'нет данных' if number is None else f'{number:g}'

    journal = {'closed': 'Stop покрывает окно', 'aligned': 'Stop согласован с измерениями',
               'edge': 'частичное покрытие Stop', 'outside': 'нет покрытия закрытым Stop'}
    return (f'{journal[point.stop]}. Мощность {value(point.power)} кВт, '
            f'ориентир {value(point.potential)} кВт, '
            f'уставка {value(point.setpoint)} кВт (допуск {tolerance:.0%}), '
            f'ротор {value(point.rotor)} об/мин. Потери от ограничения {value(point.curtailed)} '
            f'кВт·ч, простой {value(point.downtime)} кВт·ч. '
            f'Запись Curtailment на весь интервал: {"есть" if point.command else "не найдена"}.')


def review_rules(job: Calculation, hypotheses: tuple[Hypothesis, ...],
                 previous: int) -> tuple[Verification, ...]:
    """Использовать решение пилотного правила и число его повторений без нового расчёта."""
    definitions = {item.verification: item for item in hypotheses}
    results = []
    memory = job.memory
    # При коротком замыкании SECTOR.01 в решении может не быть числа наблюдений.
    # Его отсутствие в списке решающих входов не означает пропуск измерения.
    sectors = defaultdict(dict)
    for rows in job.outputs.values():
        for fact in rows:
            sectors[fact.context][fact.key] = fact.value
    for decision in memory.decisions[previous:]:
        item = definitions.get(decision.rule.id)
        if item is None:
            continue
        key = memory.example_outcomes[decision.id]
        count = memory.outcome_counts[key]
        scope = decision.check.scope
        facts = [memory.facts[identity] for identity in decision.evidence]
        status = {'matched': 'supported', 'unmatched': 'against',
                  'insufficient': 'insufficient', 'conflict': 'conflict'}[decision.outcome]
        if item.verification == 'OIL.01':
            unit = 'episode'
            change = next((fact.value for fact in facts if fact.key == 'F10.pressure_change'), None)
            measurements = (f'Изменение медианы давления {change:+.1%} относительно предыдущего часа.'
                            if change is not None else 'Нет сопоставимого исходного давления.')
        else:
            unit = 'comparison'
            threshold = next(prop.value for prop in decision.rule.parameters if prop.key == 'sample')
            by_key = sectors[key[3]]
            wind = item.verification == 'WIND.01'
            size = by_key.get('F11.count' if wind else 'F12.smallest_sample')
            if status == 'against' and (size is None or size < threshold):
                status = 'insufficient'
            if wind:
                delta = by_key['F11.median_delta']
                measurements = (f'{key[3]}. Медианная разность {delta:+g} кВт. '
                                f'Наблюдений {size}, требуется не менее {threshold}.')
            else:
                measurements = f'{key[3]}. Требуется не менее {threshold} в каждой группе.'
                gap = by_key.get('F12.sector_gap')
                if gap is not None:
                    measurements += f' Разность между сектором и контролем {gap:+g} кВт.'
        reason = {'supported': item.support, 'against': item.against,
                  'insufficient': 'Недостаточно сопоставимых измерений',
                  'conflict': 'Входные измерения противоречат друг другу'}[status]
        action = item.next_step
        if status == 'insufficient':
            action = ('Проверьте давление и обороты за час до начала каждого нагрева.'
                      if unit == 'episode' else 'Расширьте период для набора наблюдений.')
        results.append(Verification(item.id, item.statement, status, count, scope,
                                    reason + '. ' + item.limitation + '.', measurements,
                                    action, decision.id, unit))
    if not results:
        for item in hypotheses:
            reason = {
                'OIL.01': 'Нет температурных серий для проверки давления.',
                'WIND.01': 'Нет подходящих пар машин и скоростей ветра.',
                'SECTOR.01': 'Нет парных измерений в секторе и контроле.',
            }[item.verification]
            job.memory.record(job.check, reason)
            results.append(Verification(item.id, item.statement, 'insufficient', 1, job.scope,
                                        reason, '', item.next_step, memory.decisions[-1].id,
                                        'period'))
    return tuple(results)
