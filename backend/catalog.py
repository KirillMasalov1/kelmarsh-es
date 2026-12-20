"""Каталог знаний и доступ к применимым правилам."""

from dataclasses import dataclass

from knowledge.definitions import Bundle, Production

from .domain import Check, Frame, Mode, Relation, Rule, Scope, Source


@dataclass(frozen=True, slots=True)
class Catalog:
    """Согласованная версия модели объектов и знаний на время запуска."""

    bundle: Bundle
    assets: tuple[Frame, ...]

    def version(self) -> Source:
        """Вернуть идентификатор и версию загруженного набора знаний."""
        return self.bundle.version

    def frame(self, object_id: str) -> Frame:
        """Получить фрейм по ID или вызвать ContractError для неизвестного ID."""
        raise NotImplementedError

    def relations(self, object_id: str, predicate: str) -> tuple[Relation, ...]:
        """Вернуть исходящие связи заданного типа без транзитивного замыкания."""
        raise NotImplementedError

    def incoming(self, object_id: str, predicate: str) -> tuple[Relation, ...]:
        """Вернуть прямые связи с указанной целью без изменения их направления."""
        raise NotImplementedError

    def checks(self, scope: Scope, mode: Mode) -> tuple[Check, ...]:
        """Перечислить доступные начальные проверки для объекта и периода."""
        raise NotImplementedError

    def production(self, rule: Rule) -> Production:
        """Найти операцию и разрешённые выходы по ID и версии правила."""
        raise NotImplementedError

    def rules(self, check: Check) -> tuple[Rule, ...]:
        """Вернуть применимые правила в порядке зависимостей без циклов."""
        raise NotImplementedError


def build_catalog(bundle: Bundle, assets: tuple[Frame, ...]) -> Catalog:
    """Связать паспорта с классами и проверить уникальность ID и привязки слотов."""
    raise NotImplementedError('Привязка паспортов к БЗ')
