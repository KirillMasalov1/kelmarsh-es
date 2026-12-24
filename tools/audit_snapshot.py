"""Измерение памяти чтения одной турбины без БД и механизма вывода."""

import gc
import tracemalloc
from datetime import UTC, datetime

from backend.calculations import AnalysisSnapshot
from backend.catalog import build_catalog
from backend.domain import Fact, Metric, Period, Scope, Source
from backend.features import STEP
from backend.postgres_facts import window_facts
from knowledge.loader import load_bundle

START = datetime(2022, 1, 1, tzinfo=UTC)
SOURCE = Source('Синтетические измерения', '1', 'tools/audit_snapshot.py')
STEPS_PER_DAY = 144


def read(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
    """Заполнить все метки запрошенной порции одинаковыми значениями."""
    scope = metrics[0].scope
    keys = tuple(metric.key for metric in metrics)
    steps = (scope.period.end - scope.period.start) // STEP
    rows = [(scope.object_id, scope.period.start + index * STEP, *([1] * len(keys)))
            for index in range(steps)]
    return window_facts(scope, keys, rows, {key: {START.year: SOURCE} for key in keys})


def main() -> None:
    """Напечатать длительность, число каналов, текущую и пиковую память в байтах."""
    catalog = build_catalog(load_bundle(), ())
    keys = tuple(signal.key for signal in catalog.bundle.signals
                 if signal.key.startswith('turbine_measurements.'))
    print('Дни, каналы, память, пик', flush=True)
    for channel_count in (1, 7):
        for days in (1, 31, 365):
            gc.collect()
            snapshot = AnalysisSnapshot(catalog, read, None, STEPS_PER_DAY)
            scope = Scope('1', Period(START, START + STEPS_PER_DAY * days * STEP))
            tracemalloc.start()
            try:
                snapshot.load_channels(scope, keys[:channel_count])
                current, peak = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
            print(days, channel_count, current, peak, flush=True)


if __name__ == '__main__':
    main()
