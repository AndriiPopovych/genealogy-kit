"""Перевірка чистої інсталяції й меж інтерактивного перегляду без мережі."""
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_release import build
from family_interactive import fan_data, find_detail, image_regions
import install_kit


class InstallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.base = Path(folder.name)
        # У розпакованому ZIP вихідні стартові шаблони вже перенесені до кореня.
        if not (ROOT / 'templates/starter/INTAKE.md').is_file():
            raise unittest.SkipTest("Перевірка пакувальника потребує вихідних шаблонів у репозиторії.")
        cls.info = build(ROOT, cls.base / "package")
        cls.data = (cls.base / "package.zip").read_bytes()

    def test_real_package_in_new_folder_and_no_overwrite(self):
        dest = self.base / "Родина Тест"
        sha = self.info["archive_sha256"]
        version = install_kit.unpack(self.data, sha, dest)
        self.assertEqual(version, (ROOT / "VERSION").read_text().strip())
        for entry in self.info["files"]:
            payload = (dest / entry["path"]).read_bytes()
            self.assertEqual(hashlib.sha256(payload).hexdigest(), entry["sha256"])
        self.assertTrue((dest / "templates/family_interactive.js").is_file())
        self.assertEqual(json.loads((dest / "data/people.json").read_text()), [])
        (dest / "INTAKE.md").write_text("Синтетичний запис")
        with self.assertRaises(FileExistsError):
            install_kit.unpack(self.data, sha, dest)
        self.assertEqual((dest / "INTAKE.md").read_text(), "Синтетичний запис")

    def test_online_mode_without_network(self):
        dest = self.base / "automatic"
        with patch.object(install_kit, 'download', side_effect=[
                self.info["archive_sha256"].encode() + b'\n', self.data]) as fetch, \
                patch.object(sys, 'argv', ['install_kit.py', str(dest)]), patch('sys.stdout', io.StringIO()):
            install_kit.main()
        self.assertEqual([call.args[0] for call in fetch.call_args_list],
                         ['genealogy-kit.zip.sha256', 'genealogy-kit.zip'])
        self.assertTrue((dest / "START_PROMPT.md").is_file())

    def test_checksums_and_paths_before_writing(self):
        dest = self.base / "unsafe"
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            install_kit.unpack(self.data, '0'*64, dest)
        for name in ('../outside', '/outside', 'C:/outside', '.codex/config.toml', 'extra', 'README.md'):
            with self.subTest(name=name), io.BytesIO() as out:
                with zipfile.ZipFile(io.BytesIO(self.data)) as src, zipfile.ZipFile(out, 'w') as dst:
                    for item in src.infolist():
                        if item.filename != name:
                            dst.writestr(item, src.read(item))
                    dst.writestr(name, b'changed')
                data = out.getvalue()
                with self.assertRaises(ValueError):
                    install_kit.unpack(data, hashlib.sha256(data).hexdigest(), dest)
                self.assertFalse(dest.exists())
        self.assertFalse((self.base / 'outside').exists())


class InteractiveTests(unittest.TestCase):
    def test_region_must_be_finite_ordered_and_on_this_scan(self):
        for box in [[0, 1, 1, 1], [0, 0, 0, 1], [1, 0, 0, 1], [0, 0, 1.1, 1],
                    [0, 0, float('nan'), 1], [False, 0, 1, 1], [1, 0, 1]]:
            with self.subTest(box=box), self.assertRaises(ValueError):
                image_regions(dict(claim_ids=['C1'], regions=[dict(claim_id='C1', box=box)]), None, None)
        with self.assertRaisesRegex(ValueError, 'кадрі'):
            image_regions(dict(claim_ids=['C2'], regions=[dict(claim_id='C1', box=[0,0,1,1])]), None, None)

    def test_exact_crop_one_location_only(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest('Потрібна Pillow')
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / 'record.png'
            detail = Path(tmp) / 'detail.png'
            im = Image.new('RGB', (100, 80), 'white')
            im.putpixel((13, 24), (11, 32, 45))
            im.save(page)
            part = im.crop((10, 20, 30, 40))
            part.save(detail)
            box = [.1, .25, .3, .5]
            self.assertEqual(find_detail(page, detail), box)
            self.assertEqual(image_regions(dict(claim_ids=['C1']), page, detail), [('C1', box)])
            self.assertEqual(image_regions(dict(claim_ids=['C1', 'C2']), page, detail), [])
            im.paste(part, (60, 20))
            im.save(page)
            self.assertIsNone(find_detail(page, detail))
            im = Image.new('RGB', (100, 80), 'white')
            im.save(page)
            self.assertIsNone(find_detail(page, detail))

    def test_only_named_alternatives_and_evidence(self):
        path = ROOT / 'examples/synthetic'
        plan = json.loads((path / 'edition/evidence.json').read_text())
        idx = {k: {r['id']:r for r in json.loads((path / 'data' / (n+'.json')).read_text())}
               for k,n in [('C','claims'), ('P','people'), ('L','links')]}
        from build_family_pdf import STATUS, LEVELS, NATURES
        def view():
            return fan_data(plan, idx, [idx['L']['L1']], STATUS, LEVELS, NATURES)
        fan = view()
        self.assertEqual(set(fan['people']), {'P1','P2','P4'})
        self.assertEqual(fan['edges'][0]['alternatives'], [dict(parent='P4', claims=['C3'])])
        plan['hypotheses'][0]['alternatives'][0]['claim_ids'] = ['C2']
        with self.assertRaisesRegex(ValueError, 'Альтернатива'):
            view()
        del plan['hypotheses'][0]['alternatives']
        self.assertNotIn('P4', view()['people'])

    def test_published_demo(self):
        path = ROOT / 'examples/synthetic/exports/family-report/materials.html'
        text = path.read_text()
        payload = json.loads(text.split('id="fan-data">')[1].split('</script>')[0])
        self.assertEqual(len(payload['edges']), 6)
        self.assertEqual(len(payload['claims']['C7']['marks']), 2)
        for claim in payload['claims'].values():
            for mark in claim['marks']:
                self.assertEqual(text.count('id="'+mark+'"'), 1)
                self.assertIn('href="#'+mark+'"', text)
        self.assertNotIn('<script src=', text)
