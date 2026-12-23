"""Расчёты BI v1 по проверенным входам одного сценария без обращения к БД."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from backend.domain import Fact, Period, Quality


@dataclass(frozen=True)
class Export:
    """Объём сетевого экспорта и согласованная цена на метке UTC."""

    measured_at: datetime
    export_kwh: Decimal | None
    price_gbp_mwh: Decimal | None


@dataclass(frozen=True)
class CashFlow:
    """Полные затраты за вычетом ликвидационной стоимости и отпуск за год."""

    year: int
    net_cost_gbp: Decimal
    export_mwh: Decimal


@dataclass(frozen=True)
class Failure:
    """Один отказ из истории №11, независимо от количества нарядов."""

    failure_id: str
    failed_at: datetime
    restored_at: datetime | None


def _utc(stamp: datetime) -> None:
    if stamp.utcoffset() != timedelta(0):
        raise ValueError("Ожидается время UTC")


def _grid(stamp: datetime) -> None:
    _utc(stamp)
    if stamp.minute % 10 or stamp.second or stamp.microsecond:
        raise ValueError("Метка вне сетки 600 с")


def _validate_period(period: Period) -> None:
    _utc(period.start)
    _utc(period.end)
    if period.start >= period.end:
        raise ValueError("Пустое окно")


def _finite(value: Decimal) -> Decimal:
    if not value.is_finite():
        raise ValueError("Нужно конечное число")
    return value


def revenue_gbp(period: Period, exports: Iterable[Export]) -> Decimal | None:
    """Посчитать продажи одного сетевого счётчика на полной сетке UTC.

    Args:
        period: Окно [start, end) по границам 600 с.
        exports: По одной строке на метку после проверки F14 и выбора тарифа.
            Неоднозначную цену передают как None. Порядок строк произвольный.

    Returns:
        Сумма GBP без округления или None при пропуске объёма, цены или строки.

    Raises:
        ValueError: Повтор, неверная сетка, отрицательный экспорт или неверное окно.
    """
    _validate_period(period)
    seen: set[datetime] = set()
    total = Decimal(0)
    complete = True
    _grid(period.start)
    _grid(period.end)
    for row in exports:
        stamp = row.measured_at
        _grid(stamp)
        if stamp in seen or not period.start <= stamp < period.end:
            raise ValueError("Повтор метки или выход за окно")
        seen.add(stamp)
        if row.export_kwh is not None and _finite(row.export_kwh) < 0:
            raise ValueError("Импорт учитывается отдельно")
        if row.price_gbp_mwh is None or row.export_kwh is None:
            complete = False
        else:
            total += row.export_kwh * _finite(row.price_gbp_mwh)
    expected = (period.end - period.start) // timedelta(minutes=10)
    return total / 1000 if complete and len(seen) == expected else None


def opex_gbp(
    positions: Iterable[tuple[str, Decimal | None]], *, complete: bool
) -> Decimal | None:
    """Сложить признанные в окне позиции OPEX в GBP по уникальным cost_id."""
    seen: set[str] = set()
    total = Decimal(0)
    for cost_id, amount in positions:
        if not cost_id.strip() or cost_id in seen:
            raise ValueError("Нет ключа расхода или позиция повторяется")
        seen.add(cost_id)
        if amount is None:
            complete = False
        elif _finite(amount) < 0:
            raise ValueError("Ожидается неотрицательная сумма расхода")
        else:
            total += amount
    return total if complete else None


def ebitda_gbp(revenue: Decimal | None, opex: Decimal | None) -> Decimal | None:
    """Вычесть полную смету из продаж того же окна и сценария."""
    if revenue is None or opex is None:
        return None
    return _finite(revenue) - _finite(opex)


def lcoe_gbp_mwh(
    flows: Sequence[CashFlow], rate: Decimal, horizon: int
) -> Decimal | None:
    """Привести годовые суммы и МВт·ч к году 0 в постоянных ценах.

    Нужны все годы от 0 до horizon по порядку. Пропуск года или отсутствие
    отпуска исключают результат. Ставка задана в долях, строго выше −1.
    """
    if _finite(rate) <= -1 or horizon < 1:
        raise ValueError("Недопустимая ставка или горизонт")
    if len(flows) != horizon + 1:
        return None
    costs = energy = Decimal(0)
    for year, flow in enumerate(flows):
        if flow.year != year or _finite(flow.export_mwh) < 0:
            raise ValueError("Нарушена последовательность лет или знак отпуска")
        factor = (1 + rate) ** year
        costs += _finite(flow.net_cost_gbp) / factor
        energy += flow.export_mwh / factor
    return costs / energy if energy else None


def _usable(fact: Fact) -> bool:
    coverage = fact.coverage
    return (
        fact.quality == Quality.VALID and fact.value is not None
        and (coverage is None or
             coverage.expected == coverage.present == coverage.usable > 0)
    )


def lost_revenue_gbp(
    loss: Fact, price_gbp_mwh: Decimal | None, *, coverage_verified: bool
) -> Decimal | None:
    """Оценить один итог F02 за окно постоянной цены после проверки F14."""
    if loss.key not in {"F02.stop_kwh", "F02.positive_kwh"} or loss.unit != "kWh":
        raise ValueError("Нужна положительная недовыработка F02 в кВт·ч")
    if not coverage_verified or not _usable(loss) or price_gbp_mwh is None:
        return None
    energy = _finite(Decimal(str(loss.value)))
    if energy < 0:
        raise ValueError("Отрицательная величина положительных потерь")
    return energy * _finite(price_gbp_mwh) / 1000


def capacity_percent(factor: Fact) -> Decimal | None:
    """Перевести готовую месячную долю F01 в проценты без ограничения сверху."""
    if factor.key != "F01.capacity_factor" or factor.unit != "1":
        raise ValueError("Нужна доля F01")
    return _finite(Decimal(str(factor.value))) * 100 if _usable(factor) else None


def reliability_hours(
    period: Period, failures: Iterable[Failure], operating_hours: Decimal | None,
    *, history_complete: bool,
) -> tuple[Decimal | None, Decimal | None]:
    """Рассчитать MTBF и MTTR по одной группе узлов и версии истории.

    Args:
        period: Окно UTC [start, end).
        failures: Уникальные отказы, включая начавшиеся до окна и открытые.
        operating_hours: Проверенная суммарная наработка группы внутри окна.
        history_complete: Подтверждена полнота истории отказов и восстановлений.

    Returns:
        MTBF по началам и MTTR по завершениям в часах. При нулевом
        знаменателе неизвестен соответствующий результат. Пропуск наработки
        ограничивает только MTBF.

    Raises:
        ValueError: Ошибка ключа, времени или отрицательная наработка.
    """
    _validate_period(period)
    if operating_hours is not None and _finite(operating_hours) < 0:
        raise ValueError("Отрицательная наработка")
    seen: set[str] = set()
    starts = finishes = 0
    elapsed = timedelta()
    for failure in failures:
        if not failure.failure_id.strip() or failure.failure_id in seen:
            raise ValueError("Нет ключа отказа или ключ повторяется")
        seen.add(failure.failure_id)
        _utc(failure.failed_at)
        if period.start <= failure.failed_at < period.end:
            starts += 1
        restored = failure.restored_at
        if restored is not None:
            _utc(restored)
            if restored < failure.failed_at:
                raise ValueError("Восстановление раньше отказа")
            if period.start <= restored < period.end:
                finishes += 1
                elapsed += restored - failure.failed_at
    if not history_complete:
        return None, None
    mtbf = operating_hours / starts if starts and operating_hours is not None else None
    microseconds = elapsed // timedelta(microseconds=1)
    mttr = Decimal(microseconds) / (3600000000 * finishes) if finishes else None
    return mtbf, mttr
