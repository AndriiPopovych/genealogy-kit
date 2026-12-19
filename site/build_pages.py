#!/usr/bin/env python3
"""Збирає файли для gh-pages у новій папці. Додавання до Git і публікація окремі."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

SITE = Path(__file__).resolve().parent
ROOT = SITE.parent
sys.path.insert(0, str(ROOT / 'tools'))
from build_release import build
from install_kit import unpack


def stage(dest):
    dest = Path(dest).resolve()
    if dest.exists():
        raise FileExistsError('Вкажіть нову папку.')
    with TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        info = build(ROOT, tmp / 'genealogy-kit')
        archive = tmp / 'genealogy-kit.zip'
        # Перевірка публічного інсталятора без мережі на щойно зібраному ZIP.
        kit = tmp / 'installed'
        unpack(archive.read_bytes(), info['archive_sha256'], kit)
        report = kit / 'examples/synthetic/exports/family-report'
        manifest = json.loads((report / 'manifest.json').read_text(encoding='utf-8'))
        for item in manifest['files'] + manifest['input_files']:
            path = kit / 'examples/synthetic' / item['path']
            if hashlib.sha256(path.read_bytes()).hexdigest() != item['sha256']:
                raise ValueError('Застарілий приклад. Звірте ' + item['path'])
        dest.mkdir(parents=True)
        for name in ('index.html', 'icon.svg', 'styles.css', 'app.js', 'feedback/index.html', 'install/index.html'):
            (dest / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(SITE / name, dest / name)
        (dest / '.nojekyll').touch()
        (dest / 'CNAME').write_text('rodovid.popovych.dev', encoding='ascii')
        shutil.copyfile(ROOT / '.gitattributes', dest / '.gitattributes')
        for src in (archive, kit / 'tools/install_kit.py'):
            shutil.copyfile(src, dest / src.name)
            sha = hashlib.sha256(src.read_bytes()).hexdigest()
            (dest / (src.name + '.sha256')).write_text(sha + '\n', encoding='ascii')
        (dest / 'demo').mkdir()
        for name in ('index.html', 'materials.html', 'tree.pdf', 'report.pdf'):
            shutil.copyfile(report / name, dest / 'demo' / name)
        shutil.copyfile(report / 'report.pdf', dest / 'report.pdf')
        if (report / 'media').is_dir():
            shutil.copytree(report / 'media', dest / 'demo' / 'media')
        for folder in (dest, dest / 'demo'):
            shutil.copytree(report / 'sources', folder / 'sources')
        print(info['version'], info['archive_sha256'], dest)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dest', type=Path, help='Нова папка сайту')
    stage(parser.parse_args().dest)
