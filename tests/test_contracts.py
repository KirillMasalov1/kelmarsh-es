"""Проверка связности публичных типов без запуска компонентов."""

import inspect
import unittest
from dataclasses import is_dataclass
from typing import get_type_hints

from knowledge import definitions
from backend import api, catalog, domain, engine, explanation, postgres_facts, tasks


class ContractTests(unittest.TestCase):
    """Защита структуры сообщений и сигнатур интерфейсов."""

    def test_contracts(self) -> None:
        """Проверить неизменяемость записей и разрешимость аннотаций."""
        for module in (domain, definitions, catalog, engine, explanation, postgres_facts, tasks, api):
            for name, cls in inspect.getmembers(module, inspect.isclass):
                if cls.__module__ != module.__name__:
                    continue
                with self.subTest(module=module.__name__, name=name):
                    if is_dataclass(cls):
                        self.assertTrue(cls.__dataclass_params__.frozen)
                        self.assertTrue(get_type_hints(cls))
                    elif module is not domain:
                        for key, method in vars(cls).items():
                            if key.startswith('_') or not inspect.isfunction(method):
                                continue
                            hints = get_type_hints(method)
                            expected = set(inspect.signature(method).parameters)
                            self.assertEqual(set(hints), expected - {'self'} | {'return'})
                            self.assertTrue(inspect.getdoc(method))
