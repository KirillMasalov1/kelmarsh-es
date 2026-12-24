"""Форматирование готовых строк ответа по сохранённым шаблонам БЗ."""

from collections.abc import Mapping
from datetime import datetime
from itertools import groupby

from .answer_data import AnswerRow, AnswerValue, DisplayValue
from .domain import Outcome, Scalar

MONTHS = ('января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа',
          'сентября', 'октября', 'ноября', 'декабря')
MONTH_NAMES = ('январь', 'февраль', 'март', 'апрель', 'май', 'июнь', 'июль', 'август',
               'сентябрь', 'октябрь', 'ноябрь', 'декабрь')
STATUSES = {
    'Informational': 'информационные', 'Warning': 'предупреждения', 'Stop': 'остановки',
    'Communication': 'потеря связи', 'Curtailment': 'ограничение мощности',
}
LOSS_GROUPS = {
    'lagging': 'работа без остановок, но с мощностью ниже ожидаемой',
    'stop': 'остановки',
    'limit': 'ограничение мощности уставкой',
    'unexplained': 'без явного признака',
}
VERIFICATION_UNITS = {
    'interval': 'меток', 'comparison': 'сравнений', 'episode': 'эпизодов',
    'period': 'объектов',
}


def number(value: float, digits: int = 0) -> str:
    """Записать число по-русски: запятая, неразрывные разряды, настоящий минус."""
    text = f'{abs(value):,.{digits}f}'.replace(',', '\u00a0').replace('.', ',')
    if ',' in text:
        text = text.rstrip('0').rstrip(',')
    return ('−' if value < 0 and text != '0' else '') + text


def plural(count: int, one: str, few: str, many: str) -> str:
    """Согласовать существительное с целым числом.

    Args:
        count: Число наблюдений.
        one: Форма для одного предмета.
        few: Форма для двух, трёх или четырёх предметов.
        many: Форма для пяти предметов.

    Returns:
        Число с согласованным существительным.
    """
    tail = count % 100
    if tail in range(11, 15) or count % 10 in (0, *range(5, 10)):
        word = many
    else:
        word = one if count % 10 == 1 else few
    return f'{number(count)}\u00a0{word}'


def energy(kwh: float) -> str:
    """Показать энергию из кВт·ч, начиная с тысячи — в МВт·ч."""
    if abs(kwh) >= 1000:
        return number(kwh / 1000, 1) + '\u00a0МВт·ч'
    return number(kwh, 1) + '\u00a0кВт·ч'


def duration(seconds: float) -> str:
    """Показать длительность двумя старшими единицами."""
    if seconds < 60:
        return f'{number(seconds)}\u00a0с'
    minutes = round(seconds / 60)
    days, rest = divmod(minutes, 1440)
    hours, minutes = divmod(rest, 60)
    parts = [(days, 'сут'), (hours, 'ч'), (minutes, 'мин')]
    return ' '.join(f'{value}\u00a0{unit}' for value, unit in parts if value)


def moment(value: datetime | str) -> str:
    """Записать дату и время UTC, например «4 января 2022, 22:51»."""
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return f'{value.day}\u00a0{MONTHS[value.month - 1]} {value.year}, {value:%H:%M}'


def percent(share: float, digits: int = 0) -> str:
    """Записать долю в процентах, не превращая неполные данные в 100 %.

    Args:
        share: Доля для перевода в проценты.
        digits: Число знаков после запятой.

    Returns:
        Процентная запись с учётом округления.
    """
    text = number(share * 100, digits)
    if share < 1 and text == '100':
        text = number(int(share * 10000) / 100, 2)
        text = 'почти 100' if text == '100' else text
    return text + '\u00a0%'


def format_turbine_name(device: str) -> str:
    """Назвать машину по идентификатору каталога."""
    return f'турбина {device}' if device.isdigit() else device


def capitalize_first_letter(text: str) -> str:
    """Начать строку с заглавной буквы, не меняя остальные."""
    return text[:1].upper() + text[1:]


def _format_power_difference(delta: float) -> str:
    """Назвать разницу мощностей словом вместо знака."""
    if delta == 0:
        return 'мощность совпадает'
    return f'на {number(abs(delta), 1)}\u00a0кВт {"меньше" if delta < 0 else "больше"}'



def _format_owner_prefix(device: str, *, lower: bool = False) -> str:
    """Подписать строку именем машины для отчёта по парку."""
    if not device:
        return ''
    name = format_turbine_name(device)
    return (name.lower() if lower else capitalize_first_letter(name)) + ': '


def _format_value(value: AnswerValue, goal: str, templates: Mapping[str, str]) -> Scalar:
    """Подставить значение, вложенный фрагмент или локализованную величину.

    Args:
        value: Значение для отображения.
        goal: Идентификатор вопроса.
        templates: Шаблоны текста с ключами из базы знаний.

    Returns:
        Значение для подстановки в шаблон.
    """
    if isinstance(value, AnswerRow):
        return _render_row(value, goal, templates)
    if not isinstance(value, DisplayValue):
        return value
    arguments = tuple(_format_value(item, goal, templates) if isinstance(item, (DisplayValue, AnswerRow))
                      else item for item in value.arguments)
    match value.style:
        case 'join':
            separator, *items = arguments
            return separator.join(items)
        case 'pattern':
            pattern, *items = arguments
            return pattern.format(*items)
        case 'month' | 'month_name':
            date, = arguments
            name = MONTH_NAMES[date.month - 1]
            return f'{name} {date.year}' if value.style == 'month' else name
        case 'journal_status':
            status, = arguments
            return STATUSES.get(status, status)
        case 'loss_group':
            group, = arguments
            return capitalize_first_letter(LOSS_GROUPS[group])
        case 'verification_unit':
            unit, = arguments
            return VERIFICATION_UNITS[unit]
        case 'owner_lower':
            return _format_owner_prefix(*arguments, lower=True)
        case _:
            return _FORMATTERS[value.style](*arguments)


_FORMATTERS = {
    'number': number, 'energy': energy, 'duration': duration, 'percent': percent,
    'plural': plural, 'moment': moment, 'turbine': format_turbine_name, 'title': capitalize_first_letter,
    'owner': _format_owner_prefix, 'compared': _format_power_difference,
}


def _render_row(row: AnswerRow, goal: str, templates: Mapping[str, str]) -> str:
    """Подставить подготовленные значения в одну строку версии БЗ.

    Args:
        row: Строка с ключом шаблона и параметрами.
        goal: Идентификатор вопроса.
        templates: Шаблоны текста с ключами из базы знаний.

    Returns:
        Текст с подставленными параметрами.
    """
    return templates[f'{goal}.{row.template}'].format(**{
        key: _format_value(value, goal, templates) for key, value in row.values
    })


def compose_answer(
    outcome: Outcome, rows: tuple[AnswerRow, ...], templates: Mapping[str, str],
) -> tuple[str, ...]:
    """Собрать строки по порядку БЗ и сократить повторяющиеся группы.

    Args:
        outcome: Результат одного вопроса.
        rows: Наблюдения одного входа правила.
        templates: Шаблоны текста с ключами из базы знаний.

    Returns:
        Готовые строки ответа в порядке показа.
    """
    if not rows:
        return ()
    goal = outcome.check.goal
    if f'{goal}.cause.{outcome.cause}' in templates:
        rows = (*rows, AnswerRow('cause', f'cause.{outcome.cause}'))
    order = templates[f'{goal}.display.order'].split()
    positions = {section: index for index, section in enumerate(order)}
    arranged = sorted(rows, key=lambda row: positions[row.section])
    maximum = int(templates.get(f'{goal}.display.limit', '0'))
    answer = []
    for _, group in groupby(arranged, key=lambda row: row.section):
        section = tuple(group)
        if maximum and len(section) > maximum + 1:
            answer.extend(_render_row(row, goal, templates) for row in section[:maximum])
            answer.append(templates[f'{goal}.display.remaining'].format(count=len(section) - maximum))
        else:
            answer.extend(_render_row(row, goal, templates) for row in section)
    return tuple(answer)


def compose_verdict(rows: tuple[AnswerRow, ...], templates: Mapping[str, str]) -> tuple[str, ...]:
    """Подставить готовые основания и счётчики в общие шаблоны вердикта.

    Args:
        rows: Наблюдения одного входа правила.
        templates: Шаблоны текста с ключами из базы знаний.

    Returns:
        Строки вердикта без повторов в порядке появления.
    """
    return tuple(dict.fromkeys(_render_row(row, 'verdict', templates) for row in rows))
