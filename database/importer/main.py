"""Entry point for local, repeatable database setup."""
import argparse
import hashlib
import secrets
from pathlib import Path

import psycopg
from psycopg import sql

from .files import ROOT, fetch, selected, valid
from .load import backfill, load, mapping


def migrate(db):
    db.execute('CREATE TABLE IF NOT EXISTS migrations (name text PRIMARY KEY, sha256 text)')
    for file in sorted((ROOT / 'database/migrations').glob('*.sql')):
        digest = hashlib.sha256(file.read_bytes()).hexdigest()
        row = db.execute('SELECT sha256 FROM migrations WHERE name=%s', (file.name,)).fetchone()
        if row:
            if row[0] != digest:
                raise ValueError(f'Создайте новую миграцию вместо изменения {file.name}')
            continue
        db.execute(file.read_text())
        db.execute('INSERT INTO migrations VALUES (%s,%s)', (file.name, digest))
        print('SQL', file.name)


def import_file(db: psycopg.Connection, path: Path, checksum: str) -> None:
    """Загрузить проверенный файл или дополнить архив прежней версии."""
    existing = db.execute(
        'SELECT checksum FROM imports WHERE source_file = %s', (path.name,),
    ).fetchone()
    if existing and existing[0] != checksum:
        raise ValueError(f'Контрольная сумма импорта изменилась: {path.name}')
    if not existing:
        print('COPY', path.name, flush=True)
        count = load(db, path)
        db.execute(
            'INSERT INTO imports(source_file, checksum, row_count) VALUES (%s, %s, %s)',
            (path.name, checksum, count),
        )
    if not path.name.startswith('Kelmarsh_SCADA_'):
        return
    expected = 6 * 52560
    pending = []
    fields = {}
    for group in ('equipment', 'potential'):
        table = sql.Identifier(group + '_imports')
        query = sql.SQL('SELECT 1 FROM {} WHERE source_file = %s').format(table)
        if not db.execute(query, (path.name,)).fetchone():
            pending.append(table)
            fields.update(mapping('turbine_' + group))
    if existing and pending:
        print('BACKFILL', path.name, len(fields), flush=True)
        backfill(db, path, expected, fields)
    for table in pending:
        db.execute(sql.SQL(
            'INSERT INTO {} (source_file, measurement_count) VALUES (%s, %s)'
        ).format(table), (path.name, expected))


def check(db, files):
    for path, meta in files:
        item = db.execute('SELECT checksum,row_count FROM imports WHERE source_file=%s',
                          (path.name,)).fetchone()
        if not item or item[0] != meta['md5'] or not item[1]:
            raise ValueError(f'Нет проверенной загрузки {path.name}')
    for table in ('signals','turbines','turbine_measurements','events',
                  'meter_measurements','pmu_measurements'):
        count = db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
        print(table, count)
        if table in ('signals','turbines') and count != {'signals':60,'turbines':6}[table]:
            raise ValueError(table)
        if table == 'meter_measurements' and not count:
            raise ValueError(table)
        if table == 'pmu_measurements' and len(files) > 4 and not count:
            raise ValueError(table)
    for path, _ in files:
        if 'SCADA' in path.name:
            year = int(path.name.split('_')[2])
            marker = db.execute(
                'SELECT e.measurement_count, p.measurement_count FROM equipment_imports e '
                'JOIN potential_imports p USING (source_file) WHERE source_file = %s',
                (path.name,),
            ).fetchone()
            if marker != (6 * 52560, 6 * 52560):
                raise ValueError(f'Выполните импорт сигналов оборудования: {path.name}')
            counts = db.execute("""SELECT count(*),count(power_kw),count(generator_rpm),
                count(pitch_a_deg),count(oil_pump_bar),count(theoretical_kwh),
                count(potential_kw),count(learned_pc_kw),count(reference_kw),
                count(primary_reference_kw),count(secondary_reference_kw),
                count(performance_potential_kw) FROM turbine_measurements
                WHERE extract(year FROM measured_at)=%s GROUP BY device_id""", (year,)).fetchall()
            if len(counts) != 6 or any(n != 52560 or not all(present) for n, *present in counts):
                raise ValueError((year, counts))
            n = db.execute('SELECT count(*) FROM events WHERE source_file ~ %s',
                           (f'^Status_Kelmarsh_[1-6]_{year}-01-01_',)).fetchone()[0]
            if n != {2018:69963, 2021:65328, 2022:69850}[year]:
                raise ValueError((year, n))


def connect():
    env = ROOT / '.env'
    cfg = dict(line.split('=', 1) for line in env.read_text().splitlines() if '=' in line)
    return psycopg.connect(host='127.0.0.1', port=cfg['DB_PORT'], user=cfg['POSTGRES_USER'],
                         dbname=cfg['POSTGRES_DB'], password=cfg['POSTGRES_PASSWORD'])


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['env','download','migrate','import','validate'])
    parser.add_argument('--profile', choices=['base','full'], default='base')
    args = parser.parse_args()
    env = ROOT / '.env'
    if args.action == 'env':
        if not env.exists():
            with env.open('x') as out:
                env.chmod(0o600)
                out.write((ROOT / '.env.example').read_text().replace('replace_me', secrets.token_hex(18)))
        return
    files = selected(args.profile)
    if args.action == 'download':
        for path, meta in files:
            fetch(path, meta)
        return
    if args.action == 'import':
        for path, meta in files:
            if not valid(path, meta):
                raise ValueError(f'Выполните make download для {path.name}')
    with connect() as db:
        db.execute("SET TIME ZONE 'UTC'")
        db.execute('SELECT pg_advisory_xact_lock(4457)')
        if args.action == 'migrate':
            migrate(db)
            return
        if args.action == 'import':
            for path, meta in files:
                import_file(db, path, meta['md5'])
        check(db, files)


if __name__ == '__main__':
    run()
