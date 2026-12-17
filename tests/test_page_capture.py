"""page_capture.py: лише loopback, синтетичні сторінки; живі сайти не перевіряються."""
import argparse, contextlib, io, json, os, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT / 'tools'))
import page_capture as pc
try:
    import playwright.sync_api, PIL  # noqa: F401
    HAVE_BROWSER = True
except ImportError:
    HAVE_BROWSER = False

PNG = None
def png():
    from PIL import Image
    b = io.BytesIO(); Image.frombytes('RGB', (64, 48), os.urandom(64 * 48 * 3)).save(b, format='PNG'); return b.getvalue()

PAGES = {
    '/record': '<h1>Record card</h1><p>ID 42</p><p>' + 'field ' * 60 + '</p><img src="/scan/1.png"><img src="/scan/missing.png"><img src="/logo.png">',
    '/zero': '<p>Sorry, nothing was found for your query</p>',
    '/challenge': '<p>Please confirm you are not a robot: captcha</p>',
    '/blank': '<div id="app"></div>',
    '/plain': '<h1>Some page</h1><p>' + 'words ' * 60 + '</p>',
}
SERVED = {'changing': 0, 'walled_once': 0}  # /changing віддає новий текст на кожен запит: повторний знімок було б видно

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if self.path == '/changing':
            SERVED['changing'] += 1
            body, ct, st = f"<html><body><h1>Some page</h1><p>visit {SERVED['changing']} {'words ' * 60}</p></body></html>".encode(), 'text/html; charset=utf-8', 200
        elif self.path == '/walled_once':
            SERVED['walled_once'] += 1  # перший запит — сторінка перевірки, далі — запис
            page = PAGES['/challenge'] if SERVED['walled_once'] == 1 else PAGES['/record']
            body, ct, st = ('<html><body>' + page + '</body></html>').encode(), 'text/html; charset=utf-8', 200
        elif self.path in PAGES:
            body, ct, st = ('<html><body>' + PAGES[self.path] + '</body></html>').encode(), 'text/html; charset=utf-8', 200
        elif self.path in ('/scan/1.png', '/logo.png'):
            body, ct, st = PNG, 'image/png', 200
        else:
            body, ct, st = b'<html>not found</html>', 'text/html', 404
        self.send_response(st); self.send_header('Content-Type', ct); self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)

class ClassifyAndRecordTests(unittest.TestCase):
    """Без браузера: класифікація, підтвердження й покажчик на папках, які тест створює сам."""

    def test_classify_needs_an_explicit_marker(self):
        long_text = 'words ' * 100
        self.assertEqual(pc.classify(200, long_text, {}), ('needs_review', 'none'))  # довжина не є ознакою
        self.assertEqual(pc.classify(200, '   ', {}), ('error', 'none'))
        self.assertEqual(pc.classify(200, long_text + ' ID 42', {}, {'expect': 'ID 42'}), ('captured', 'expect'))
        self.assertEqual(pc.classify(200, 'Nothing was found.', {}, {'zero_text': 'nothing was found'}), ('zero', 'zero_text'))
        self.assertEqual(pc.classify(200, long_text, {'zero': 'nothing was found'}), ('needs_review', 'none'))  # профіль лише з zero
        self.assertEqual(pc.classify(200, long_text + ' ID 7', {'success': r'ID\s*\d+'}), ('captured', 'profile'))

    def test_explicit_success_marker_wins_over_a_challenge_word(self):
        badge = ' protected by reCAPTCHA '  # напр. значок під формою на сторінці запису
        self.assertEqual(pc.classify(200, 'ID 42' + badge, {}, {'expect': 'ID 42'}), ('captured', 'expect'))
        self.assertEqual(pc.classify(200, 'ID 7' + badge, {'success': r'ID\s*\d+'}), ('captured', 'profile'))
        self.assertEqual(pc.classify(200, 'Please confirm you are not a robot: captcha', {}), ('challenge', 'none'))
        self.assertEqual(pc.classify(200, 'captcha ' + 'words ' * 50, {}, {'expect': 'ID 42'}), ('challenge', 'none'))  # ознаки немає
        # «нічого не знайдено» поруч зі словом перевірки не стає нулем
        self.assertEqual(pc.classify(200, 'Nothing was found.' + badge, {}, {'zero_text': 'nothing was found'}), ('challenge', 'none'))
        # HTTP 401/403/429 — перевірка навіть з ознакою на сторінці
        self.assertEqual(pc.classify(403, 'ID 42', {}, {'expect': 'ID 42'}), ('challenge', 'none'))

    def make_review_folder(self, root):
        folder = os.path.join(root, 'example.org', 'p1'); os.makedirs(folder)
        Path(os.path.join(folder, 'capture.json')).write_text(json.dumps({'url': 'https://example.org/p1', 'state': 'needs_review', 'marker': 'none', 'captured_utc': '2000-01-01T00:00:00Z'}))
        Path(folder, 'page.png').write_bytes(b'not a real png')
        Path(os.path.join(folder, 'page.txt')).write_text(
            'URL: https://example.org/p1\nState: needs_review\n' + '=' * 60 + '\nState: needs_review is page text, kept\n')
        pc.write_sums(folder)
        return folder

    def test_confirm_updates_the_page_txt_header_and_the_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self.make_review_folder(tmp)
            self.assertEqual(pc.main(['confirm', folder, '--as', 'zero', '--note', ' ']), 2)
            self.assertEqual(pc.main(['confirm', folder, '--as', 'zero', '--by', 'reviewer', '--note', 'site says nothing found']), 0)
            head, _, body = Path(os.path.join(folder, 'page.txt')).read_text().partition('=' * 60 + '\n')
            self.assertRegex(head, r'(?m)^State: zero \(needs_review confirmed by reviewer at .+: site says nothing found\)$')
            self.assertNotIn('State: needs_review', head)
            self.assertEqual(body, 'State: needs_review is page text, kept\n')  # текст сторінки не змінено
            sums = dict(l.split('  ')[::-1] for l in Path(os.path.join(folder, 'SHA256SUMS.txt')).read_text().splitlines())
            self.assertEqual(sums['page.txt'], pc.sha(os.path.join(folder, 'page.txt')))
            self.assertEqual(pc.main(['confirm', folder, '--as', 'captured', '--note', 'again']), 2)  # лише з needs_review
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                pc.main(['index', tmp])
            lines = out.getvalue().splitlines()
            self.assertEqual(lines[0], '| url | state | marker | confirmed_by | captured_utc | folder | files | sums |')
            self.assertIn('| https://example.org/p1 | zero | owner | reviewer | 2000-01-01T00:00:00Z |', lines[2])


@unittest.skipUnless(HAVE_BROWSER, 'Playwright and Pillow are optional (tools/requirements-downloads.txt)')
class PageCaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global PNG; PNG = png()
        cls.srv = ThreadingHTTPServer(('127.0.0.1', 0), H); threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f'http://127.0.0.1:{cls.srv.server_port}'
    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def run_targets(self, tmp, slugs, strikes=9):
        tg = os.path.join(tmp, 't.jsonl'); pr = os.path.join(tmp, 'p.json')
        Path(tg).write_text(''.join(json.dumps({'url': self.base + '/' + s, 'slug': s, 'kind': 'record'}) + '\n' for s in slugs))
        Path(pr).write_text(json.dumps({'127.0.0.1': {'success': r'ID\s*\d+', 'zero': 'nothing was found', 'image_src': '/scan/'}}))
        a = argparse.Namespace(targets=tg, out=os.path.join(tmp, 'web'), profiles=pr, pause='0,0', block_wait=0, max_strikes=strikes, cdp=None, settle=3)
        return pc.run_capture(a), os.path.join(tmp, 'web', '127.0.0.1')

    def test_states_and_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, root = self.run_targets(tmp, ['record', 'zero', 'challenge', 'blank'])
            self.assertEqual(rc, 0)
            st = {s: json.loads(Path(os.path.join(root, s, 'capture.json')).read_text())['state'] for s in ['record', 'zero', 'challenge', 'blank']}
            self.assertEqual(st, {'record': 'captured', 'zero': 'zero', 'challenge': 'challenge', 'blank': 'error'})
            rec = json.loads(Path(os.path.join(root, 'record', 'capture.json')).read_text())
            self.assertEqual([i['file'] for i in rec['images']], ['image-01.png', None])  # logo skipped, missing logged
            self.assertTrue(os.path.exists(os.path.join(root, 'record', 'page.png')))
            self.assertFalse(os.path.exists(os.path.join(root, 'challenge', 'page.png')))
            self.assertTrue(os.path.exists(os.path.join(root, 'challenge', 'challenge.png')))
            sums = Path(os.path.join(root, 'record', 'SHA256SUMS.txt')).read_text()
            for n in ('capture.json', 'page.png', 'page.txt', 'image-01.png'):
                self.assertIn(n, sums)

    def test_resume_skips_captured_and_strikes_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.run_targets(tmp, ['record'])
            rc, _ = self.run_targets(tmp, ['record', 'blank', 'challenge'], strikes=2)
            self.assertEqual(rc, 3)

    def run_plain(self, tmp, targets, strikes=9):
        """Без profiles.json: ознаки лише з expect/zero_text самих адрес."""
        tg = os.path.join(tmp, 't.jsonl')
        Path(tg).write_text(''.join(json.dumps(dict(t, url=self.base + '/' + t.get('path', t['slug']))) + '\n' for t in targets))
        a = argparse.Namespace(targets=tg, out=os.path.join(tmp, 'web'), profiles=None, pause='0,0', block_wait=0, max_strikes=strikes, cdp=None, settle=1)
        return pc.run_capture(a), os.path.join(tmp, 'web', '127.0.0.1')

    def test_without_profile_pages_are_not_filed_on_length(self):
        with tempfile.TemporaryDirectory() as tmp:
            # plain (без жодної заданої ознаки) стоїть просто перед blank (error): якби needs_review рахувався
            # невдачею, plain + blank дали б 2 поспіль і прогін зупинився б із кодом 3.
            rc, root = self.run_plain(tmp, [{'slug': 'record', 'expect': 'ID 42'}, {'slug': 'zero', 'zero_text': 'nothing was found'},
                                            {'slug': 'plain'}, {'slug': 'blank'}], strikes=2)
            self.assertEqual(rc, 0)  # needs_review без очікуваної ознаки не рахується як невдача
            meta = {s: json.loads(Path(os.path.join(root, s, 'capture.json')).read_text()) for s in ('record', 'plain', 'zero', 'blank')}
            self.assertEqual({s: (m['state'], m['marker']) for s, m in meta.items()},
                             {'record': ('captured', 'expect'), 'plain': ('needs_review', 'none'), 'zero': ('zero', 'zero_text'), 'blank': ('error', 'none')})
            self.assertTrue(os.path.exists(os.path.join(root, 'plain', 'page.png')))  # є що переглянути
            # Підтвердження власника: лише з needs_review, лише з приміткою; SHA256SUMS переписано.
            self.assertEqual(pc.main(['confirm', os.path.join(root, 'record'), '--as', 'captured', '--note', 'x']), 2)
            self.assertEqual(pc.main(['confirm', os.path.join(root, 'plain'), '--as', 'captured', '--note', ' ']), 2)
            self.assertEqual(pc.main(['confirm', os.path.join(root, 'plain'), '--as', 'captured', '--note', 'Record card with ID shown']), 0)
            m = json.loads(Path(os.path.join(root, 'plain', 'capture.json')).read_text())
            self.assertEqual((m['state'], m['marker'], m['confirmed_by']), ('captured', 'owner', 'owner'))
            sums = dict(l.split('  ')[::-1] for l in Path(os.path.join(root, 'plain', 'SHA256SUMS.txt')).read_text().splitlines())
            self.assertEqual(sums['capture.json'], pc.sha(os.path.join(root, 'plain', 'capture.json')))
            # Задана ознака expect, але її немає: needs_review рахується як невдача й зупиняє прогін.
            rc, _ = self.run_plain(tmp, [{'slug': 'p1', 'path': 'plain', 'expect': 'ID 99'}, {'slug': 'p2', 'path': 'plain', 'expect': 'ID 98'}], strikes=2)
            self.assertEqual(rc, 3)
            # Повторний запуск пропускає сторінку, яку підтвердив власник.
            rc, _ = self.run_plain(tmp, [{'slug': 'plain'}])
            self.assertTrue(json.loads(Path(os.path.join(root, 'plain', 'capture.json')).read_text()).get('confirmed_by'))

    def test_rerun_keeps_an_unconfirmed_needs_review_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.run_plain(tmp, [{'slug': 'changing'}])
            folder = os.path.join(tmp, 'web', '127.0.0.1', 'changing')
            before = {n: Path(os.path.join(folder, n)).read_bytes() for n in ('page.png', 'page.txt', 'capture.json', 'SHA256SUMS.txt')}
            self.assertEqual(json.loads(before['capture.json'])['state'], 'needs_review')
            served = SERVED['changing']
            rc, _ = self.run_plain(tmp, [{'slug': 'changing'}])
            self.assertEqual(rc, 0)
            self.assertEqual(SERVED['changing'], served)  # сторінку не відкривали вдруге
            self.assertEqual({n: Path(os.path.join(folder, n)).read_bytes() for n in before}, before)

    def test_capture_after_a_challenge_drops_the_stale_challenge_png(self):
        with tempfile.TemporaryDirectory() as tmp:
            SERVED['walled_once'] = 0
            rc, root = self.run_targets(tmp, ['walled_once'])
            folder = os.path.join(root, 'walled_once')
            self.assertEqual(json.loads(Path(os.path.join(folder, 'capture.json')).read_text())['state'], 'challenge')
            self.assertTrue(os.path.exists(os.path.join(folder, 'challenge.png')))
            self.assertIn('challenge.png', Path(os.path.join(folder, 'SHA256SUMS.txt')).read_text())
            rc, _ = self.run_targets(tmp, ['walled_once'])  # власник пройшов перевірку; сторінка відкривається
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(Path(os.path.join(folder, 'capture.json')).read_text())['state'], 'captured')
            self.assertFalse(os.path.exists(os.path.join(folder, 'challenge.png')))
            self.assertTrue(os.path.exists(os.path.join(folder, 'page.png')))
            sums = dict(l.split('  ')[::-1] for l in Path(os.path.join(folder, 'SHA256SUMS.txt')).read_text().splitlines())
            self.assertNotIn('challenge.png', sums)
            self.assertEqual(sums['page.png'], pc.sha(os.path.join(folder, 'page.png')))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                pc.main(['index', os.path.join(tmp, 'web')])
            row = [l for l in out.getvalue().splitlines() if 'walled_once' in l][0]
            self.assertIn('| captured |', row)
            self.assertIn('| page.png+page.txt | sha |', row)
            self.assertNotIn('challenge.png', row)

    def test_default_location_is_working_web(self):
        old_env, old_cwd = os.environ.pop('PAGE_CAPTURE_OUT', None), os.getcwd()
        try:
            self.assertIsNone(pc.parser().parse_args(['capture', 't.jsonl']).out)
            self.assertEqual(pc.out_root(None), os.path.join('working', 'web'))
            os.environ['PAGE_CAPTURE_OUT'] = 'elsewhere'
            self.assertEqual(pc.out_root(None), 'elsewhere')
            self.assertEqual(pc.out_root('given'), 'given')
            del os.environ['PAGE_CAPTURE_OUT']
            with tempfile.TemporaryDirectory() as tmp:
                os.chdir(tmp)
                Path('t.jsonl').write_text(json.dumps({'url': self.base + '/record', 'slug': 'record', 'expect': 'ID 42'}) + '\n')
                self.assertEqual(pc.main(['capture', 't.jsonl', '--pause', '0,0', '--settle', '1']), 0)
                self.assertTrue(os.path.exists(os.path.join(tmp, 'working', 'web', '127.0.0.1', 'record', 'page.png')))
                self.assertFalse(os.path.exists(os.path.join(tmp, 'originals')))  # в originals/ інструмент не пише
                os.chdir(old_cwd)
        finally:
            os.chdir(old_cwd)
            if old_env is not None:
                os.environ['PAGE_CAPTURE_OUT'] = old_env


if __name__ == '__main__':
    unittest.main()
