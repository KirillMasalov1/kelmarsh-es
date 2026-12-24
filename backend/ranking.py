"""Сравнение диагностических версий по всем сохранённым группам проверки."""

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from fractions import Fraction

from .domain import Verification


@dataclass(frozen=True, slots=True)
class EvidenceCounts:
    """Числа однородных наблюдений одной версии на одном объекте."""

    confirmed: int
    positive: int
    negative: int
    conflict: int
    total: int

    @property
    def ranking_key(self) -> tuple[Fraction, Fraction, Fraction, int] | None:
        """Сравнить доли поддержки и прямых подтверждений, затем полноту проверки."""
        if self.conflict or not self.positive:
            return None
        assessed = self.positive + self.negative
        return (Fraction(self.positive, self.total), Fraction(self.confirmed, self.total),
                Fraction(assessed, self.total), assessed)

    def describe_support(self) -> str:
        """Показать полный знаменатель даже при единственном доступном сравнении."""
        if self.conflict:
            return 'Есть противоречия. Сначала сверьте данные.'
        if not self.positive and not self.negative:
            return 'Нет наблюдений, по которым можно оценить версию.'
        if self.confirmed:
            label = 'Есть прямое подтверждение на отдельных наблюдениях.'
        elif not self.positive:
            label = 'Доступные свидетельства против версии.'
        elif self.positive == self.negative:
            label = 'Свидетельств за и против поровну.'
        elif self.positive < self.negative:
            label = 'Свидетельств против больше.'
        else:
            label = 'Есть косвенная поддержка.'
        return (f'{label} Поддержка — {self.positive} из {self.total}. '
                f'Оценено — {self.positive + self.negative} из {self.total}.')


def rank_hypotheses(reviews: tuple[Verification, ...]) -> tuple[Verification, ...]:
    """Проставить места без перестановки исходных групп и ссылок на решения.

    Внутри объекта и единицы сравниваем доли поддержки и прямых подтверждений,
    затем покрытие и число оценённых наблюдений. В знаменатель входят пропуски.
    При конфликте или отсутствии поддержки место не назначается.

    Равные результаты делят место. Проверки качества и наблюдения остаются
    в ходе анализа, включая исходные свидетельства уточняющих версий.

    Args:
        reviews: Группы проверок одного вопроса со ссылками на решения.

    Returns:
        Группы в исходном порядке с местом и пояснением для диагностических версий.
    """
    groups = defaultdict(lambda: defaultdict(Counter))
    for item in reviews:
        if item.role == 'diagnostic':
            groups[item.example.object_id, item.unit][item.hypothesis][item.status] += item.count

    labels = {}
    for (device, unit), versions in groups.items():
        evidence = {}
        for name, counts in versions.items():
            evidence[name] = EvidenceCounts(
                counts['confirmed'], counts['confirmed'] + counts['supported'],
                counts['against'] + counts['refuted'], counts['conflict'], counts.total(),
            )
        priorities = {name: row.ranking_key for name, row in evidence.items()}
        scores = sorted({key for key in priorities.values() if key is not None}, reverse=True)
        places = {key: position for position, key in enumerate(scores, 1)}
        for name, row in evidence.items():
            labels[device, unit, name] = (places.get(priorities[name]), row.describe_support())

    ranked = []
    for item in reviews:
        if item.role == 'diagnostic':
            rank, reason = labels[item.example.object_id, item.unit, item.hypothesis]
            item = replace(item, rank=rank, rank_reason=reason)
        ranked.append(item)
    return tuple(ranked)
