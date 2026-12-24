"""Сверка оценок выработки F02 для одного десятиминутного интервала."""

from typing import NamedTuple

FORMULA_VERSION = 'F02.audit.v1'


class LossInputs(NamedTuple):
    """Исходные значения одной турбины с общей меткой UTC."""

    power_kw: float | None
    potential_kw: float | None
    learned_pc_kw: float | None
    primary_reference_kw: float | None
    secondary_reference_kw: float | None
    theoretical_kwh: float | None
    lost_kwh: float | None


class LossFacts(NamedTuple):
    """Расчёты и остатки в единицах, указанных в именах полей."""

    candidate_kw: float | None
    calculated_theoretical_kwh: float | None
    calculated_loss_kwh: float | None
    cascade_residual_kw: float | None
    energy_residual_kwh: float | None
    loss_residual_kwh: float | None
    positive_kwh: float | None
    negative_kwh: float | None
    formula_version: str = FORMULA_VERSION


def _residual(source: float | None, estimate: float | None) -> float | None:
    """Вычесть расчёт из исходной оценки при наличии обоих значений."""
    if source is None or estimate is None:
        return None
    return source - estimate


def calculate_losses(row: LossInputs) -> LossFacts:
    """Сопоставить исходные оценки с гипотезой F02, сохраняя знак и пропуски.

    Args:
        row: Оценки мощности в кВт и энергии в кВт·ч за десять минут. Пропуски задаются
            None.

    Returns:
        Оценки мощности в кВт, энергии и потерь в кВт·ч, остатки и версия формулы.
    """
    models = (row.learned_pc_kw, row.primary_reference_kw, row.secondary_reference_kw)
    candidate = next((value for value in models if value is not None), None)
    theoretical = None if row.potential_kw is None else row.potential_kw / 6
    loss = None
    if row.potential_kw is not None and row.power_kw is not None:
        loss = (row.potential_kw - max(row.power_kw, 0.0)) / 6
    return LossFacts(
        candidate, theoretical, loss,
        _residual(row.potential_kw, candidate),
        _residual(row.theoretical_kwh, theoretical),
        _residual(row.lost_kwh, loss),
        None if row.lost_kwh is None else max(row.lost_kwh, 0.0),
        None if row.lost_kwh is None else min(row.lost_kwh, 0.0),
    )
