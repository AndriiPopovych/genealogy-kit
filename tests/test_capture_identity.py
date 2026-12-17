"""Повторні запити й контроль конкретного запису. Без мережі."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import page_capture as pc


class CaptureIdentityTests(unittest.TestCase):
    def test_specific_record_overrides_broad_success(self):
        profile = {'success': r'ID\s*\d+'}
        for value in ('ID 7', 'ID 420', 'ID 42A', 'XID 42'):
            with self.subTest(value=value):
                self.assertEqual(pc.classify(200, value, profile, {'expect': 'ID 42'}),
                                 ('needs_review', 'none'))
        self.assertEqual(pc.classify(200, '№ ID 42.', profile, {'expect': 'ID 42'}),
                         ('captured', 'expect'))
        self.assertEqual(pc.classify(200, 'captcha ID 7', profile, {'expect': 'ID 42'})[0],
                         'challenge')

    def test_cache_checks_address_expectation_and_file_bytes(self):
        with tempfile.TemporaryDirectory() as root:
            target = {'url': 'https://example.org/one', 'slug': 'card', 'expect': 'ID 42'}
            folder = Path(root) / 'example.org/card'
            folder.mkdir(parents=True)
            meta = dict(state='captured', key=pc.cache_key(target, {}))
            (folder / 'capture.json').write_text(json.dumps(meta))
            for name in ('page.txt', 'page.png'):
                (folder / name).write_bytes(b'example')
            pc.write_sums(folder)
            def resume(**edits):
                return pc.capture_one(None, None, dict(target, **edits), root, {}, False)
            self.assertTrue(resume()['skipped'])
            with self.assertRaises(ValueError):
                pc.capture_one(None, None, target, root, {}, True)
            for changes in ({'url': 'https://example.org/two'}, {'expect': 'ID 7'}):
                with self.assertRaises(ValueError):
                    resume(**changes)
            (folder / 'page.png').write_bytes(b'changed')
            with self.assertRaises(ValueError):
                resume()
            (folder / 'page.png').unlink()
            with self.assertRaises(ValueError):
                resume()

    def test_reject_unsafe_targets(self):
        with tempfile.TemporaryDirectory() as root:
            for slug in ('../x', '.', '/outside', 'a/b', ''):
                with self.assertRaises(ValueError):
                    pc.capture_one(None, None, dict(url='https://example.org', slug=slug),
                                   root, {}, False)
            for url in ('file:///tmp/data', 'https://user:pass@example.org', 'https://../file'):
                with self.assertRaises(ValueError):
                    pc.capture_one(None, None, dict(url=url, slug='card'), root, {}, False)

    def test_query_and_fragment_never_enter_address_metadata(self):
        self.assertEqual(pc.public_url('https://example.org/p?key=value#here'),
                         'https://example.org/p')

    def test_query_echo_and_zero_require_review(self):
        target = dict(expect='ID 42', zero_text='Nothing was found')
        text = 'Nothing was found for ID 42.'
        self.assertEqual(pc.classify(200, text, {}, target), ('needs_review', 'none'))
        self.assertEqual(pc.classify(200, text + ' captcha', {}, target), ('challenge', 'none'))

    def test_navigation_failure_does_not_reserve_slug(self):
        class Unreachable:
            def goto(self, *args, **kwargs):
                raise TimeoutError()
        with tempfile.TemporaryDirectory() as root:
            target = dict(url='https://example.org/card', slug='record')
            for _ in range(2):
                with self.assertRaises(TimeoutError):
                    pc.capture_one(Unreachable(), None, target, root, {}, False)
                self.assertFalse((Path(root) / 'example.org/record').exists())

    def test_blank_response_is_not_evidence_even_with_broad_patterns(self):
        for text in ('', '   ', '\n\t'):
            for profile in ({'success': '.*'}, {'zero': '^$'}, {'zero': r'^\s*$'}):
                with self.subTest(text=text, profile=profile):
                    self.assertEqual(pc.classify(200, text, profile), ('error', 'none'))
                    self.assertEqual(pc.classify(429, text, profile), ('challenge', 'none'))
