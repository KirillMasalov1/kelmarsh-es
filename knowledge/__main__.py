"""Локальная проверка деклараций без подключения к PostgreSQL."""

import argparse
from pathlib import Path

from backend.domain import ContractError
from knowledge.loader import load_bundle
from knowledge.search import ROOT


def main() -> None:
    """Проверить комплект файлов и вывести состав принятой версии."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT, help='Каталог с manifest.yaml')
    args = parser.parse_args()
    try:
        bundle = load_bundle(args.root)
    except ContractError as error:
        parser.exit(1, f'Ошибка БЗ — {error}\n')
    print(f'{bundle.version.name} · версия {bundle.version.version}')
    print(f'Фреймы {len(bundle.frames)}, связи {len(bundle.relations)}, '
          f'сигналы {len(bundle.signals)}, расчёты {len(bundle.schema.calculations)}')
    for model in bundle.schema.models:
        print(f'{model.class_id} · узлы {len(model.parts)}, связи модели {len(model.links)}')
    print(f'Цели {len(bundle.goals)}, гипотезы {len(bundle.hypotheses)}, '
          f'правила {len(bundle.productions)}, из них пилотных {len(bundle.schema.pilots)}')


if __name__ == '__main__':
    main()
