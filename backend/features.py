"""Расчёты для наблюдений этапа 8 без доступа к БД."""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta
from itertools import groupby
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
    """Объединить закрытые Stop одной машины после обрезки по запросу."""
    spans = sorted(
        (max(period.start, e.start), min(period.end, e.end))
        for e in events if e.status == 'Stop' and e.end is not None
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


def communication(events: Iterable[Event]) -> list[tuple[datetime, int, float]]:
    """Сосчитать разные машины с общим началом и разброс окончаний в секундах."""
    closed = [e for e in events if e.status == 'Communication' and e.end and e.end > e.start]
    groups = []
    for time, group in groupby(sorted(closed, key=lambda e: e.start), key=lambda e: e.start):
        ends = {}
        for event in group:
            ends[event.device] = max(ends.get(event.device, time), event.end)
        groups.append((time, len(ends), (max(ends.values()) - min(ends.values())).total_seconds()))
    return groups


def repeated_stops(events: Iterable[Event], days: int = 7) -> list[int]:
    """Максимум отдельных эпизодов за скользящее окно по каждому типу Stop."""
    groups = defaultdict(list)
    for e in events:
        if e.status == 'Stop' and e.code and e.message and e.end and e.end > e.start:
            groups[e.device, e.code, e.message].append(e)
    peaks = []
    for group in groups.values():
        bounds = Period(min(e.start for e in group), max(e.end for e in group))
        spans = merge_stops(group, bounds)
        left = peak = 0
        for right, span in enumerate(spans):
            while span.start - spans[left].start >= timedelta(days=days):
                left += 1
            peak = max(peak, right - left + 1)
        peaks.append(peak)
    return peaks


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


def oil_delta(row: Sample, fleet: Sequence[Sample], band: float) -> float | None:
    """Отклонение температуры от медианы минимум трёх рабочих аналогов."""
    def usable(s: Sample) -> bool:
        """Проверить необходимые измерения рабочего режима."""
        return (s.power is not None and s.power > 0 and s.rotor is not None and s.rotor > 0
                and s.oil is not None and s.ambient is not None)

    if not usable(row):
        return None
    peers = [s.oil for s in fleet if s.device != row.device and usable(s)
             and abs(s.power - row.power) <= band and abs(s.ambient - row.ambient) <= 3]
    return row.oil - median(peers) if len(peers) >= 3 else None


def series(times: Sequence[datetime]) -> list[list[datetime]]:
    """Разбить отсортированные уникальные превышения на непрерывные серии."""
    result: list[list[datetime]] = []
    for time in times:
        if not result or time - result[-1][-1] != STEP:
            result.append([])
        result[-1].append(time)
    return result


def pressure_delta(samples: dict[datetime, Sample], run: list[datetime]) -> float | None:
    """Сравнить давление с предыдущим часом при близких оборотах ротора."""
    episode = [samples[t] for t in run]
    if any(s.pressure is None or s.rotor is None for s in episode):
        return None
    speed = median(s.rotor for s in episode)
    prior = [samples.get(run[0] - i * STEP) for i in range(1, 7)]
    if any(s is None or s.pressure is None or s.rotor is None or s.rotor <= 0
           or abs(s.rotor - speed) > 1 for s in prior):
        return None
    return median(s.pressure for s in episode) - median(s.pressure for s in prior)


def bearing(origin: tuple[float, float], target: tuple[float, float]) -> float:
    """Азимут от исследуемой машины к соседу на локальной плоскости."""
    lat, lon = origin
    north, east = target[0] - lat, (target[1] - lon) * cos(radians(lat))
    return degrees(atan2(east, north)) % 360


def angle_gap(direction: float, axis: float) -> float:
    """Минимальное угловое расстояние с учётом перехода через север."""
    return abs((direction - axis + 180) % 360 - 180)
