import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from database.importer.files import ROOT, fetch, selected
from database.importer.load import mapping, stream


class TestImport(unittest.TestCase):
    def test_profiles(self):
        self.assertEqual(len(selected('base')), 4)
        self.assertEqual(len(selected('full')), 7)

    def test_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / 'test'
            p.write_bytes(b'abc')
            meta = {'size': 3, 'md5': '900150983cd24fb0d6963f7d28e17f72'}
            with patch('subprocess.run') as curl:
                fetch(p, meta)
                p.write_bytes(b'xyz')
                with self.assertRaises(ValueError):
                    fetch(p, meta)
                curl.assert_not_called()

    def test_events(self):
        text = ('# source\nTimestamp start,Timestamp end,Status,Code,Message,Comment,'
                'Service contract category,IEC category\n'
                '2022-01-01 00:00:00,-,Stop,111,"A, B",,,\n'
                '2022-01-01 00:00:00,,Warning,111,C,,,\n')
        table, cols, rows = stream('Status_Kelmarsh_3_2022.csv', io.BytesIO(text.encode()))
        a, b = rows
        self.assertEqual(table, 'events')
        self.assertIsNone(a[2])
        self.assertEqual(a[cols.index('message')], 'A, B')
        self.assertNotEqual(a[-1], b[-1])

    def test_meter(self):
        data = ('# Date and time,Grid Meter Data Availability,Grid Meter Net Energy (kWh),'
                'Grid Meter Energy Export (kWh)\n2022-01-01 00:00:00,1,0,NaN\n')
        table, _, rows = stream('Device_Data_Kelmarsh_Grid_Meter_2016.csv',
                                io.BytesIO(data.encode()))
        self.assertEqual(table, 'meter_measurements')
        self.assertEqual(next(rows)[2:], (None, '0', '1'))

    def test_turbine_channels(self) -> None:
        """Проверить независимость карт и чтение нуля и пропуска по заголовкам."""
        fields = mapping('turbine') | mapping('turbine_equipment') | mapping('turbine_potential')
        self.assertEqual(len(fields), 71)
        self.assertEqual(len(set(fields.values())), 71)
        headers = list(reversed(fields))
        values = ['NaN' if fields[key] == 'generator_rpm' else '0' for key in headers]
        text = '# Date and time,' + ','.join(headers) + '\n2022-01-01,' + ','.join(values)
        name = 'Turbine_Data_Kelmarsh_2_2022.csv'
        _, columns, rows = stream(name, io.BytesIO(text.encode()))
        row = dict(zip(columns, next(rows), strict=True))
        self.assertIsNone(row['generator_rpm'])
        self.assertEqual(row['pitch_c_deg'], '0')
        with self.assertRaises(ValueError):
            stream(name, io.BytesIO(text.replace('Generator RPM', 'Missing').encode()))

    def test_sql_has_every_target(self):
        ddl = ' '.join(p.read_text() for p in (ROOT / 'database/migrations').glob('*.sql'))
        for path in (ROOT / 'database/mappings').glob('*.yaml'):
            for field in yaml.safe_load(path.read_text()).values():
                self.assertIn(field, ddl)
