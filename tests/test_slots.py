"""Согласованность проекта БЗ, карт импорта и расчётов."""

import unittest

import yaml

from database.importer.files import ROOT
from database.importer.load import mapping


class SlotTests(unittest.TestCase):
    """Проверки динамических слотов."""

    def test_sources(self) -> None:
        """Каждый канал должен быть привязан ровно один раз в своей таблице."""
        spec = yaml.safe_load((ROOT / 'knowledge/frames/slots.yaml').read_text())
        expected = {
            'turbine_measurements': (
                mapping('turbine') | mapping('turbine_equipment') | mapping('turbine_potential')
            ),
            'meter_measurements': mapping('meter'),
            'pmu_measurements': mapping('pmu'),
        }
        self.assertEqual(spec['sources'].keys(), expected.keys())
        for table, classes in spec['sources'].items():
            columns = []
            for slots in classes.values():
                for binding in slots.values():
                    if isinstance(binding, dict):
                        columns.extend(binding.values())
                    else:
                        columns.append(binding)
            self.assertCountEqual(columns, expected[table].values())
        estimates = spec['provider_estimates']['turbine_measurements']
        self.assertTrue(set(mapping('turbine_potential').values()) <= set(estimates))
        self.assertTrue(set(estimates) <= set(expected['turbine_measurements'].values()))

    def test_frame_structure(self) -> None:
        """Проверить иерархию, позиции и владельцев для модели MM92."""
        root = ROOT / 'knowledge'
        model = yaml.safe_load((root / 'frames/classes.yaml').read_text())
        slots = yaml.safe_load((root / 'frames/slots.yaml').read_text())
        relations = yaml.safe_load((root / 'relations/types.yaml').read_text())
        parents = model['parents']
        for name in parents:
            seen = set()
            current = name
            while current is not None:
                self.assertNotIn(current, seen)
                seen.add(current)
                current = parents[current]
        self.assertLessEqual(set(slots['static']), set(parents))
        self.assertLessEqual(set(model['devices'].values()), set(parents))
        for owner, parts in model['parts'].items():
            self.assertIn(owner, parents)
            self.assertLessEqual(set(parts.values()), set(parents))
        nodes = {'': 'MM92'}

        def expand(owner: str, prefix: str, path: tuple[str, ...]) -> None:
            self.assertNotIn(owner, path)
            for part, child in model['parts'].get(owner, {}).items():
                for pos in model['positions'].get(child, [None]):
                    key = prefix + part + (f'/{pos}' if pos else '')
                    self.assertNotIn(key, nodes)
                    nodes[key] = child
                    expand(child, key + '/', (*path, owner))

        expand('MM92', '', ())
        self.assertEqual(nodes['drivetrain/gearbox/lubrication'], 'Lubrication')
        for link in relations['links']:
            rule = relations['predicates'][link['predicate']]
            self.assertEqual(nodes[link['subject']], rule['from'])
            for pos in model['positions'][rule['to']]:
                self.assertEqual(nodes[link['target'].format(position=pos)], rule['to'])
        for owner, bindings in slots['sources']['turbine_measurements'].items():
            self.assertIn(owner, {*nodes.values(), parents['MM92']})
            if owner in model['positions']:
                for binding in bindings.values():
                    self.assertCountEqual(binding, model['positions'][owner])
        self.assertEqual(slots['lineage'].keys(), slots['calculations'].keys())
