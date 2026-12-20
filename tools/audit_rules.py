"""Проверить правила и кандидатов F02 на трёх годах Kelmarsh full."""

from collections import Counter
from datetime import timedelta
from itertools import groupby
from typing import NamedTuple

from sqlalchemy import create_engine, text

from backend.domain import Check, Fact, Period, Quality, Scope, Source
from backend.evaluator import evaluate_production
from backend.losses import LossInputs, calculate_losses
from backend.postgres_facts import read_snapshot
from database.importer.main import connect
from knowledge.definitions import Production
from knowledge.productions import load_rules

STEP = timedelta(minutes=10)
SOURCE = Source('Kelmarsh', 'v4', 'turbine_measurements')
QUERY = text("""
    SELECT device_id, measured_at, power_kw, potential_kw, learned_pc_kw,
           primary_reference_kw, secondary_reference_kw, theoretical_kwh,
           lost_kwh, downtime_kwh, curtailment_kwh, performance_kwh
    FROM turbine_measurements
    ORDER BY measured_at, device_id
""")


class Interval(NamedTuple):
    """Исходные данные одного окна."""

    scope: Scope
    inputs: LossInputs
    down: float | None
    limit: float | None
    perf: float | None


def verify(row: Interval, rules: dict[str, Production]) -> None:
    """Сравнить исходы YAML с независимыми условиями каталога."""
    power, potential = row.inputs[:2]
    check = Check('F02', row.scope)
    for code, keys, values, threshold in (
        ('R01', ('power_kw', 'potential_kw'), (power, potential), potential),
        ('R02', ('downtime_kwh',), (row.down,), 0),
        ('R03', ('curtailment_kwh',), (row.limit,), 0),
    ):
        facts = [
            Fact(key, row.scope, 'turbine_measurements.' + key, value,
                 'kW' if key.endswith('_kw') else 'kWh',
                 Quality.MISSING if value is None else Quality.VALID,
                 None, (SOURCE,), None)
            for key, value in zip(keys, values, strict=True)
        ]
        result = evaluate_production(rules['LOSS.' + code], check, facts, object_class='Turbine')
        expected = 'insufficient'
        if values[0] is not None and threshold is not None:
            expected = 'matched' if values[0] > threshold else 'unmatched'
        if result.decision.outcome != expected or bool(result.facts) != (expected == 'matched'):
            raise ValueError((code, row.scope, expected, result.decision))


def finish_run(stats: Counter, length: int, energy: float) -> None:
    """Измерить число и энергию серий при разных минимальных длинах."""
    for minimum in (1, 2, 3, 6):
        if length >= minimum:
            stats[f'R04_runs_{minimum}'] += 1
            stats[f'R04_kwh_{minimum}'] += energy


def audit(row: Interval, stats: Counter) -> None:
    """Оценить добавочный вклад каждого условия на одной строке."""
    inputs = row.inputs
    calc = calculate_losses(inputs)
    total = inputs.lost_kwh
    gross = calc.positive_kwh or 0
    stats['rows'] += 1
    stats['gross'] += gross
    if inputs.power_kw is not None and inputs.potential_kw is not None:
        if inputs.power_kw > inputs.potential_kw:
            stats['R01'] += 1
            if total == 0:
                stats['R01_zero'] += 1
            if total is None or total > 0:
                stats['R01_other'] += 1
        elif total is not None and total < 0:
            stats['R01_counterexample'] += 1
    for code, component, other in (
        ('R02', row.down, row.limit), ('R03', row.limit, row.down),
    ):
        if component is not None and component > 0:
            stats[code] += 1
            if other == 0:
                stats[code + '_only'] += 1
                stats[code + '_only_kwh'] += component
            if total is None or total <= 0:
                stats[code + '_outside'] += 1
    if None not in (total, row.perf, row.down, row.limit):
        delta = abs(total - row.perf - row.down - row.limit)
        for tol in (0.001, 0.01, 0.1, 1):
            if delta > tol:
                stats[f'R05_{tol}'] += 1
        if delta > 0.1:
            stats['R05_kwh'] += delta
    if calc.calculated_loss_kwh is None and total is not None:
        stats['R06'] += 1
        stats['R06_kwh'] += gross
    if inputs.potential_kw is not None:
        if calc.candidate_kw is None:
            stats['R08_missing'] += 1
            stats['R08_kwh'] += gross
            stats['R08_checkable'] += calc.loss_residual_kwh is not None
        elif abs(calc.cascade_residual_kw) > 1e-6:
            stats['R08_mismatch'] += 1


def main() -> None:
    """Пройти full одним потоком в согласованном снимке."""
    rules = {p.rule.id: p for p in load_rules()}
    engine = create_engine('postgresql+psycopg://', creator=connect)
    try:
        with read_snapshot(engine) as db, db.execution_options(stream_results=True).execute(QUERY) as rows:
            years = []
            for year, group in groupby(rows, key=lambda r: r[1].year):
                years.append(year)
                stats = Counter()
                runs = {}
                full, filtered = Counter(), Counter()
                for device, time, *values in group:
                    scope = Scope(device, Period(time, time + STEP))
                    row = Interval(scope, LossInputs(*values[:7]), *values[7:])
                    verify(row, rules)
                    audit(row, stats)
                    if row.inputs.lost_kwh is not None:
                        gross = max(row.inputs.lost_kwh, 0)
                        full[device] += gross
                        if None not in row.inputs[:2]:
                            filtered[device] += gross
                    end, length, energy = runs.get(device, (time, 0, 0))
                    candidate = row.perf is not None and row.perf > 0 and row.down == row.limit == 0
                    if end != time or not candidate:
                        finish_run(stats, length, energy)
                        length, energy = 0, 0
                    if candidate:
                        stats['R04'] += 1
                        length += 1
                        energy += row.perf
                    runs[device] = (time + STEP, length, energy)
                for _, length, energy in runs.values():
                    finish_run(stats, length, energy)
                if stats['rows'] != 315360 or len(runs) != 6:
                    raise ValueError('Ожидается профиль full')
                print(year, dict(sorted(stats.items())), flush=True)
                print('R06', full.most_common(), filtered.most_common(), flush=True)
            if years != [2018, 2021, 2022]:
                raise ValueError(years)
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()
