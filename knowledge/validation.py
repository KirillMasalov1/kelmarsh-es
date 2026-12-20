"""Общие проверки YAML для всех разделов БЗ."""

from pathlib import Path

import yaml

from backend.domain import ContractError

ROOT = Path(__file__).resolve().parent


def nonempty_text(value: object) -> str:
    """Проверить обязательную строку определения."""
    if not isinstance(value, str) or not value.strip():
        raise ContractError(f'Ожидается непустая строка, получено {value!r}')
    return value


def yaml_list(value: object) -> list:
    """Проверить тип последовательности YAML."""
    if not isinstance(value, list):
        raise ContractError('Ожидается список YAML')
    return value


def unique_names(value: object) -> tuple[str, ...]:
    """Проверить непустой перечень уникальных ключей."""
    keys = tuple(nonempty_text(key) for key in yaml_list(value))
    if not keys or len(set(keys)) != len(keys):
        raise ContractError(f'Пустой список или повтор ключа: {keys}')
    return keys


def positive_integer(value: object) -> int:
    """Проверить номер версии или приоритет."""
    if type(value) is not int or value < 1:
        raise ContractError(f'Ожидается положительное целое число: {value!r}')
    return value


class UniqueKeyLoader(yaml.SafeLoader):
    """Чтение без молчаливой замены повторяющихся полей."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict:
        """Отклонить неоднозначные ключи в одной записи."""
        result = super().construct_mapping(node, deep)
        if len(result) != len(node.value):
            raise ContractError(f'Повтор поля в строке {node.start_mark.line + 1}')
        return result


def check_fields(row: dict, names: str) -> None:
    """Проверить точный набор полей записи."""
    if not isinstance(row, dict) or set(row) != set(names.split()):
        raise ContractError(f'Ожидаются поля {names}')


def read_mapping(path: Path) -> dict:
    """Прочитать одну карту с проверкой повторяющихся полей."""
    data = yaml.load(path.read_text(encoding='utf-8'), Loader=UniqueKeyLoader)
    if not isinstance(data, dict) or not data:
        raise ContractError(f'Ожидается непустая карта в {path.name}')
    return data


def require(valid: bool, message: str) -> None:
    """Отвергнуть несогласованную декларацию до публикации."""
    if not valid:
        raise ContractError(message)
