"""Расчёты для наблюдений этапа 8 без доступа к БД."""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta
from math import atan2, cos, degrees, radians
from statistics import median
from typing import NamedTuple

from .domain import Period

STEP = timedelta(minutes=10)


class Event(NamedTuple):
    """Запись журнала в исходных границах."""

    device: str
    start: datetime
    end: datetime | None
    status: str
    code: str | None
    message: str | None


def merge_stops(events: Iterable[Event], period: Period) -> list[Period]:
    """Объединить закрытые Stop одной машины после обрезки по запросу.

    Args:
        events: События журнала для анализа.
        period: Полуоткрытое окно [start, end) в UTC.

    Returns:
        Объединённые интервалы остановок в пределах периода.
    """
    spans = sorted(
        (max(period.start, event.start), min(period.end, event.end))
        for event in events if event.status == 'Stop' and event.end is not None
    )
    result: list[Period] = []
    for start, end in spans:
        if start >= end:
            continue
        if result and result[-1].end >= start:
            last = result.pop()
            start, end = last.start, max(last.end, end)
        result.append(Period(start, end))
    return result


def recovery_times(events: Iterable[Event]) -> dict[datetime, dict[str, datetime]]:
    """Сгруппировать закрытые Communication по точному началу и машине.

    В хронологическом порядке вернуть для каждой машины позднейшее
    восстановление. Открытые и неположительные интервалы исключаются.

    Args:
        events: События журнала для анализа.

    Returns:
        Время восстановления по началу события и машине.
    """
    recoveries = defaultdict(dict)
    for event in events:
        if event.status != 'Communication' or event.end is None or event.end <= event.start:
            continue
        devices = recoveries[event.start]
        devices[event.device] = max(devices.get(event.device, event.start), event.end)
    return dict(sorted(recoveries.items()))


def communication(events: Iterable[Event]) -> list[tuple[datetime, int, float]]:
    """Вернуть начало, число машин и разброс восстановлений в секундах для аудита.

    Args:
        events: События журнала для анализа.

    Returns:
        Начало события, число машин и разброс времени восстановления в секундах.
    """
    groups = []
    for start, devices in recovery_times(events).items():
        spread = max(devices.values()) - min(devices.values())
        groups.append((start, len(devices), spread.total_seconds()))
    return groups


def stop_counts(events: Iterable[Event], days: int) -> dict[tuple[str, str, str], tuple[int, int]]:
    """Сосчитать уникальные начала и максимум отдельных Stop за скользящее окно.

    Ключ группы включает машину, код и сообщение. Пересекающиеся и смежные
    остановки объединяются перед поиском максимума в окне [начало, конец).

    Args:
        events: События журнала для анализа.
        days: Длина скользящего окна в сутках.

    Returns:
        Число начал и максимум за окно по машине, коду и сообщению.
    """
    groups = defaultdict(list)
    for event in events:
        if event.status != 'Stop' or not event.code or not event.message:
            continue
        if event.end is not None and event.end > event.start:
            groups[event.device, event.code, event.message].append(event)

    counts = {}
    window = timedelta(days=days)
    for key, group in groups.items():
        starts = {event.start for event in group}
        bounds = Period(min(starts), max(event.end for event in group))
        spans = merge_stops(group, bounds)
        window_start_index = peak_count = 0
        for index, span in enumerate(spans):
            while span.start - spans[window_start_index].start >= window:
                window_start_index += 1
            peak_count = max(peak_count, index - window_start_index + 1)
        counts[key] = len(starts), peak_count
    return counts


def repeated_stops(events: Iterable[Event], days: int = 7) -> list[int]:
    """Вернуть максимумы по типам остановок в порядке первого появления для аудита.

    Args:
        events: События журнала для анализа.
        days: Длина скользящего окна в сутках.

    Returns:
        Максимумы числа остановок за окно по группам событий.
    """
    return [peak for _, peak in stop_counts(events, days).values()]


class Sample(NamedTuple):
    """Синхронные измерения одной машины."""

    device: str
    power: float | None
    rotor: float | None
    ambient: float | None
    oil: float | None
    pressure: float | None
    particles: float | None
    wind: float | None
    sensor: float | None
    direction: float | None
    potential: float | None
    setpoint: float | None
    export: float | None
    loss: float | None


def oil_delta(row: Sample, fleet: Sequence[Sample], band: float, *,
              minimum_peers: int, ambient_band_c: float) -> float | None:
    """Отклонение температуры от медианы сопоставимых работающих машин.

    Args:
        row: Измерения исследуемой машины за один интервал.
        fleet: Измерения машин парка на той же метке.
        band: Допустимая разница мощности в кВт.
        minimum_peers: Минимальное число сопоставимых соседних машин.
        ambient_band_c: Допустимая разница температуры воздуха в °C.

    Returns:
        Температура масла машины минус медиана аналогов в °C. При нехватке данных
            возвращается None.
    """

    def usable(sample: Sample) -> bool:
        """Проверить необходимые измерения рабочего режима."""
        return (sample.power is not None and sample.power > 0
                and sample.rotor is not None and sample.rotor > 0
                and sample.oil is not None and sample.ambient is not None)

    if not usable(row):
        return None

    temperatures = []
    for peer in fleet:
        if peer.device == row.device or not usable(peer):
            continue
        if abs(peer.power - row.power) <= band and abs(peer.ambient - row.ambient) <= ambient_band_c:
            temperatures.append(peer.oil)

    if len(temperatures) < minimum_peers:
        return None
    return row.oil - median(temperatures)


def series(times: Sequence[datetime]) -> list[list[datetime]]:
    """Разбить отсортированные уникальные превышения на непрерывные серии.

    Args:
        times: Метки UTC в хронологическом порядке.

    Returns:
        Непрерывные группы меток с шагом десять минут.
    """
    result: list[list[datetime]] = []
    for time in times:
        if not result or time - result[-1][-1] != STEP:
            result.append([])
        result[-1].append(time)
    return result


def pressure_delta(samples: dict[datetime, Sample], run: list[datetime], *,
                   prior_steps: int, rotor_band_rpm: float) -> float | None:
    """Сравнить давление с предыдущими интервалами при близких оборотах ротора.

    Args:
        samples: Измерения по меткам UTC.
        run: Метки эпизода нагрева в порядке времени.
        prior_steps: Число десятиминутных интервалов перед эпизодом.
        rotor_band_rpm: Допустимая разница с медианой оборотов эпизода в об/мин.

    Returns:
        Медиана давления при нагреве минус медиана до него. При пропуске или
            несопоставимых оборотах возвращается None.

    Raises:
        KeyError: В samples отсутствует метка самого эпизода.
    """
    episode = [samples[moment] for moment in run]
    if not episode or any(item.pressure is None or item.rotor is None for item in episode):
        return None

    speed = median(item.rotor for item in episode)
    prior_pressures = []
    for offset in range(1, prior_steps + 1):
        sample = samples.get(run[0] - offset * STEP)
        if sample is None or sample.pressure is None or sample.rotor is None:
            return None
        if sample.rotor <= 0 or abs(sample.rotor - speed) > rotor_band_rpm:
            return None
        prior_pressures.append(sample.pressure)

    return median(item.pressure for item in episode) - median(prior_pressures)


def bearing(origin: tuple[float, float], target: tuple[float, float]) -> float:
    """Азимут от исследуемой машины к соседу на локальной плоскости.

    Args:
        origin: Широта и долгота исходной машины в градусах.
        target: Широта и долгота соседней машины в градусах.

    Returns:
        Азимут в градусах по часовой стрелке от севера.
    """
    latitude_deg, longitude_deg = origin
    north, east = target[0] - latitude_deg, (target[1] - longitude_deg) * cos(radians(latitude_deg))
    return degrees(atan2(east, north)) % 360


def angle_gap(direction: float, axis: float) -> float:
    """Минимальное угловое расстояние с учётом перехода через север."""
    return abs((direction - axis + 180) % 360 - 180)
