"""Проверка каталога задач без подключения к PostgreSQL."""

import tempfile
import unittest
from pathlib import Path

from backend.domain import ContractError
from knowledge.search import ROOT, load_search


class SearchTests(unittest.TestCase):
    """Связность графа и ограничения его структуры."""

    def test_shared(self) -> None:
        """Приоритет принадлежит ребру, определение гипотезы общее."""
        catalog = load_search()
        self.assertEqual({g.id for g in catalog.goals}, {f'F{i:02}' for i in range(1, 15)})
        self.assertIs(catalog.branches('F02')[0], catalog.branches('F07')[0])
        for goal in catalog.goals:
            self.assertTrue(catalog.branches(goal.id))
        with self.assertRaises(ContractError):
            catalog.branches('unknown')

    def test_invalid_graph(self) -> None:
        """Обнаружить циклы через гипотезу, дубли, неверные типы и ссылки."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for directory, name in (('frames', 'classes'), ('goals', 'catalog'),
                                    ('hypotheses', 'catalog')):
                path = Path(directory) / (name + '.yaml')
                (root / directory).mkdir()
                (root / path).write_bytes((ROOT / path).read_bytes())
            path = root / 'goals/catalog.yaml'
            original = path.read_text()
            for old, new in (
                ('H_STOP', 'MISSING'), ('priority: 10', 'priority: true'),
                ('id: F01', 'id: F02'), ('id: F01', 'id: F01\n  id: F01'),
                ('[F04]', '[F02]'), ('[Farm]', '[Unknown]'),
                ('required: [F14]', 'required: F14'),
                ('companions: [F02]', 'companions: [F01]'),
                ('companions: [F02]', 'companions: [F99]'),
                ('tool: overview', 'tool: invented'),
                ('audience: [analyst]', 'audience: [unknown]'),
            ):
                with self.subTest(change=new), self.assertRaises(ContractError):
                    path.write_text(original.replace(old, new, 1))
                    load_search(root)
            path.write_text(original.replace('priority: 10', 'priority: 40', 1))
            self.assertEqual(load_search(root).branches('F02')[0].id, 'H_LIMIT')
