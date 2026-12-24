"""Проверка версий F02 и F07 на совпадающих метках одного снимка SCADA."""

from collections import defaultdict
from dataclasses import dataclass
from statistics import median

from knowledge.definitions import Hypothesis

from .calculations import TURBINE_CHANNEL_PREFIX, GoalCalculation, ChannelSeries
from .domain import ContractError, HypothesisEvidence, Period, Property, Rule, Scope, Source, Verification
from .features import STEP

SOURCE = Source('Критерии проверки версий', '1', 'knowledge/hypotheses/catalog.yaml')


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


def match_hypothesis_criterion(hypothesis: Hypothesis, signs: dict[str, bool]) -> tuple[str, str]:
    """Применить первый критерий БЗ, которому соответствуют признаки метки.

    Args:
        hypothesis: Описание версии с критериями проверки.
        signs: Признаки текущего интервала по имени.

    Returns:
        Статус и пояснение первого подходящего критерия.

    Raises:
        ContractError: Для набора признаков отсутствует подходящий критерий.
    """
    for criterion in hypothesis.criteria:
        if all(signs.get(name) == value for name, value in criterion.signs):
            return criterion.status, criterion.reason
    raise ContractError(f'Для {hypothesis.id} нет подходящего критерия')


def stop_signs(point: OperatingPoint) -> dict[str, bool]:
    """Подготовить признаки покрытия журналом, генерации и вращения."""
    return {
        'power_missing': point.power is None,
        'covered': point.stop in ('closed', 'aligned'),
        'generating': point.power is not None and point.power > 0,
        'aligned': point.stop == 'aligned',
        'rotor_stopped': point.rotor == 0,
        'edge': point.stop == 'edge',
        'rotating': point.rotor is not None and point.rotor > 0,
    }


def limit_signs(point: OperatingPoint, tolerance: float) -> dict[str, bool]:
    """Сопоставить измеренную мощность с полосой допустимых значений уставки.

    Args:
        point: Показания и состояние турбины за один интервал.
        tolerance: Относительный допуск к уставке, заданный долей.

    Returns:
        Признаки ограничения и отклонения мощности от уставки.
    """
    limit, reference, power = point.setpoint, point.potential, point.power
    missing = limit is None or limit < 0 or reference is None or reference <= 0 or power is None
    return {
        'inputs_missing': missing,
        'recorded': point.command or (point.curtailed or 0) > 0,
        'not_lower': not missing and limit >= reference,
        'stop_present': point.stop != 'outside' or (point.downtime or 0) > 0,
        'above': not missing and power > limit * (1 + tolerance),
        'below': not missing and (power < limit * (1 - tolerance) or power < 0),
    }


def collect_comparison_signs(point: OperatingPoint) -> dict[str, bool]:
    """Подготовить признаки применимости сравнения для критериев БЗ."""
    return {
        'stop_present': point.stop != 'outside' or (point.downtime or 0) > 0,
        'recorded_limit': point.command or (point.curtailed or 0) > 0,
        'no_generation': point.power is not None and point.power <= 0,
        'lower_setpoint': (point.setpoint is not None and point.potential is not None
                           and 0 <= point.setpoint < point.potential),
        'missing': (None in (point.power, point.potential, point.setpoint, point.downtime,
                             point.curtailed) or point.setpoint < 0),
    }


def requires_peer_comparison(hypothesis: Hypothesis, signs: dict[str, bool]) -> bool:
    """Определить, нужны ли данные аналогов для первого подходящего критерия.

    Args:
        hypothesis: Описание версии с критериями проверки.
        signs: Признаки текущего интервала по имени.

    Returns:
        True, если для оценки версии нужны аналоги.
    """
    for criterion in hypothesis.criteria:
        if any(name not in signs for name, _ in criterion.signs):
            return True
        if all(signs[name] == value for name, value in criterion.signs):
            return False
    return False


def compare_peer_power_by_sensor(power_kw: float | None, sensors: tuple[float | None, float | None],
                  peers: dict[str, dict[str, ChannelSeries]], index: int,
                  speed_range: tuple[float, float]) -> tuple[dict[str, bool], str]:
    """Сравнить мощность с медианой аналогов для каждого канала скорости ветра.

    Args:
        power_kw: Мощность исследуемой машины в кВт или None при пропуске.
        sensors: Скорости ветра двух датчиков в м/с. None обозначает пропуск.
        peers: Каналы соседних турбин по идентификатору машины.
        index: Индекс общей десятиминутной метки в рядах машин.
        speed_range: Допустимый диапазон скорости ветра в м/с без верхней границы.

    Returns:
        Признаки сравнения и пояснение по каждому датчику. При отсутствии аналогов
            разность не вычисляется.
    """
    incomplete_pair = False
    deltas = []
    details = []
    for sensor, speed in enumerate(sensors, start=1):
        matches = {}
        if speed is not None and speed_range[0] <= speed < speed_range[1]:
            for device, channels in peers.items():
                wind = channels[TURBINE_CHANNEL_PREFIX + f'wind_sensor_{sensor}_ms'].values[index]
                power = channels[TURBINE_CHANNEL_PREFIX + 'power_kw'].values[index]
                if (power is not None and power > 0 and wind is not None
                        and int(speed) <= wind < int(speed) + 1):
                    matches[device] = power
                    other = channels[TURBINE_CHANNEL_PREFIX + f'wind_sensor_{3 - sensor}_ms'].values[index]
                    if other is None or not speed_range[0] <= other < speed_range[1]:
                        incomplete_pair = True
        delta = power_kw - median(matches.values()) if power_kw is not None and matches else None
        deltas.append(delta)
        if speed is None:
            details.append(f'Датчик {sensor} — нет показания скорости ветра')
        elif delta is None:
            details.append(f'Датчик {sensor} — {speed:g} м/с. Сравнение недоступно')
        else:
            difference = 'совпадает с медианой'
            if delta:
                direction = 'ниже' if delta < 0 else 'выше'
                difference = f'на {abs(delta):g} кВт {direction} медианы'
            details.append(f'Датчик {sensor} — {speed:g} м/с. Мощность {difference} '
                           f'работающих турбин при схожем ветре (№ {", № ".join(matches)})')
    first, second = deltas
    return {
        'second_available': second is not None,
        'both_available': first is not None and second is not None,
        'incomplete_pair': incomplete_pair,
        'second_lag': second is not None and second < 0,
        'changed': first is not None and second is not None and (first < 0) != (second < 0),
    }, '. '.join(details)


def verify_deviation_hypotheses(job: GoalCalculation, hypotheses: tuple[Hypothesis, ...]) -> tuple[Verification, ...]:
    """Сверить каждое отклонение с версиями, сохранить счётчики и первый пример.

    Внутри версии группы непересекающиеся. Между версиями одна метка может
    иметь несколько признаков. Входы читаются порциями из общего AnalysisSnapshot.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
        hypotheses: Версии, разрешённые для текущей цели.

    Returns:
        Группы результатов с количеством меток и первым примером.
    """
    windows = job.memory.current.stop_windows
    if not windows or not hypotheses:
        return ()
    columns = ('power_kw', 'potential_kw', 'setpoint_kw', 'rotor_rpm',
               'curtailment_kwh', 'downtime_kwh', 'wind_sensor_1_ms', 'wind_sensor_2_ms')
    channels = job.read_channels(job.device, tuple(TURBINE_CHANNEL_PREFIX + key for key in columns))
    values = [channels[TURBINE_CHANNEL_PREFIX + key].values for key in columns]
    height = job.data.assets[job.device].get('height_m')
    comparison_hypotheses = tuple(item for item in hypotheses
                                  if item.verification in ('performance', 'wind'))
    peers = {}
    if height and comparison_hypotheses:
        keys = tuple(TURBINE_CHANNEL_PREFIX + key for key in ('power_kw', *columns[-2:]))
        for device in job.data.turbines:
            if device != job.device and job.data.assets[device].get('height_m') == height:
                peers[device] = job.read_channels(device, keys)

    commands = set()
    records = []
    for event, source in job.data.read_journal(job.scope):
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
    speed_range = job.parameters['min_speed'], job.parameters['max_speed']
    counts = defaultdict(int)
    examples = {}
    for index, stop in windows.items():
        point = OperatingPoint(*(column[index] for column in values[:6]), stop, index in commands)
        sensors = (values[6][index], values[7][index])
        comparison_signs = collect_comparison_signs(point)
        comparison = ''
        if any(requires_peer_comparison(item, comparison_signs) for item in comparison_hypotheses):
            paired_signs, comparison = compare_peer_power_by_sensor(point.power, sensors, peers, index, speed_range)
            comparison_signs.update(paired_signs)
        signs = {'stop': stop_signs(point), 'limit': limit_signs(point, tolerance),
                 'performance': comparison_signs, 'wind': comparison_signs}
        for item in hypotheses:
            status, reason = match_hypothesis_criterion(item, signs[item.verification])
            key = item.id, status, reason
            counts[key] += 1
            if key not in examples:
                examples[key] = (index, point, comparison)

    results = []
    decision_outcomes = {
        'supported': 'matched', 'confirmed': 'matched', 'against': 'unmatched',
        'refuted': 'unmatched', 'unchecked': 'unmatched', 'insufficient': 'insufficient',
        'conflict': 'conflict',
    }
    for item in hypotheses:
        parameters = ()
        if item.verification == 'limit':
            parameters = (Property('limit_tolerance', tolerance, '1', SOURCE),)
        rule = Rule(item.id, str(item.version), job.check.goal, (), parameters, SOURCE)
        for (name, status, reason), count in counts.items():
            if item.id != name:
                continue
            index, point, comparison = examples[name, status, reason]
            moment = job.period.start + index * STEP
            example = Scope(job.device, Period(moment, moment + STEP))
            measurements = describe_interval_measurements(point, tolerance, item.verification)
            job.sources = base_sources.copy()
            for event, source in records:
                if event.start < moment + STEP and event.end > moment - STEP:
                    job.sources[source] = None
            if job.plan.operation == 'losses':
                total = job.data.series[job.scope, TURBINE_CHANNEL_PREFIX + 'lost_kwh'].values[index]
                measurements += f' Недовыработка за этот интервал {total:g} кВт·ч.'
            if comparison and item.verification in ('wind', 'performance'):
                measurements += ' ' + comparison + '.'
            fact = job.make_metric('verified_windows', count, 'count', context=f'{name} · {reason}')
            job.memory.record(job.check, f'{item.statement}. {reason} Первый пример '
                              f'{moment.isoformat()}. {measurements}', (fact,),
                              rule=rule, outcome=decision_outcomes[status])
            decision_id = job.memory.decisions[-1].id
            if status in ('supported', 'confirmed', 'against', 'refuted'):
                direction = 'support' if status in ('supported', 'confirmed') else 'against'
                job.memory.testimony.append(HypothesisEvidence(name, direction, decision_id))
            action = item.next_step
            if status == 'conflict':
                action = 'Сверьте время записей в журнале с показаниями мощности за этот интервал.'
            elif status == 'insufficient':
                action = 'Проверьте, есть ли за этот интервал показания датчиков и записи в журнале.'
            results.append(Verification(name, item.statement, status, count, example,
                                        reason, measurements, action, decision_id))
    windows.clear()
    return tuple(results)


def describe_interval_measurements(point: OperatingPoint, tolerance: float, verification: str) -> str:
    """Показать относящиеся к версии измерения одного интервала, включая пропуски.

    Args:
        point: Показания и состояние турбины за один интервал.
        tolerance: Относительный допуск к уставке, заданный долей.
        verification: Метод проверки из каталога гипотез.

    Returns:
        Описание измерений и пропусков для выбранной версии.
    """
    def format_reading(value: float | None, unit: str) -> str:
        """Показать значение с единицей или отметить пропуск, сохраняя ноль."""
        return 'нет данных' if value is None else f'{value:g} {unit}'

    power = f'Фактическая мощность — {format_reading(point.power, "кВт")}.'
    journal = {
        'closed': 'По журналу турбина стояла весь интервал.',
        'aligned': 'Время остановки в журнале согласуется с измерениями.',
        'edge': 'Запись об остановке охватывает лишь часть интервала.',
        'outside': 'В журнале нет завершённой остановки на весь интервал.',
    }
    if verification == 'stop':
        return (f'{journal[point.stop]} {power} '
                f'Скорость вращения ротора — {format_reading(point.rotor, "об/мин")}.')
    if verification == 'limit':
        limit = format_reading(point.setpoint, 'кВт')
        if point.setpoint is not None and point.setpoint >= 0:
            limit += (f'. С учётом допуска {tolerance:.1%} сравнивали с диапазоном '
                      f'от {point.setpoint * (1 - tolerance):g} '
                      f'до {point.setpoint * (1 + tolerance):g} кВт')
        command = 'есть' if point.command else 'не найдена'
        return (f'{power} Ожидаемая мощность — {format_reading(point.potential, "кВт")}. '
                f'Заданный предел — {limit}. Запись об ограничении на весь интервал {command}. '
                f'Потери от ограничения — {format_reading(point.curtailed, "кВт·ч")}. '
                f'{journal[point.stop]} Потери от простоя — {format_reading(point.downtime, "кВт·ч")}.')
    return power


def review_rule_decisions(job: GoalCalculation, hypotheses: tuple[Hypothesis, ...],
                 previous: int) -> tuple[Verification, ...]:
    """Использовать решение пилотного правила и число его повторений без нового расчёта.

    Args:
        job: Задача расчёта с выбранным объектом, периодом UTC и рабочей памятью.
        hypotheses: Версии, разрешённые для текущей цели.
        previous: Индекс первого нового решения в рабочей памяти.

    Returns:
        Оценки версий по сохранённым решениям правил.
    """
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
            bound = next(prop.value for prop in decision.rule.parameters if prop.key == 'bound')
            change = next((fact.value for fact in facts if fact.key == 'F10.pressure_change'), None)
            measurements = (f'Изменение медианы давления {change:+.1%} относительно предыдущего часа. '
                            f'Проверяли падение более чем на {abs(bound):.1%}.'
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
