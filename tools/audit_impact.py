"""Проверка чувствительности F02 к пропускам и остаткам разбивки."""

from collections import Counter, defaultdict
from datetime import datetime, timedelta
from math import fsum
from random import Random
from statistics import median, quantiles

from sqlalchemy import create_engine

from backend.domain import Check, Fact, Metric, Period, Quality, Scope, Source
from backend.evaluator import evaluate_production
from knowledge.productions import load_rules
from backend.postgres_facts import read_snapshot, turbine_query
from database.importer.main import connect

WIDTH = 105
DROP = 5
FIELDS = ('lost_kwh', 'power_kw', 'potential_kw', 'performance_kwh',
          'downtime_kwh', 'curtailment_kwh')


def leader(values: list[float]) -> int | None:
    """Вернуть индекс единственного лидера по валовой недовыработке."""
    best = max(values)
    return values.index(best) if values.count(best) == 1 else None


def simulate(series: list[list[float | None]], rng: Random) -> None:
    """Сравнить три способа удаления пяти интервалов каждой турбины."""
    errors: dict[str, list[float]] = defaultdict(list)
    changed: Counter[str] = Counter()
    tied: Counter[str] = Counter()
    valid = ranked = 0
    for pos in range(0, len(series[0]) - WIDTH + 1, WIDTH):
        rows = [row[pos:pos + WIDTH] for row in series]
        if any(None in row for row in rows):
            continue
        valid += 1
        gross = [[max(v, 0) for v in row if v is not None] for row in rows]
        full = [fsum(row) for row in gross]
        first = leader(full)
        ranked += first is not None
        for mode in ('random', 'gap', 'largest'):
            kept = []
            for row in gross:
                if mode == 'random':
                    skip = rng.sample(range(WIDTH), DROP)
                elif mode == 'gap':
                    start = rng.randrange(WIDTH - DROP + 1)
                    skip = range(start, start + DROP)
                else:
                    skip = sorted(range(WIDTH), key=row.__getitem__)[-DROP:]
                kept.append(fsum(v for i, v in enumerate(row) if i not in skip))
            if sum(full):
                errors[mode].append(100 * (1 - fsum(kept) / fsum(full)))
            if first is not None:
                after = leader(kept)
                tied[mode] += after is None
                changed[mode] += after is not None and first != after
    print('complete, ranked, positive:', valid, ranked, len(errors['random']))
    for mode, values in errors.items():
        print(mode, 'median %, p95 %, changed, ties:',
              round(median(values), 3), round(quantiles(values, n=100,
              method='inclusive')[94], 3), changed[mode], tied[mode])


def main() -> None:
    """Прочитать full по турбинам в одном снимке без записи в БД."""
    engine = create_engine('postgresql+psycopg://', creator=connect)
    rng = Random(42)
    rule = next(p for p in load_rules() if p.rule.id == 'LOSS.R03')
    source = Source('Kelmarsh', 'v4', 'turbine_measurements')
    try:
        with read_snapshot(engine) as db:
            devices = db.exec_driver_sql(
                "SELECT device_id FROM devices WHERE kind = 'turbine' ORDER BY device_id"
            ).scalars().all()
            if len(devices) != 6:
                raise ValueError("Для проверки full ожидаются шесть турбин")
            for year in (2018, 2021, 2022):
                start = datetime.fromisoformat(f'{year}-01-01T00:00:00+00:00')
                period = Period(start, start + timedelta(days=365))
                series = []
                counts: Counter[str] = Counter()
                for device in devices:
                    scope = Scope(device, period)
                    query = turbine_query([
                        Metric('turbine_measurements.' + k, scope, 600) for k in FIELDS
                    ])
                    values: list[float | None] = [None] * 52560
                    for _, time, total, power, potential, perf, down, limit in db.execute(query):
                        counts['rows'] += 1
                        if limit is not None and limit > 0:
                            window = Scope(device, Period(time, time + timedelta(minutes=10)))
                            fact = Fact('limit', window, 'turbine_measurements.curtailment_kwh',
                                        limit, 'kWh', Quality.VALID, None, (source,), None)
                            result = evaluate_production(
                                rule, Check('F02', window), [fact], object_class='Turbine',
                            )
                            if result.decision.outcome != 'matched':
                                raise ValueError('R03 пропустило зарегистрированное ограничение')
                            counts['limit'] += 1
                            if down == 0:
                                counts['limit_no_stop'] += 1
                                counts['limit_no_stop_kwh'] += limit
                        if total is None:
                            continue
                        values[(time - start) // timedelta(minutes=10)] = total
                        counts['known'] += 1
                        counts['gross'] += max(total, 0)
                        if power is None or potential is None:
                            counts['no_check'] += 1
                            counts['gross_no_check'] += max(total, 0)
                        if None in (perf, down, limit):
                            counts['incomplete'] += 1
                            counts['gross_incomplete'] += max(total, 0)
                            continue
                        delta = abs(total - perf - down - limit)
                        for threshold in (0.001, 0.01, 0.1, 1):
                            if delta > threshold:
                                counts[str(threshold)] += 1
                        if delta > 0.1:
                            counts['abs_delta'] += delta
                            counts['gross_flagged'] += max(total, 0)
                    series.append(values)
                print(year, counts)
                if counts['rows'] != 315360:
                    raise ValueError('Проверьте наличие full и идентификаторы турбин')
                simulate(series, rng)
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()
