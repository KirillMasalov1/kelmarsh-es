"""Синтетический месячный план и начисления на ключах выгрузки SCADA."""

import argparse
import csv
import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

VERSION = "finance.scenario.v1"


@dataclass(frozen=True)
class Charge:
    """Сценарная строка в пенсах на существующей метке устройства."""

    cost_id: str
    device_id: str
    measured_at: str
    category: str
    amount_pence: int


@dataclass(frozen=True)
class Scenario:
    """Неизменяемый снимок одного месяца с явным происхождением сумм."""

    scenario_id: str
    seed: int
    source: str
    keys_sha256: str
    start: str
    end: str
    observations: int
    price_pence_per_mwh: int
    planned_export_mwh: int
    budget_pence: int
    charges: tuple[Charge, ...]
    version: str = VERSION
    synthetic: bool = True
    currency: str = "GBP"
    price_year: int = 2021


def generate(
    keys: Iterable[tuple[str, datetime]], seed: int, source: str
) -> Scenario:
    """Построить сценарий по уникальным меткам турбин одного месяца UTC.

    Args:
        keys: Пары device_id и времени со смещением на сетке 600 с.
        seed: Целый номер варианта. Порядок строк не влияет на результат.
        source: Версия входной выгрузки. Энергия из неё не восстанавливается.

    Returns:
        План парка и две условные позиции на турбину без имитации отказов.

    Raises:
        ValueError: Нет входов, повтор ключа, смешение месяцев или неверная сетка.
    """
    if not source.strip() or type(seed) is not int:
        raise ValueError("Нужны версия выгрузки и целый seed")
    by_device: dict[str, set[datetime]] = {}
    months: set[datetime] = set()
    for device, timestamp in keys:
        if not device.strip() or device != device.strip() or device in {"Grid_Meter", "PMU"}:
            raise ValueError("Ожидается идентификатор турбины")
        if timestamp.utcoffset() is None:
            raise ValueError("У времени отсутствует часовой пояс")
        stamp = timestamp.astimezone(UTC)
        if stamp.minute % 10 or stamp.second or stamp.microsecond:
            raise ValueError("Метка вне сетки 600 с")
        months.add(stamp.replace(day=1, hour=0, minute=0))
        stamps = by_device.setdefault(device, set())
        if stamp in stamps:
            raise ValueError("Повтор ключа SCADA")
        stamps.add(stamp)
    if len(months) != 1:
        raise ValueError("Требуется непустая выборка за один месяц UTC")
    start = months.pop()
    end = start.replace(year=start.year + start.month // 12, month=start.month % 12 + 1)
    ordered = {key: sorted(by_device[key]) for key in sorted(by_device)}
    digest = sha256()
    for device, times in ordered.items():
        for stamp in times:
            digest.update(json.dumps([device, stamp.isoformat()]).encode())
    identity = json.dumps([VERSION, source, digest.hexdigest(), seed])
    scenario_id = sha256(identity.encode()).hexdigest()

    def draw(label: str, size: int) -> int:
        """Получить стабильный индекс независимо от состояния общего генератора."""
        value = sha256(f"{scenario_id}/{label}".encode()).digest()
        return int.from_bytes(value, "big") % size

    charges = []
    for device, times in ordered.items():
        for category, minimum, spread in (("service", 250000, 150001), ("travel", 15000, 20001)):
            cost_id = f"{device}/{category}/1"
            when = times[draw(cost_id, len(times))]
            charges.append(Charge(
                cost_id, device, when.isoformat(), category,
                minimum + draw(cost_id + "/amount", spread),
            ))
    return Scenario(
        scenario_id=scenario_id, seed=seed, source=source,
        keys_sha256=digest.hexdigest(), start=start.isoformat(), end=end.isoformat(),
        observations=sum(map(len, ordered.values())),
        price_pence_per_mwh=4500 + draw("price", 1001),
        planned_export_mwh=400 * len(ordered),
        budget_pence=350000 * len(ordered), charges=tuple(charges),
    )


def main() -> None:
    """Прочитать CSV с ключами и вывести один JSON в стандартный поток."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_path", type=Path)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--source", required=True)
    args = parser.parse_args()
    try:
        with args.csv_path.open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.DictReader(stream)
            if rows.fieldnames != ["device_id", "measured_at"]:
                raise ValueError("Ожидаются столбцы device_id,measured_at")
            keys = ((row["device_id"], datetime.fromisoformat(row["measured_at"]))
                    for row in rows)
            scenario = generate(keys, args.seed, args.source)
    except (OSError, ValueError, TypeError, csv.Error) as error:
        parser.error(str(error))
    print(json.dumps(asdict(scenario), sort_keys=True, ensure_ascii=False))


if __name__ == "__main__":
    main()
