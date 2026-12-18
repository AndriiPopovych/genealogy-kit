"""Перевірки локальної копії на синтетичному реєстрі."""
import base64
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from affected_records import affected
from build_family_view import build


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def payload(page):
    return json.loads(re.search(r'<script\b[^>]*application/json[^>]*>(.*?)</script>', page, re.S)[1])


class FamilyViewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        for name in ('data', 'state', 'originals', 'transcripts'):
            shutil.copytree(ROOT / 'examples/synthetic' / name, self.root / name)
        self.exports = self.root / 'exports'

    def update(self, name, index, **changes):
        path = self.root / 'data' / (name + '.json')
        rows = read(path)
        rows[index].update(changes)
        path.write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8')

    def test_explicit_owner_even_for_demo_and_no_optional_dependencies(self):
        cmd = [sys.executable, '-S', str(ROOT / 'tools/build_family_view.py'), str(self.root),
               '--root', 'P1', '--output', 'demo', '--demo']
        self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
        self.assertFalse(self.exports.exists())
        subprocess.run(cmd + ['--owner'], capture_output=True, check=True)
        data = payload((self.exports / 'demo/index.html').read_text(encoding='utf-8'))
        self.assertTrue(data['demo'])
        link = read(self.root / 'data/links.json')[0]
        self.assertEqual(data['links'][0]['conflicts'], link['conflicts'])
        self.assertEqual(data['links'][0]['alternative_search_scope'], link['alternative_search_scope'])
        self.assertEqual(data['root'], 'P1')
        self.assertEqual([l['status'] for l in data['links']], ['accepted_working', 'candidate'])
        self.assertTrue(all(not s['images'] for s in data['sources']))
        self.assertIn('inference', {c['statement_kind'] for c in data['claims']})

    def test_no_script_breakout_or_unlisted_fields(self):
        hostile = '</script><script>throw 123</script>/*CSS*/'
        self.update('people', 0, display_name=hostile, notes='OMIT_NOTES', extensions={'x': 'OMIT_EXTRA'})
        self.update('claims', 0, reading_confidence={'level': 'high', 'reason': 'ок', 'note': 'OMIT_NOTE'})
        self.update('sources', 0, provenance='OMIT_ORIGIN', url='https://example.invalid/OMIT_QUERY',
                    locator='/private/OMIT_PATH')
        page = build(self.root, 'P1', 'proof', owner=True).read_text(encoding='utf-8')
        self.assertNotIn('OMIT_', page)
        self.assertNotIn(hostile, page)
        data = payload(page)
        self.assertEqual(data['people'][0], dict(id='P1', display_name=hostile))
        self.assertFalse(data['demo'])
        self.assertEqual(data['claims'][0]['reading_confidence'], dict(level='high', reason='ок'))

    def test_only_exact_single_subject_birth_has_a_year(self):
        exact = dict(normalized='1812-09-10', precision='exact')
        for i in range(7):
            self.update('claims', i, event_type='birth', event_date=exact)
        self.update('claims', 2, subject_person_ids=['P1'], event_date=dict(exact, normalized='1812-02-31'))
        self.update('claims', 3, subject_person_ids=['P1'])
        self.update('claims', 4, subject_person_ids=['P1'], event_type='marriage')
        self.update('claims', 5, subject_person_ids=['P1'], event_date=dict(exact, precision='range'))
        page = build(self.root, 'P1', 'years', owner=True).read_text(encoding='utf-8')
        self.assertEqual([(c['id'], c['year']) for c in payload(page)['claims'] if 'year' in c], [('C4', '1812')])

    def test_manifest_tracks_the_snapshot_and_preserves_existing_copy(self):
        path = build(self.root, 'P1', 'view', owner=True)
        manifest = read(path.with_name('manifest.json'))
        self.assertEqual(manifest['audience'], 'owner')
        self.assertEqual(manifest['deployed_status'], 'not_deployed')
        self.assertEqual({r['type'] for r in manifest['record_refs']}, set('PLCS'))
        self.assertEqual(manifest['files'], [dict(path='exports/view/index.html',
                                                  sha256=hashlib.sha256(path.read_bytes()).hexdigest())])
        self.assertFalse(affected(self.root, ['P:P1'])['editions'][0]['changed_records'])
        self.update('people', 0, display_name='Інший підпис')
        self.assertEqual(affected(self.root, ['P:P1'])['editions'][0]['changed_records'], ['P:P1'])
        for name in ('view', '../other', '.', '..', 'nested/name'):
            with self.assertRaises(ValueError):
                build(self.root, 'P1', name, owner=True)
        self.assertNotEqual(payload(path.read_text(encoding='utf-8'))['people'][0]['display_name'], 'Інший підпис')

    def test_dangling_and_merged_people_are_not_silently_reassigned(self):
        self.update('people', 2, merged_into={'type': 'P', 'id': 'P4'})
        page = build(self.root, 'P1', 'active', owner=True).read_text(encoding='utf-8')
        data = payload(page)
        self.assertNotIn('P3', {p['id'] for p in data['people']})
        self.assertEqual(data['claims'][1]['subject_person_ids'], ['P1', 'P2'])
        for pid in ('missing', 'P3'):
            with self.assertRaises(ValueError):
                build(self.root, pid, 'bad', owner=True)
        self.update('people', 1, merged_into='P4')
        with self.assertRaisesRegex(ValueError, 'L1'):
            build(self.root, 'P1', 'inactive', owner=True)
        self.update('links', 0, claim_ids=['missing'])
        with self.assertRaisesRegex(ValueError, 'структурні'):
            build(self.root, 'P1', 'broken', owner=True)

    def test_image_must_belong_to_source_and_match_hash(self):
        for spec in ('S1=originals/act-a.png', 'S2=../act-a.png', 'S1=https://example.invalid/act.png'):
            with self.assertRaises(ValueError):
                build(self.root, 'P1', 'bad', owner=True, images=[spec])
        file = self.root / 'originals/act-a.png'
        raw = file.read_bytes()
        file.write_bytes(b'x' + raw[1:])
        with self.assertRaisesRegex(ValueError, 'Хеш'):
            build(self.root, 'P1', 'bad', owner=True, images=['S2=originals/act-a.png'])
        self.assertFalse(self.exports.exists())

    def test_symlinks_in_input_and_output_are_refused(self):
        file = self.root / 'originals/act-a.png'
        copy = file.rename(file.with_name('other.png'))
        try:
            file.symlink_to(copy)
            self.exports.symlink_to(self.root / 'state', target_is_directory=True)
        except OSError:
            self.skipTest('Немає підтримки символічних посилань')
        with self.assertRaises(ValueError):
            build(self.root, 'P1', 'unsafe', owner=True)
        self.exports.unlink()
        with self.assertRaises(ValueError):
            build(self.root, 'P1', 'unsafe', owner=True, images=['S2=originals/act-a.png'])

    @unittest.skipUnless(importlib.util.find_spec('PIL'), 'Для сканів потрібен Pillow')
    def test_embeds_only_selected_pixels_and_tracks_original(self):
        from PIL import Image, PngImagePlugin
        file = self.root / 'originals/act-a.png'
        meta = PngImagePlugin.PngInfo()
        meta.add_text('Comment', 'OMIT_METADATA')
        Image.new('RGB', (2500, 500), 'blue').save(file, pnginfo=meta)
        files = read(self.root / 'data/sources.json')[1]['files']
        original = hashlib.sha256(file.read_bytes()).hexdigest()
        files[1].update(sha256=original, bytes=file.stat().st_size)
        self.update('sources', 1, files=files)
        page = build(self.root, 'P1', 'scan', owner=True, images=['S2=originals/act-a.png'])
        sources = payload(page.read_text(encoding='utf-8'))['sources']
        self.assertEqual([s['id'] for s in sources if s['images']], ['S2'])
        raw = base64.b64decode(sources[1]['images'][0].split(',', 1)[1], validate=True)
        self.assertNotIn(b'OMIT_METADATA', raw)
        with Image.open(io.BytesIO(raw)) as frame:
            self.assertEqual((frame.format, frame.size), ('JPEG', (2400, 480)))
        self.assertEqual(hashlib.sha256(file.read_bytes()).hexdigest(), original)
        self.assertIn(dict(path='originals/act-a.png', sha256=original),
                      read(page.with_name('manifest.json'))['input_files'])
