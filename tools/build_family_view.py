#!/usr/bin/env python3
"""Локальна HTML-копія всього реєстру для власника. Містить приватні дані."""
import argparse
import base64
import io
import json
import re
import tempfile
from datetime import date
from pathlib import Path

from build_family_pdf import digest, local_file
from research_metrics import load
from validate_registry import FILES, sha

TEMPLATES = Path(__file__).resolve().parents[1] / 'templates'
TABLES = {'P': 'people', 'L': 'links', 'C': 'claims', 'S': 'sources'}
MIB = 1024 ** 2


def text(value):
    if not isinstance(value, str):
        raise ValueError('Очікується текстове поле реєстру.')
    # Якщо в локаторі чи цитаті помітно шлях або URL, приховуємо все поле.
    if re.search(r'(?i)\b(?:[a-z][a-z0-9+.-]*://|www\.|mailto:|file:)|(?<![\w.<])(?:[a-z]:[\\/]|\\\\|/[^\s*]|~[/\\])', value):
        return '[Поле з адресою або шляхом приховано]'
    return value


def fields(record, names):
    return {k: text(record[k]) for k in names.split() if record.get(k) is not None}


def birth_year(claim):
    # У спільному записі датою легко помилково наділити батьків.
    event = claim.get('event_date')
    if (claim.get('event_type') != 'birth' or claim['statement_kind'] != 'source_statement'
            or len(claim['subject_person_ids']) != 1 or not isinstance(event, dict)
            or event.get('precision') != 'exact'):
        return None
    value = str(event.get('normalized'))
    if re.fullmatch(r'(?!0000)[0-9]{4}', value):
        return value
    if re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
        try:
            date.fromisoformat(value)
        except ValueError:
            return None
        return value[:4]
    return None


def model(rows, root_id, demo):
    # Явний перелік полів також для вкладених об’єктів. Журнали, нотатки й файли не копіюємо.
    people = [fields(p, 'id display_name') for p in rows['people'] if not p.get('merged_into')]
    active = {p['id'] for p in people}
    if root_id not in active:
        raise ValueError('Початкова особа відсутня або об’єднана.')
    links = []
    for link in rows['links']:
        if not active.issuperset(link['person_ids']):
            raise ValueError('Перевірте зв’язок з об’єднаною карткою: ' + link['id'])
        entry = fields(link, 'id kind status relationship_nature basis next_discriminating_check revisit_if alternative_search_scope')
        for key in ('conflicts', 'alternatives'):
            entries = link.get(key) or []
            entry[key] = [text(v) if isinstance(v, str) else 'Див. докладний запис у реєстрі.'
                          for v in (entries if isinstance(entries, list) else [entries])]
        for key in ('identity_confidence', 'relationship_confidence'):
            entry[key] = fields(link[key], 'level reason')
        links.append(dict(entry, person_ids=link['person_ids'], claim_ids=link['claim_ids'],
                          roles=fields(link['roles'], 'parent child target')))
    claims = []
    for claim in rows['claims']:
        entry = fields(claim, 'id source_id statement_kind normalized_statement text_as_written locator')
        entry['subject_person_ids'] = [p for p in claim['subject_person_ids'] if p in active]
        entry['reading_confidence'] = fields(claim['reading_confidence'], 'level reason')
        year = birth_year(claim)
        if year and entry['subject_person_ids']:
            entry['year'] = year
        claims.append(entry)
    sources = [dict(fields(s, 'id kind title locator'), images=[]) for s in rows['sources']]
    return dict(root=root_id, demo=demo, people=people, links=links, claims=claims, sources=sources)


def raster(data):
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise ValueError('Для --image встановіть Pillow з tools/requirements-downloads.txt.') from exc
    output = io.BytesIO()
    try:
        with Image.open(io.BytesIO(data), formats=('JPEG', 'PNG')) as image:
            if image.width * image.height > 24_000_000 or getattr(image, 'is_animated', False):
                raise ValueError('Дозволено один кадр до 24 Мп.')
            image.thumbnail((2400, 2400))
            frame = ImageOps.exif_transpose(image).convert('RGBA')
            # Новий растр не успадковує EXIF, текстові блоки, профіль чи коментарі.
            clean = Image.new('RGB', frame.size, 'white')
            clean.paste(frame, mask=frame.getchannel('A'))
            clean.save(output, 'JPEG', quality=90)
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError('Потрібне коректне зображення JPEG або PNG до 24 Мп.') from exc
    return output.getvalue()


def include_images(root, sources, view, images, inputs):
    originals = {s['id']: s.get('files', []) for s in sources}
    displayed = {s['id']: s['images'] for s in view['sources']}
    total = 0
    for spec in images:
        sid, _, name = spec.partition('=')
        matches = [f for f in originals.get(sid, []) if f['path'] == name]
        if len(matches) != 1 or ':' in name or '\\' in name:
            raise ValueError('Вкажіть --image ID=шлях до одного зареєстрованого файла цього джерела.')
        path = local_file(root, name)
        if path.stat().st_size > 16 * MIB:
            raise ValueError('Ліміт одного вхідного файла 16 МіБ.')
        raw = path.read_bytes()
        inputs[path] = digest(raw)
        if inputs[path] != matches[0]['sha256'].lower():
            raise ValueError('Хеш зображення не збігається з реєстром.')
        image = raster(raw)
        total += len(image)
        if total > 32 * MIB:
            raise ValueError('Сумарний розмір вбудованих JPEG перевищує 32 МіБ.')
        displayed[sid].append('data:image/jpeg;base64,' + base64.b64encode(image).decode('ascii'))


def render(view):
    def template(ext):
        return (TEMPLATES / ('family_view.' + ext)).read_text(encoding='utf-8')

    page = template('html')
    for marker, value in [('/*CSS*/', template('css')), ('/*JS*/', template('js'))]:
        if page.count(marker) != 1:
            raise ValueError('Перевірте маркер шаблону ' + marker)
        page = page.replace(marker, value)
    if page.count('/*DATA*/') != 1:
        raise ValueError('Перевірте маркер даних шаблону.')
    payload = json.dumps(view, ensure_ascii=False, separators=(',', ':')).replace('<', r'\u003c')
    return page.replace('/*DATA*/', payload).encode()


def build(root, root_id, output, *, owner, demo=False, images=()):
    if owner is not True:
        raise ValueError('Перегляд доступний лише власнику з --owner.')
    root = Path(root).resolve()
    exports = root / 'exports'
    dest = exports / output
    if (not re.fullmatch(r'[\w-][\w.-]*', output) or exports.is_symlink() or
            dest.is_symlink() or dest.exists()):
        raise ValueError('Потрібна нова папка в exports. У --output вкажіть тільки назву.')
    paths = [local_file(root, 'data/' + name) for name in ('format.json', *FILES.values())]
    inputs = {path: sha(path) for path in paths}
    rows = load(root)
    refs = []
    for kind, name in TABLES.items():
        for row in rows[name]:
            if text(row['id']) != row['id']:
                raise ValueError('ID не може містити адресу або шлях.')
            canonical = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
            refs.append(dict(type=kind, id=row['id'], sha256=digest(canonical.encode())))
    view = model(rows, root_id, demo)
    include_images(root, rows['sources'], view, images, inputs)
    page = render(view)
    if any(sha(path) != before for path, before in inputs.items()):
        raise ValueError('Під час побудови змінилися дані. Повторіть зі сталим зрізом.')
    manifest = dict(snapshot_at=date.today().isoformat(), topic='Перегляд родини від ' + root_id,
                    audience='owner', privacy_revision='owner-local', record_refs=refs,
                    input_files=[dict(path=p.relative_to(root).as_posix(), sha256=h) for p, h in inputs.items()],
                    files=[dict(path=f'exports/{output}/index.html', sha256=digest(page))],
                    local_status='draft', deployed_status='not_deployed')
    exports.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=exports) as tmp:
        staging = Path(tmp)
        (staging / 'index.html').write_bytes(page)
        (staging / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        staging.rename(dest)
    return dest / 'index.html'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('directory', type=Path, help='Корінь дослідження')
    parser.add_argument('--root', required=True, help='ID початкової особи')
    parser.add_argument('--output', required=True, help='Назва нової папки в exports')
    parser.add_argument('--owner', required=True, action='store_true', help='Підтверджую приватний перегляд власником')
    parser.add_argument('--demo', action='store_true', help='Позначити вигаданий приклад. Дані не знеособлює.')
    parser.add_argument('--image', action='append', default=[], metavar='ID=шлях', help='Додати кадр конкретного джерела')
    args = parser.parse_args()
    try:
        print(build(args.directory, args.root, args.output, owner=args.owner, demo=args.demo, images=args.image))
    except (ValueError, OSError, TypeError, KeyError) as error:
        parser.exit(1, str(error) + '\n')
