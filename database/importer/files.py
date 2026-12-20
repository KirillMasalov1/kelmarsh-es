"""Fetch the pinned Kelmarsh release and check local files."""
import hashlib
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
ARCHIVES = ROOT / 'data/archives'


def selected(profile):
    files = yaml.safe_load((ROOT / 'data/manifest.yaml').read_text())
    return sorted(((ARCHIVES / name, meta) for name, meta in files.items()
                   if profile == 'full' or meta['group'] == 'base'),
                  key=lambda pair: pair[0].suffix)


def valid(path, meta):
    if not path.exists() or path.stat().st_size != meta['size']:
        return False
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'md5').hexdigest() == meta['md5']


def fetch(path, meta):
    path.parent.mkdir(parents=True, exist_ok=True)
    if valid(path, meta):
        print('OK', path.name)
        return
    if path.exists():
        raise ValueError(f'Проверьте повреждённый файл {path}')
    part = path.with_suffix(path.suffix + '.part')
    url = meta['url']
    for link in (url.replace('/api/', '/').removesuffix('/content') + '?download=1', url):
        if valid(part, meta):
            break
        if part.exists() and part.stat().st_size >= meta['size']:
            part.unlink()
        print('Загрузка', path.name, flush=True)
        result = subprocess.run(['curl', '-fLSs', '--retry', '3', '--connect-timeout',
                                 '30', '-C', '-', '-o', str(part), link])
        if result.returncode == 33 and part.exists():
            part.unlink()
    if not valid(part, meta):
        raise ValueError(f'Повторите make download или положите оригинал в {path}')
    part.replace(path)
