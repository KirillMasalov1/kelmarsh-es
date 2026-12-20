"""Потоковая сверка F02 по загруженным годам, без записи в БД."""

from collections import Counter, defaultdict

from backend.losses import LossInputs, calculate_losses
from database.importer.main import connect

TOLERANCE = 1e-6


def main() -> None:
    """Вывести по годам покрытие и число расхождений каждого расчёта."""
    counts: dict[int, Counter[str]] = defaultdict(Counter)
    with connect() as db:
        db.execute('SET TRANSACTION READ ONLY')
        db.execute("SET LOCAL TIME ZONE 'UTC'")
        with db.cursor(name='audit_losses') as cursor:
            cursor.execute("""
                SELECT measured_at, power_kw, potential_kw, learned_pc_kw,
                       primary_reference_kw, secondary_reference_kw,
                       theoretical_kwh, lost_kwh
                FROM turbine_measurements
            """)
            for timestamp, *values in cursor:
                row = LossInputs(*values)
                facts = calculate_losses(row)
                year = counts[timestamp.year]
                year['available'] += row.potential_kw is not None
                year['comparable'] += facts.cascade_residual_kw is not None
                for key, residual in (
                    ('cascade_errors', facts.cascade_residual_kw),
                    ('energy_errors', facts.energy_residual_kwh),
                    ('loss_exceptions', facts.loss_residual_kwh),
                ):
                    if residual is not None and abs(residual) > TOLERANCE:
                        year[key] += 1
    keys = ('available', 'comparable', 'cascade_errors', 'energy_errors', 'loss_exceptions')
    print('year', *keys)
    for year_id, totals in sorted(counts.items()):
        print(year_id, *(totals[key] for key in keys))


if __name__ == '__main__':
    main()
