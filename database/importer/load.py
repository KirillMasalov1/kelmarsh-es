"""Read selected source columns in UTC, preserving source row identity."""
import csv
import io
import re
import zipfile
from datetime import datetime
from pathlib import Path

import psycopg
import yaml
from psycopg import sql

from .files import ROOT


def mapping(name: str) -> dict[str, str]:
    """Прочитать карту заголовков CSV и столбцов PostgreSQL."""
    return yaml.safe_load((ROOT / f'database/mappings/{name}.yaml').read_text())


def stream(name, binary, *, supplement=None):
    match = re.search(r'Kelmarsh_([1-6]|PMU|Grid_Meter)_', name)
    device = match[1]
    kind = {'Grid_Meter': 'meter', 'PMU': 'pmu'}.get(device, 'turbine')
    events = name.startswith('Status_')
    fields = mapping('events' if events else kind)
    if kind == 'turbine' and not events:
        if supplement is None:
            fields.update(mapping('turbine_equipment'))
            fields.update(mapping('turbine_potential'))
        else:
            fields = supplement
    text = io.TextIOWrapper(binary, encoding='utf-8-sig', newline='')
    reader = csv.reader(text)
    header = next(row for row in reader if row and row[0].removeprefix('# ')
                  in ('Date and time', 'Timestamp start'))
    indices = [header.index(key) for key in fields]
    columns = ['device_id', *fields.values()]
    table = 'events' if events else kind + '_measurements'
    if events:
        columns.extend(['source_file', 'source_row'])
    else:
        columns.insert(1, 'measured_at')

    def rows():
        for number, row in enumerate(reader, 1):
            if not row:
                continue
            if len(row) != len(header):
                raise ValueError((name, number, len(row), len(header)))
            values = [None if row[i].strip().lower() in ('', 'nan', '-') else row[i]
                      for i in indices]
            if events:
                yield (device, *values, name, number)
            else:
                yield (device, row[0], *values)
    return table, columns, rows()


def load(db, path):
    total = 0
    if path.suffix == '.csv':
        with path.open(encoding='utf-8-sig', newline='') as file:
            reader = csv.reader(file)
            next(reader)
            for row in reader:
                if 'static' in path.name:
                    key = row[1].split()[-1]
                    db.execute("INSERT INTO devices VALUES (%s,'turbine',%s)", (key, row[1]))
                    row[-1] = datetime.strptime(row[-1], '%d/%m/%Y').date()
                    db.execute('INSERT INTO turbines VALUES (' + ','.join(['%s']*14) + ')',
                               [key, row[0], *row[2:]])
                else:
                    db.execute('INSERT INTO signals VALUES (%s,%s,%s,%s)', row)
                total += 1
        return total
    return copy_archive(db, path)


def copy_archive(
    db: psycopg.Connection, path: Path, *, supplement: dict[str, str] | None = None,
) -> int:
    """Загрузить архив целиком либо только новые сигналы во временную таблицу."""
    total = 0
    with zipfile.ZipFile(path) as archive:
        for member in archive.namelist():
            name = Path(member).name
            if not name.endswith('.csv'):
                continue
            if supplement is not None and not name.startswith('Turbine_Data_'):
                continue
            with archive.open(member) as binary, db.cursor() as cur:
                table, cols, rows = stream(name, binary, supplement=supplement)
                if supplement is not None:
                    table = 'scada_stage'
                query = sql.SQL('COPY {} ({}) FROM STDIN').format(
                    sql.Identifier(table), sql.SQL(',').join(map(sql.Identifier, cols)))
                with cur.copy(query) as copy:
                    for row in rows:
                        copy.write_row(row)
                        total += 1
    return total


def backfill(
    db: psycopg.Connection, path: Path, expected: int, fields: dict[str, str],
) -> None:
    """Сопоставить все ключи архива и обновить только указанные столбцы."""
    columns = tuple(fields.values())
    names = sql.SQL(', ').join(map(sql.Identifier, columns))
    db.execute(sql.SQL("""
        CREATE TEMP TABLE scada_stage ON COMMIT DROP AS
        SELECT device_id, measured_at, {} FROM turbine_measurements WITH NO DATA
    """).format(names))
    db.execute('ALTER TABLE scada_stage ADD PRIMARY KEY (device_id, measured_at)')
    count = copy_archive(db, path, supplement=fields)
    if count != expected:
        raise ValueError((path.name, count, expected))
    assignments = sql.SQL(', ').join(
        sql.SQL('{0} = stage.{0}').format(sql.Identifier(name)) for name in columns
    )
    updated = db.execute(sql.SQL("""
        UPDATE turbine_measurements AS target SET {}
        FROM scada_stage AS stage
        WHERE target.device_id = stage.device_id
          AND target.measured_at = stage.measured_at
    """).format(assignments)).rowcount
    if updated != expected:
        raise ValueError((path.name, updated, expected))
    db.execute('DROP TABLE pg_temp.scada_stage')
