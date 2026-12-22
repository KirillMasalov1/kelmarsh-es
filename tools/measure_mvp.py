"""Замер времени, пиковой памяти и размера отчёта на разных периодах.

Каждый случай выполняется в отдельном процессе, поэтому пик памяти относится
только к нему. Требует загруженной базы. Запуск: python -m tools.measure_mvp.
"""

import json
import resource
import subprocess
import sys
import time
from dataclasses import asdict
from datetime import UTC, datetime

from backend.domain import Mode, Period, Request, Scope
from backend.engine import run_analysis
from backend.tasks import worker_resources

PERIODS = {
    'day': (datetime(2022, 10, 4, tzinfo=UTC), datetime(2022, 10, 5, tzinfo=UTC)),
    'month': (datetime(2022, 10, 1, tzinfo=UTC), datetime(2022, 11, 1, tzinfo=UTC)),
    'year': (datetime(2022, 1, 1, tzinfo=UTC), datetime(2023, 1, 1, tzinfo=UTC)),
}
CASES = (('1', 'F02'), ('farm/kelmarsh', 'F02'), ('farm/kelmarsh', 'all'))


def measure(object_id: str, goal: str, period: str) -> dict[str, float]:
    """Выполнить один анализ и вернуть секунды, мегабайты памяти и отчёта."""
    catalog, database = worker_resources()
    mode = Mode.COMPREHENSIVE if goal == 'all' else Mode.TARGETED
    request = Request('measure', Scope(object_id, Period(*PERIODS[period])), mode,
                      () if goal == 'all' else (goal,))
    started = time.perf_counter()
    report = run_analysis(request, catalog, database)
    seconds = time.perf_counter() - started
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS сообщает байты, Linux — килобайты.
    peak_mb = peak / (1024 ** 2 if sys.platform == 'darwin' else 1024)
    size_mb = len(json.dumps(asdict(report), default=str).encode()) / 1024 ** 2
    return {'seconds': round(seconds, 1), 'peak_mb': round(peak_mb),
            'report_mb': round(size_mb, 2)}


def main() -> None:
    """Напечатать таблицу по всем случаям."""
    if len(sys.argv) == 4:
        print(json.dumps(measure(*sys.argv[1:])))
        return
    print('| Объект | Цель | Период | Время, с | Пик памяти, МБ | Отчёт, МБ |')
    print('|---|---|---|---|---|---|')
    for object_id, goal in CASES:
        for period in PERIODS:
            output = subprocess.run(
                [sys.executable, '-m', 'tools.measure_mvp', object_id, goal, period],
                check=True, capture_output=True, text=True,
            ).stdout
            result = json.loads(output)
            print(f'| {object_id} | {goal} | {period} | {result["seconds"]} | '
                  f'{result["peak_mb"]} | {result["report_mb"]} |', flush=True)


if __name__ == '__main__':
    main()
