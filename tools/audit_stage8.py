"""Воспроизводимый аудит правил F01–F14 на профиле full."""

import json
from collections import Counter, defaultdict
from datetime import UTC, datetime
from itertools import groupby
from statistics import median

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection

from backend.domain import Check, Fact, Period, Quality, Scope, Source
from backend.evaluator import evaluate_production
from backend.features import (
    STEP, Event, Sample, angle_gap, bearing, communication, merge_stops,
    oil_delta, pressure_delta, repeated_stops, series,
)
from backend.postgres_facts import read_snapshot
from database.importer.main import connect
from knowledge.productions import load_rules

MEASUREMENTS = text("""
    SELECT measured_at, device_id, power_kw, rotor_rpm, ambient_c, oil_c,
           oil_pressure_bar, metal_particles, wind_speed_ms, wind_sensor_2_ms,
           wind_direction_deg, potential_kw, setpoint_kw, export_kwh, lost_kwh,
           downtime_kwh, curtailment_kwh, performance_kwh
    FROM turbine_measurements
    WHERE measured_at >= :start AND measured_at < :end
    ORDER BY measured_at, device_id
""")
EVENTS = text("""
    SELECT device_id, started_at, ended_at, status, code, message
    FROM events JOIN turbines USING (device_id)
    WHERE started_at < :end AND (started_at >= :start OR ended_at > :start)
    ORDER BY started_at
""")


class Audit:
    """Один год, изолированные проверки на измеренных и расчётных входах."""

    def __init__(self, db: Connection, year: int) -> None:
        """Зафиксировать паспортные параметры и окно UTC."""
        self.db = db
        self.year = year
        self.period = Period(datetime(year, 1, 1, tzinfo=UTC), datetime(year + 1, 1, 1, tzinfo=UTC))
        self.bounds = {'start': self.period.start, 'end': self.period.end}
        self.assets = {r.device_id: r for r in db.execute(text(
            'SELECT device_id, height_m, rated_kw, latitude, longitude FROM turbines'
        ))}
        self.rules = {p.rule.id: p for p in load_rules()}
        self.stats = Counter()
        self.outcomes = defaultdict(Counter)
        self.samples = defaultdict(dict)
        self.hot = defaultdict(list)
        self.pairs = defaultdict(list)
        self.sectors = defaultdict(list)
        self.axes = {}
        self.repeats = Counter()
        self.hits = set()
        self.comparisons = set()
        self.wind_hits = set()
        self.wind_comparisons = set()
        for a in self.assets.values():
            for b in self.assets.values():
                if a.device_id != b.device_id and a.height_m == b.height_m:
                    self.axes[a.device_id, b.device_id] = bearing(
                        (a.latitude, a.longitude), (b.latitude, b.longitude),
                    )

    def apply(self, code: str, device: str, period: Period, *values: float | None,
              context: str = '') -> str:
        """Пропустить отдельную группу фактов через реальный исполнитель."""
        rule = self.rules[code]
        program = rule.program
        scope = Scope(device, period)
        source = Source('Kelmarsh', 'v4', f'{device}/{period.start}/{code}/{context}')
        facts = [
            Fact(slot.key, scope, slot.signal, value, slot.unit,
                 Quality.MISSING if value is None else Quality.VALID, None, (source,), None)
            for slot, value in zip(program.inputs, values, strict=True)
        ]
        result = evaluate_production(rule, Check(rule.rule.goal, scope), facts,
                                     object_class=program.owner)
        outcome = result.decision.outcome
        self.outcomes[code][outcome] += 1
        return outcome

    def events(self) -> None:
        """Сопоставить записи, интервалы и типы событий."""
        events = [Event(*r) for r in self.db.execute(EVENTS, self.bounds)]
        starts = [e for e in events if e.start >= self.period.start]
        for device in self.assets:
            local = [e for e in events if e.device == device]
            unknown = sum(e.end is None for e in local)
            self.stats['unknown_ends'] += unknown
            open_stops = sum(e.end is None and e.status == 'Stop' for e in local)
            self.stats['unknown_stop'] += open_stops
            self.apply('EVENT.01', device, self.period, open_stops)
            merged = merge_stops(local, self.period)
            duration = sum((s.end - s.start).total_seconds() for s in merged)
            self.stats['stop_hours'] += duration / 3600
            self.stats['stop_merged'] += len(merged)
            self.stats['stop_rows'] += sum(e.status == 'Stop' for e in local)
            self.apply('STOP.01', device, self.period, duration)
            peaks = repeated_stops([e for e in local if e.start >= self.period.start])
            self.repeats[device] = sum(n >= 3 for n in peaks)
            for index, peak in enumerate(peaks):
                self.apply('REPEAT.01', device, self.period, peak, context=str(index))
                for n in (2, 3, 4):
                    self.stats[f'peak_{n}'] += peak >= n
        ends = {}
        for e in starts:
            if e.status == 'Communication' and e.end and e.end > e.start:
                ends[e.start] = max(e.end, ends.get(e.start, e.start))
        for start, count, spread in communication(starts):
            window = Period(start, ends[start])
            self.apply('LINK.01', 'Farm', window, count)
            self.apply('LINK.02', 'Farm', window, count, spread)
            self.stats[f'link_{count}'] += 1

    def monthly(self) -> None:
        """Проверить возможность календарного КИУМ и покрытие экспорта."""
        query = text("""SELECT * FROM turbine_monthly_facts
                        WHERE start_utc >= :start AND start_utc < :end""")
        for r in self.db.execute(query, self.bounds):
            month = Period(r.start_utc, r.end_utc)
            self.stats['missing_export'] += r.expected - r.present
            self.stats['export_mwh'] += r.observed_mwh or 0
            self.stats['below95'] += r.present < 0.95 * r.expected
            self.stats['cf'] += r.capacity_factor is not None
            self.apply('ENERGY.01', r.device_id, month, r.present, r.expected)

    def compare(self, time: datetime, fleet: list[Sample]) -> None:
        """Сформировать группы температуры и парные контроли ветра."""
        for a in fleet:
            self.samples[a.device][time] = a
            delta = oil_delta(
                a, fleet, self.assets[a.device].rated_kw / 10, minimum_peers=3, ambient_band_c=3,
            )
            if delta is not None:
                self.stats['comparable'] += 1
                for threshold in (3, 5, 7):
                    if delta > threshold:
                        self.hot[a.device, threshold].append(time)
            if a.power is None or a.power <= 0:
                continue
            for b in fleet:
                pair = a.device, b.device
                if pair not in self.axes or b.power is None or b.power <= 0:
                    continue
                for channel in ('sensor', 'wind'):
                    x, y = getattr(a, channel), getattr(b, channel)
                    if x is None or y is None or not 3 <= x < 15 or int(x) != int(y):
                        continue
                    bucket = pair, int(x)
                    self.pairs[bucket, channel].append(a.power - b.power)
                    if channel != 'sensor' or a.direction is None or not 0 <= a.direction <= 360:
                        continue
                    gap = angle_gap(a.direction, self.axes[pair])
                    for width in (15, 30):
                        if gap <= width:
                            self.sectors[bucket, width, 'sector'].append(a.power - b.power)
                        elif abs(gap - 90) <= width:
                            self.sectors[bucket, width, 'control'].append(a.power - b.power)

    def summaries(self) -> None:
        """Оценить чувствительность пилотных наблюдений."""
        for device in self.assets:
            for threshold in (3, 5, 7):
                for run in series(self.hot[device, threshold]):
                    self.stats[f'hot_{threshold}'] += len(run) >= 3
                    if threshold != 5:
                        continue
                    window = Period(run[0], run[-1] + STEP)
                    if self.apply('OIL.SERIES', device, window, len(run)) == 'matched':
                        delta = pressure_delta(
                            self.samples[device], run, prior_steps=6, rotor_band_rpm=1,
                        )
                        change = None
                        if delta is not None:
                            before = median(self.samples[device][t].pressure for t in run) - delta
                            change = delta / before if before > 0 else None
                        self.apply('OIL.01', device, window, change)
                        if change is not None:
                            self.stats['pressure_comparable'] += 1
                            for threshold_percent in (10, 15, 20):
                                self.stats[f'pressure_drop_gt_{threshold_percent}pct'] += (
                                    change < -threshold_percent / 100
                                )
                        self.stats['particles_in_run'] += any(
                            (self.samples[device][t].particles or 0) > 0 for t in run
                        )
        sector_rule = self.rules['SECTOR.01'].rule
        minimum_sample = next(item.value for item in sector_rule.parameters if item.key == 'sample')
        wind_rule = self.rules['WIND.01'].rule
        wind_sample = next(item.value for item in wind_rule.parameters if item.key == 'sample')
        for (bucket, channel), values in self.pairs.items():
            if channel != 'sensor':
                continue
            device = bucket[0][0]
            difference = median(values)
            wind_outcome = self.apply('WIND.01', device, self.period, difference, len(values),
                                      context=str(bucket))
            if len(values) >= wind_sample:
                self.wind_comparisons.add(bucket)
                if wind_outcome == 'matched':
                    self.wind_hits.add(bucket)
            for n in (10, 30, 60):
                self.stats[f'wind_n{n}'] += len(values) >= n
            other = self.pairs.get((bucket, 'wind'))
            if other:
                self.stats['wind_both'] += 1
                self.stats['wind_flip'] += (difference < 0) != (median(other) < 0)
            for width in (15, 30):
                sector = self.sectors[bucket, width, 'sector']
                control = self.sectors[bucket, width, 'control']
                if not sector or not control:
                    continue
                self.stats[f'sectors_{width}'] += 1
                sector_delta = median(sector)
                gap = sector_delta - median(control)
                # Исторический признак для сравнения углов не является исходом правила.
                self.stats[f'sector_sign_{width}'] += sector_delta < 0 and gap < 0
                if width != 15:
                    continue

                sample_size = min(len(sector), len(control))
                outcome = self.apply('SECTOR.01', device, self.period, sector_delta, gap,
                                     sample_size, context=str(bucket))
                if sample_size < minimum_sample:
                    self.stats['sector_small_sample'] += 1
                    continue

                self.comparisons.add(bucket)
                if outcome == 'matched':
                    self.hits.add(bucket)

    def measurements(self) -> None:
        """Сопоставить полные и общие окна. Не заполнять пропуски нулём."""
        meter = dict(self.db.execute(text("""
            SELECT measured_at, export_kwh FROM meter_measurements
            WHERE device_id='Grid_Meter' AND measured_at >= :start AND measured_at < :end
        """), self.bounds).all())
        self.stats['meter_rows'] = len(meter)
        self.stats['meter_present'] = sum(v is not None for v in meter.values())
        if len(meter) == 52560:
            self.apply('Q01', 'Grid_Meter', self.period, self.stats['meter_present'],
                       context='export')
        gross, shared = Counter(), Counter()
        daily, joint = defaultdict(Counter), defaultdict(Counter)
        with self.db.execute(MEASUREMENTS, self.bounds, execution_options={'yield_per': 3000}) as rows:
            for time, group in groupby(rows, key=lambda r: r[0]):
                fleet = []
                window = Period(time, time + STEP)
                for record in group:
                    s = Sample(*record[1:-3])
                    fleet.append(s)
                    d, u, perf = record[-3:]
                    if s.loss is not None:
                        gross[s.device] += max(0, s.loss)
                        daily[time.date()][s.device] += max(0, s.loss)
                    residual = None
                    if None not in (s.loss, perf, d, u):
                        residual = abs(s.loss - perf - d - u)
                    self.apply('LOSS.R04', s.device, window, perf, d, u)
                    self.apply('LOSS.R05', s.device, window, residual)
                    self.apply('LOSS.R06', s.device, window, s.loss, s.power, s.potential)
                    self.apply('POWER.01', s.device, window, s.power, s.potential, s.setpoint)
                    if s.power is not None and s.potential is not None and s.power < s.potential:
                        self.stats['deficits'] += 1
                        self.stats['no_setting'] += s.setpoint is None
                if len(fleet) != 6:
                    raise ValueError('Требуется сетка full по шести машинам')
                if all(s.loss is not None for s in fleet):
                    self.stats['common_loss'] += 1
                    for s in fleet:
                        shared[s.device] += max(s.loss, 0)
                        joint[time.date()][s.device] += max(s.loss, 0)
                if meter.get(time) is not None and all(s.export is not None for s in fleet):
                    self.stats['common_meter'] += 1
                    self.stats['farm_kwh'] += sum(s.export for s in fleet)
                    self.stats['meter_kwh'] += meter[time]
                self.compare(time, fleet)
        for device, samples in self.samples.items():
            if len(samples) != 52560:
                raise ValueError('Требуется год full')
            for field in Sample._fields[1:]:
                count = sum(getattr(s, field) is not None for s in samples.values())
                self.apply('Q01', device, self.period, count, context=field)
                self.apply('Q02', device, self.period, count, 52560, context=field)
        for day, scores in daily.items():
            if scores.keys() == joint[day].keys():
                self.stats['daily_changes'] += (
                    sorted(scores, key=scores.get) != sorted(joint[day], key=joint[day].get)
                )
        energy_top = {k for k in gross if gross[k] == max(gross.values())}
        repeat_top = {k for k in self.repeats if self.repeats[k] == max(self.repeats.values())}
        self.stats['energy_top'] = sorted(energy_top)
        self.stats['repeat_top'] = sorted(repeat_top)
        overlap = len(energy_top & repeat_top) if max(self.repeats.values()) > 0 else None
        self.apply('PRIORITY.02', 'Farm', self.period, overlap)
        rank = sorted(gross, key=gross.get, reverse=True)
        common_rank = sorted(shared, key=shared.get, reverse=True)
        changes = sum(a != b for a, b in zip(rank, common_rank, strict=True))
        self.stats['rank_changes'] = changes
        self.apply('PRIORITY.01', 'Farm', self.period, changes)
        for rule in ('BAL.01', 'BAL.02'):
            self.apply(rule, 'Farm', self.period, self.stats['common_meter'])

    def run(self) -> None:
        """Вывести измеренные результаты и исходы правил по году."""
        self.events()
        self.monthly()
        self.measurements()
        self.summaries()
        print(json.dumps([self.year, self.stats, self.outcomes], sort_keys=True), flush=True)


def main() -> None:
    """Считать все годы full из одного снимка БД только для чтения."""
    engine = create_engine('postgresql+psycopg://', creator=connect)
    try:
        with read_snapshot(engine) as db:
            common = persistent = wind_common = wind_persistent = None
            for year in (2018, 2021, 2022):
                audit = Audit(db, year)
                audit.run()
                common = audit.comparisons if common is None else common & audit.comparisons
                persistent = audit.hits if persistent is None else persistent & audit.hits
                wind_common = (audit.wind_comparisons if wind_common is None
                               else wind_common & audit.wind_comparisons)
                wind_persistent = (audit.wind_hits if wind_persistent is None
                                   else wind_persistent & audit.wind_hits)
                del audit
            print('F11 common, persistent:', len(wind_common), len(wind_persistent))
            print('F12 common, persistent:', len(common), len(persistent))
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()
