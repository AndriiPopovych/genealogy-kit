"""Реальні підрахунки й локальні PDF на синтетичних даних; без мережі."""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from research_metrics import ancestry, coverage, load, metrics, union_size
from build_family_pdf import KIT_FEEDBACK_URL, KIT_URL, NATURES, build, local_file, tree_panels, web_url
from validate_registry import ALIASES, FILES, Validator
from affected_records import affected


class MetricsTests(unittest.TestCase):
    def setUp(self):
        self.rows = load(ROOT / 'examples/synthetic')

    def test_working_bridge_and_candidate_are_not_supported_ancestors(self):
        rows = self.rows
        # Для перевірки одного переходу зберігаємо початкову групу з п’яти осіб.
        rows['people'] = rows['people'][:5]
        rows['links'] = rows['links'][:2]
        rows['links'][0]['relationship_nature'] = 'biological'
        result = metrics(*(rows[k] for k in ('people', 'links', 'sources', 'searches')), 'P1')
        self.assertEqual(result['people_cards'], 5)
        self.assertEqual(result['ancestors_including_working'], 1)
        self.assertEqual(result['ancestors_supported_only'], 0)
        self.assertEqual(result['ancestry']['depth_including_working'], 1)
        link = copy.deepcopy(rows['links'][0])
        link.update(id='L3', status='supported', person_ids=['P2', 'P3'], roles={'child': 'P2', 'parent': 'P3'})
        tree = ancestry(rows['people'], rows['links'] + [link], 'P1')
        self.assertEqual(tree['working_only_ancestor_ids'], ['P2', 'P3'])
        self.assertEqual(tree['depth_supported_only'], 0)
        self.assertEqual(tree['depth_including_working'], 2)

    def test_shared_ancestor_not_counted_twice_and_cycle_rejected(self):
        def edge(i, child, parent):
            return {'id': i, 'kind': 'parent_child', 'status': 'supported', 'relationship_nature': 'biological',
                    'roles': {'child': child, 'parent': parent}}
        links = [edge('a', 'P1', 'P2'), edge('b', 'P1', 'P3'), edge('c', 'P2', 'P4'), edge('d', 'P3', 'P4')]
        tree = ancestry(self.rows['people'], links, 'P1')
        self.assertEqual(tree['ancestor_ids'], ['P2', 'P3', 'P4'])
        with self.assertRaisesRegex(ValueError, 'Цикл'):
            ancestry(self.rows['people'], links + [edge('e', 'P4', 'P1')], 'P1')
        self.rows['people'][1]['merged_into'] = 'P3'
        with self.assertRaisesRegex(ValueError, 'неактивну'):
            ancestry(self.rows['people'], links, 'P1')

    def test_nature_controls_entire_older_line_without_hiding_context(self):
        bridge = self.rows['links'][0]
        older = dict(bridge, id='L3', status='supported', relationship_nature='biological',
                     person_ids=['P2', 'P3'], roles={'child': 'P2', 'parent': 'P3'})
        for nature in (*NATURES, None):
            with self.subTest(nature=nature):
                if nature is None:
                    bridge.pop('relationship_nature', None)
                else:
                    bridge['relationship_nature'] = nature
                tree = ancestry(self.rows['people'], [bridge, older], 'P1')
                family = nature in {'biological', 'adoptive'}
                self.assertEqual(tree['ancestor_ids'], ['P2', 'P3'] if family else [])
                self.assertEqual(tree['working_only_ancestor_ids'], tree['ancestor_ids'])
                self.assertEqual(tree['depth_including_working'], 2 if family else 0)
                self.assertEqual(tree['supported_ancestor_ids'], [])
                self.assertEqual(tree['depth_supported_only'], 0)
                self.assertEqual(tree['biological_ancestor_ids'], ['P2', 'P3'] if nature == 'biological' else [])
                self.assertEqual(tree['adoptive_only_ancestor_ids'], ['P2', 'P3'] if nature == 'adoptive' else [])
                self.assertEqual(tree['context_only_person_ids'], [] if family else ['P2', 'P3'])
                self.assertEqual(tree['link_ids'], ['L1', 'L3'])
                self.assertEqual(tree['family_link_ids'], ['L1', 'L3'] if family else [])
                supported = ancestry(self.rows['people'], [dict(bridge, status='supported'), older], 'P1')
                self.assertEqual(supported['supported_ancestor_ids'], tree['ancestor_ids'])
                self.assertEqual(supported['depth_supported_only'], 2 if family else 0)

    def test_mixed_paths_do_not_double_count_or_erase_biological_route(self):
        def edge(i, child, parent, nature):
            return dict(id=i, kind='parent_child', status='supported', relationship_nature=nature,
                        roles={'child': child, 'parent': parent})
        links = [edge('a', 'P1', 'P2', 'adoptive'), edge('b', 'P1', 'P3', 'biological'),
                 edge('c', 'P2', 'P4', 'biological'), edge('d', 'P3', 'P4', 'biological'),
                 edge('e', 'P1', 'P5', 'household'), edge('f', 'P5', 'P4', 'biological')]
        tree = ancestry(self.rows['people'], links, 'P1')
        self.assertEqual(tree['ancestor_ids'], ['P2', 'P3', 'P4'])
        self.assertEqual(tree['biological_ancestor_ids'], ['P3', 'P4'])
        self.assertEqual(tree['adoptive_only_ancestor_ids'], ['P2'])
        self.assertEqual(tree['context_only_person_ids'], ['P5'])
        self.assertEqual(tree['family_link_ids'], ['a', 'b', 'c', 'd'])
        self.assertEqual(tree['depth_supported_only'], 2)

    def test_json_and_jsonl_bom_match_plain_input_in_loader_and_cli(self):
        expected = metrics(*(self.rows[k] for k in ('people', 'links', 'sources', 'searches')), 'P1')
        for names in ([], ['people.json'], ['searches.jsonl'], list(FILES.values())):
            with self.subTest(names=names), tempfile.TemporaryDirectory() as temp:
                root = Path(temp) / 'research'
                shutil.copytree(ROOT / 'examples/synthetic', root)
                for name in names:
                    path = root / 'data' / name
                    path.write_bytes(b'\xef\xbb\xbf' + path.read_bytes())
                before = {p.name: p.read_bytes() for p in (root / 'data').iterdir()}
                self.assertEqual(load(root), self.rows)
                result = subprocess.run([sys.executable, str(ROOT / 'tools/research_metrics.py'), str(root), 'P1'],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), expected)
                self.assertEqual(before, {p.name: p.read_bytes() for p in (root / 'data').iterdir()})

    def test_loader_rejects_conflicting_aliases(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'research'
            shutil.copytree(ROOT / 'examples/synthetic', root)
            links = self.rows['links']
            links[0]['parentage_type'] = 'biological'
            (root / 'data/links.json').write_text(json.dumps(links))
            with self.assertRaisesRegex(ValueError, 'структурні'):
                load(root)

    def test_overlap_gaps_ocr_and_units(self):
        def row(ident, a, b, unit='frame', method='field_review', **extra):
            return dict(id=ident, document_key='book-A', gaps=[], coverage_parts=[dict(unit=unit, method=method, **{'from': a, 'to': b})], **extra)
        rows = [row('A', 1, 3), row('B', 3, 5), row('C', 1, 2, method='ocr'), row('D', 1, 2, unit='page')]
        rows.append(dict(row('E', 1, 100), gaps=['невідомий пропуск']))
        rows.append(row('F', 1, 999, access_status='catalog_only'))
        rows.append(row('G', 1, 999, method='downloaded'))
        result = coverage(rows)
        self.assertEqual(result['known_units'], {'visual': {'frame': 5, 'page': 2}, 'ocr': {'frame': 2}})
        self.assertEqual(result['fully_reviewed_units'], {})
        self.assertEqual(result['visually_reviewed_document_keys_count'], 1)
        reviewed = coverage(rows + [row('H', 2, 3, method='full_review'), row('I', 3, 4, method='full_review')])
        self.assertEqual(reviewed['fully_reviewed_units'], {'frame': 3})
        self.assertEqual(reviewed['known_units'], result['known_units'])
        self.assertEqual(reviewed['visually_reviewed_document_keys_count'], 1)
        self.assertEqual({r['id'] for r in result['excluded']}, {'E', 'F', 'G'})
        self.assertEqual(union_size([(1, 10**9), (10, 20)]), 10**9)

    def test_reviewed_and_downloaded_cases_deduplicate_archive_signatures(self):
        rows = self.rows
        key = dict(archive='Навчальний архів', fond='1', inventory='2', file='3')
        for index in [1, 2]:
            src = rows['sources'][index]
            src['archive_locator'] = key.copy()
            src['files'][0]['role'] = 'downloaded_complete_case'
        result = metrics(*(rows[k] for k in ('people', 'links', 'sources', 'searches')), 'P1')
        self.assertEqual(result['downloaded_archive_cases'], 1)
        self.assertEqual(result['reviewed_archive_cases'], 1)
        rows['searches'][0]['access_status'] = 'catalog_only'
        result = metrics(*(rows[k] for k in ('people', 'links', 'sources', 'searches')), 'P1')
        self.assertIsNone(result['reviewed_archive_cases'])

    def test_unknown_empty_and_invalid_coverage_not_silently_zero(self):
        self.assertEqual(coverage([])['known_units']['visual'], {})
        bad = {'id': 'bad', 'document_key': 'A', 'gaps': [], 'coverage_parts': [{'from': True, 'to': 2, 'unit': 'frame', 'method': 'field_review'}]}
        self.assertEqual(coverage([bad])['excluded'][0]['id'], 'bad')

    def test_source_urls_cannot_be_executable_or_credentials(self):
        for value in ('javascript:alert(1)', 'file:///private/data', 'https://u:secret@example.org', 'https://example.org/\n'):
            with self.assertRaises(ValueError):
                web_url(value)
        self.assertEqual(web_url('https://example.org/record?frame=2'), 'https://example.org/record?frame=2')

    def test_tree_panels_preserve_each_edge_in_wide_and_shared_branches(self):
        pairs = [('P0', f'P{i}') for i in range(1, 13)]
        pairs += [('P1', 'P13'), ('P12', 'P13'), ('P13', 'P14'), ('P14', 'P15'), ('P15', 'P16')]
        links = [
            {'id': f'L{i}', 'roles': {'child': child, 'parent': parent}}
            for i, (child, parent) in enumerate(pairs)
        ]
        panels = list(tree_panels('P0', links))
        self.assertGreater(len(panels), 1)

        def edges(node, depth=0):
            self.assertLessEqual(depth, 3)
            for parent in node.parents:
                self.assertEqual(parent.link['roles'], {'child': node.person_id, 'parent': parent.person_id})
                yield parent.link['id']
                yield from edges(parent, depth + 1)

        groups = [list(edges(panel)) for panel in panels]
        self.assertTrue(all(len(group) <= 8 for group in groups))
        self.assertCountEqual([ident for group in groups for ident in group], [link['id'] for link in links])

FONT = next((Path(p) for p in [os.environ.get('KIT_TEST_FONT', ''),
             '/System/Library/Fonts/Supplemental/Arial.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf']
             if p and Path(p).is_file()), None)
PDF_READY = bool(FONT and importlib.util.find_spec('reportlab') and importlib.util.find_spec('pypdf'))


@unittest.skipUnless(PDF_READY, 'Потрібні reportlab, pypdf і TTF-шрифт із кирилицею (KIT_TEST_FONT).')
class PDFTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / 'research'
        shutil.copytree(ROOT / 'examples/synthetic', self.root)
        shutil.copy2(ROOT / 'tests/fixtures/legacy-family-report.json', self.root / 'family_report.json')

    def tearDown(self):
        self.tmp.cleanup()

    def test_authored_files_and_media_preserve_the_authors_composition(self):
        edition = self.root / 'edition'
        plan = json.loads((edition / 'evidence.json').read_text())
        media = edition / 'media/layout.css'
        media.parent.mkdir()
        media.write_text('article { max-width: 42em; }')
        plan['manuscript']['media'] = ['media/layout.css']
        (edition / 'evidence.json').write_text(json.dumps(plan))
        book = edition / 'book.html'
        book.write_text(book.read_text().replace('</head>', '<link rel="stylesheet" href="media/layout.css"></head>'))
        pdf = build(self.root, 'edition/evidence.json', 'exports/new-edition', FONT)
        for src, name in ((book, 'index.html'), (edition / 'book.pdf', 'report.pdf'), (media, 'media/layout.css')):
            self.assertEqual(src.read_bytes(), (pdf.parent / name).read_bytes())
        companion = (pdf.parent / 'materials.html').read_text()
        self.assertIn('id="fan"', companion)
        self.assertIn('id="evidence"', companion)
        self.assertTrue((pdf.parent / 'tree.pdf').is_file())
        manifest = json.loads((pdf.parent / 'manifest.json').read_text())
        for item in manifest['input_files'] + manifest['files']:
            self.assertEqual(hashlib.sha256((self.root / item['path']).read_bytes()).hexdigest(), item['sha256'])

    def test_authored_edition_rejects_old_composition_and_broken_links(self):
        edition = self.root / 'edition'
        path = edition / 'evidence.json'
        plan = json.loads(path.read_text())
        output = 'exports/invalid-edition'
        path.write_text(json.dumps(dict(plan, reader_blocks=[])))
        with self.assertRaisesRegex(ValueError, 'композицію'):
            build(self.root, 'edition/evidence.json', output, FONT)
        path.write_text(json.dumps(plan))
        book = edition / 'book.html'
        original = book.read_text()
        for target, error in [('missing.png', 'локальний файл'), ('materials.html#absent', 'ціль переходу')]:
            with self.subTest(target=target):
                book.write_text(original.replace('materials.html#fan', target))
                with self.assertRaisesRegex(ValueError, error):
                    build(self.root, 'edition/evidence.json', output, FONT)
                self.assertFalse((self.root / output).exists())

    def test_complete_tree_with_shared_ancestor_and_source_links(self):
        from pypdf import PdfReader
        links = load(self.root)['links']
        people = load(self.root)['people']
        pairs = [('P1', 'P2'), ('P1', 'P3'), ('P2', 'P4'), ('P3', 'P4'), ('P4', 'P5')]
        pairs.extend(('P1', person['id']) for person in people[5:])
        for n in range(len(people)+1, 20):
            pid = 'P' + str(n)
            people.append(dict(id=pid, display_name='Навчальна особа ' + str(n), living_status='unknown'))
            pairs.append(('P1', pid))
        edges = [dict(links[0], id='L1' if i == 0 else 'L' + str(i+2), person_ids=[child, parent],
                      roles={'child':child, 'parent':parent}) for i, (child, parent) in enumerate(pairs)]
        (self.root / 'data/people.json').write_text(json.dumps(people))
        (self.root / 'data/links.json').write_text(json.dumps(edges + [links[1]]))
        pdf = build(self.root, 'family_report.json', 'exports/wide', FONT)
        booklet = PdfReader(pdf)
        maps = [pg for pg in booklet.pages if 'Родинна гілка · ' in pg.extract_text()]
        self.assertTrue(maps and all(pg.mediabox.width > pg.mediabox.height for pg in maps))
        poster = PdfReader(pdf.parent / 'tree.pdf')
        self.assertEqual(len(poster.pages), 1)
        text = poster.pages[0].extract_text()
        self.assertEqual(text.count('впевненість середня'), len(pairs))
        self.assertEqual(text.count('Смерть · дата невідома'), len(people))
        self.assertIn('близько 1903', text)
        urls = {ref.get_object()['/A']['/URI'] for ref in poster.pages[0]['/Annots']}
        self.assertEqual({(pdf.parent / url).read_bytes() for url in urls}, {(self.root / 'originals/act-b.png').read_bytes()})
        html = (pdf.parent / 'index.html').read_text()
        self.assertIn('data-link="L1"', html)
        self.assertIn('Не приймаю цю версію', html)
        self.assertEqual(html.count('<svg '), 1)
        self.assertEqual(html.count('<polyline '), len(pairs))
        self.assertIn('Северин є свідком запису', html)
        self.assertIn('Навчальна особа 19', html)
        overview = [page.extract_text() for page in PdfReader(pdf).pages if 'Почніть зліва' in page.extract_text()]
        self.assertEqual(len(overview), 1)
        self.assertIn('Навчальна особа 19', overview[0])

    def test_all_relationship_natures_visible_with_older_line(self):
        from pypdf import PdfReader
        links = load(self.root)['links'][:2]
        original = copy.deepcopy(links[0])
        older = dict(original, id='L3', status='supported', relationship_nature='biological',
                     person_ids=['P2', 'P3'], roles={'child': 'P2', 'parent': 'P3'})
        for nature, label in NATURES.items():
            with self.subTest(nature=nature):
                links[0] = dict(original, relationship_nature=nature)
                (self.root / 'data/links.json').write_text(json.dumps(links + [older], ensure_ascii=False))
                pdf = build(self.root, 'family_report.json', 'exports/nature-' + nature, FONT)
                text = ' '.join(' '.join(page.extract_text() for page in PdfReader(pdf).pages).split())
                html = (pdf.parent / 'index.html').read_text()
                self.assertIn('Природа зв’язку: ' + label, html)
                self.assertIn('Природа зв’язку: Біологічний', html)
                self.assertIn(label, text)
                self.assertIn('Мавра', text)  # Старша лінія лишається видимою й за контекстним містком.
                stats = json.loads((pdf.parent / 'metrics.json').read_text())
                family = nature in {'biological', 'adoptive'}
                self.assertEqual(stats['ancestors_including_working'], 2 if family else 0)
                self.assertEqual(stats['ancestry']['depth_including_working'], 2 if family else 0)
                self.assertEqual(html.count('Контекстний перехід:'), 0 if family else 2)

    def test_supported_aliases_and_bom_preserve_files_and_record_hashes(self):
        from pypdf import PdfReader
        for encoding in ('utf-8', 'utf-8-sig'):
            with self.subTest(encoding=encoding):
                for kind, aliases in ALIASES.items():
                    path = self.root / 'data' / FILES[kind]
                    plain = path.read_text(encoding='utf-8-sig')
                    rows = [json.loads(line) for line in plain.splitlines() if line.strip()] if path.suffix == '.jsonl' else json.loads(plain)
                    for row in rows:
                        for old, new in aliases.items():
                            if new in row:
                                row[old] = row.pop(new)
                    content = '\n'.join(json.dumps(row, ensure_ascii=False) for row in rows) if path.suffix == '.jsonl' else json.dumps(rows, ensure_ascii=False)
                    path.write_text(content + '\n', encoding=encoding)
                # Усі JSON/JSONL, включно з people та редакційним планом.
                for name in FILES.values():
                    path = self.root / 'data' / name
                    path.write_text(path.read_text(encoding='utf-8-sig'), encoding=encoding)
                plan = self.root / 'family_report.json'
                plan.write_text(plan.read_text(encoding='utf-8-sig'), encoding=encoding)
                validator = Validator(self.root)
                self.assertEqual(validator.run(), 0, validator.issues)
                self.assertTrue(any(issue['code'] == 'alias' for issue in validator.issues))
                before = {p.name: p.read_bytes() for p in (self.root / 'data').iterdir()}
                pdf = build(self.root, 'family_report.json', 'exports/aliases-' + encoding, FONT)
                text = ' '.join(' '.join(page.extract_text() for page in PdfReader(pdf).pages).split())
                html = (pdf.parent / 'index.html').read_text()
                self.assertIn('Природу не встановлено', text)
                self.assertIn('Перевірено лише два вигадані акти', html)
                manifest = json.loads((pdf.parent / 'manifest.json').read_text())
                for ref in manifest['record_refs']:
                    record = validator.index[ref['type']][ref['id']]
                    expected = hashlib.sha256(json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
                    self.assertEqual(ref['sha256'], expected)
                editions = affected(self.root, ['L2'])['editions']
                edition = next(e for e in editions if e['path'] == str((pdf.parent / 'manifest.json').relative_to(self.root.resolve())))
                self.assertEqual(edition['changed_records'], [])
                self.assertEqual(edition['changed_files'], [])
                self.assertEqual(before, {p.name: p.read_bytes() for p in (self.root / 'data').iterdir()})
        links_path = self.root / 'data/links.json'
        links = json.loads(links_path.read_text(encoding='utf-8-sig'))
        links[0]['kinship_confidence']['reason'] += '; нова перевірка'
        links_path.write_text(json.dumps(links, ensure_ascii=False), encoding='utf-8-sig')
        edition = next(e for e in affected(self.root, ['L2'])['editions'] if e['path'] == 'exports/aliases-utf-8-sig/manifest.json')
        self.assertEqual(edition['changed_records'], ['L:L1'])

    def test_pdf_text_internal_external_links_and_manifest(self):
        from pypdf import PdfReader
        sources_path = self.root / 'data/sources.json'
        sources = json.loads(sources_path.read_text())
        sources[1]['digital_locator'] = {'viewer_url': 'https://example.org/synthetic?frame=2'}
        sources_path.write_text(json.dumps(sources, ensure_ascii=False))
        before = {str(p.relative_to(self.root)): p.read_bytes() for p in (self.root / 'data').iterdir()}
        pdf = build(self.root, 'family_report.json', 'exports/test-report', FONT)
        reader = PdfReader(pdf)
        text = '\n'.join(page.extract_text() for page in reader.pages)
        self.assertIn('Северин', text)
        first = reader.pages[0].extract_text()
        self.assertIn('Як звали Тихонового батька?', first)
        self.assertIn('Ще перевіряємо', text)
        self.assertLess(text.index('Три покоління під номером вісім'), text.index('Хто жив із Северином'))
        for term in ('SEARCH1', 'Рішення щодо зв’язків', 'Не включено до підрахунку', 'L1', 'C10'):
            self.assertNotIn(term, text)
        html = (pdf.parent / 'index.html').read_text()
        self.assertIn('<details id="research-notes">', html)
        self.assertIn('Суперечності', html)
        self.assertIn('Дослідження підготовлено за допомогою genealogy-kit.', text)
        annotations = [ref.get_object() for page in reader.pages for ref in page.get('/Annots', [])]
        self.assertTrue(any('/Dest' in a for a in annotations))
        self.assertTrue(any(a.get('/A', {}).get('/URI') == 'https://example.org/synthetic?frame=2' for a in annotations))
        self.assertTrue(any(a.get('/A', {}).get('/URI') == KIT_URL for a in annotations))
        self.assertNotIn('Автоматичне розпізнавання (OCR)', text)
        self.assertTrue(any(a.get('/A', {}).get('/URI') == KIT_FEEDBACK_URL for a in annotations))
        manifest = json.loads((pdf.parent / 'manifest.json').read_text())
        self.assertEqual(manifest['local_status'], 'draft')
        self.assertEqual(manifest['deployed_status'], 'not_deployed')
        for entry in manifest['input_files'] + manifest['files']:
            self.assertEqual(hashlib.sha256((self.root / entry['path']).read_bytes()).hexdigest(), entry['sha256'])
        self.assertEqual(before, {str(p.relative_to(self.root)): p.read_bytes() for p in (self.root / 'data').iterdir()})
        with self.assertRaises(ValueError):
            build(self.root, 'family_report.json', 'exports/test-report', FONT)

    def test_cli_exports_one_sheet_tree_and_keeps_all_generations(self):
        from pypdf import PdfReader

        links = load(self.root)['links'][:2]
        accepted = links[0]
        for index, (child, parent) in enumerate([('P2', 'P3'), ('P3', 'P4')], 3):
            links.append(dict(accepted, id=f'L{index}', person_ids=[child, parent],
                              roles={'child': child, 'parent': parent}, relationship_nature='biological', status='supported'))
        (self.root / 'data/links.json').write_text(json.dumps(links, ensure_ascii=False))
        result = subprocess.run([sys.executable, str(ROOT / 'tools/build_family_pdf.py'), str(self.root),
                                 'family_report.json', 'exports/with-tree', '--font', str(FONT), '--tree'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        out = self.root / 'exports/with-tree'
        tree = PdfReader(out / 'tree.pdf')
        self.assertEqual(len(tree.pages), 1)
        self.assertEqual(len(tree.pages[0].images), 0)
        text = tree.pages[0].extract_text()
        for key in ('Покоління 0 · P1', 'Покоління 3 · P4', 'Робочий зв’язок', 'L1', 'L3', 'L4'):
            self.assertIn(key, text)
        self.assertNotIn('L2', text)  # Родинне коло лишається у звіті.
        report = PdfReader(out / 'report.pdf')
        self.assertFalse(any('Схема 1 ·' in page.extract_text() for page in report.pages))
        overview = next(page for page in report.pages if 'Почніть зліва' in page.extract_text())
        urls = [a.get_object().get('/A', {}).get('/URI') for a in overview.get('/Annots', [])]
        self.assertIn('tree.pdf', urls)
        manifest = json.loads((out / 'manifest.json').read_text())
        tree_entry = next(e for e in manifest['files'] if e['path'].endswith('/tree.pdf'))
        self.assertEqual(tree_entry['sha256'], hashlib.sha256((out / 'tree.pdf').read_bytes()).hexdigest())

    def test_detail_same_source_hash_and_caption_with_full_image(self):
        from pypdf import PdfReader

        plan_path = self.root / 'family_report.json'
        plan = json.loads(plan_path.read_text())
        figure = plan['documents'][0]['images'][0]
        detail = 'working/act-a-detail.png'
        target = self.root / detail
        target.parent.mkdir(exist_ok=True)
        from PIL import Image
        with Image.open(self.root / figure['path']) as full:
            full.crop((0, 0, 1000, full.height)).save(target)
        figure.update(view='spread', detail_path=detail, detail_caption='Ліва частина акта, рядки L01–L04',
                      detail_transcription=figure['transcription'], detail_translation='Навчальний переклад.')
        plan['source_quotes'] = {'C2': 'цитата з навчального акта'}
        plan_path.write_text(json.dumps(plan, ensure_ascii=False))
        with self.assertRaisesRegex(ValueError, 'не зареєстровано'):
            build(self.root, 'family_report.json', 'exports/unregistered-detail', FONT)

        sources_path = self.root / 'data/sources.json'
        sources = json.loads(sources_path.read_text())
        source = next(s for s in sources if s['id'] == plan['documents'][0]['source_id'])
        source_file = next(f for f in source['files'] if f['path'] == figure['path'])
        source['files'].append(dict(source_file, path=detail, bytes=target.stat().st_size, sha256=hashlib.sha256(target.read_bytes()).hexdigest()))
        sources_path.write_text(json.dumps(sources, ensure_ascii=False))
        result = build(self.root, 'family_report.json', 'exports/with-detail', FONT)
        reader = PdfReader(result)
        pages = [page for page in reader.pages if figure['detail_caption'] in page.extract_text()]
        self.assertEqual(len(pages), 1)
        self.assertEqual(len(list(pages[0].images)), 1)
        self.assertIn('Навчальний переклад.', pages[0].extract_text())
        spread = next(page for page in reader.pages if page.images and figure['row_locator'] in page.extract_text())
        self.assertGreater(spread.mediabox.width, 1150)  # Окремий альбомний A3.
        self.assertIn(figure['locator'], spread.extract_text())
        for page in (spread, pages[0]):
            self.assertIn('Транскрипція', page.extract_text())
            self.assertIn('ступінь не зазначено.', page.extract_text())
        html = (result.parent / 'index.html').read_text()
        self.assertIn('Навчальний переклад.', html)
        self.assertTrue(any('«цитата з навчального акта»' in page.extract_text() for page in reader.pages))
        manifest = json.loads((result.parent / 'manifest.json').read_text())
        self.assertIn({'path': detail, 'sha256': hashlib.sha256(target.read_bytes()).hexdigest()}, manifest['input_files'])

    def test_printed_references_and_reader_blocks(self):
        import re
        from pypdf import PdfReader
        pdf = build(self.root, 'family_report.json', 'exports/book', FONT)
        reader = PdfReader(pdf)
        pages = [page.extract_text() for page in reader.pages]
        self.assertTrue(reader.outline)
        first = pages[0]
        self.assertIn('Дослідження в цифрах', first)
        self.assertIn('Цікаве з дослідження', first)
        refs = re.findall(r'Д(\d+), с\. (\d+)', first)
        self.assertTrue(refs)
        for number, page in refs:
            self.assertIn('Д' + number + '.', pages[int(page)-1])
        self.assertIn('До кого веде кожна гілка', '\n'.join(pages))
        html = (pdf.parent / 'index.html').read_text()
        for marker in ('class="branches"', '<th scope="col">', 'class="episode"', '1901 рік'):
            self.assertIn(marker, html)
        self.assertNotIn('onDraw', html)

    def test_inline_illustration_uses_verified_image_of_episode(self):
        from pypdf import PdfReader
        path = self.root / 'family_report.json'
        plan = json.loads(path.read_text())
        fig = plan['documents'][0]['images'][0]
        plan['stories'][0]['passages'][0]['illustration'] = fig['path']
        path.write_text(json.dumps(plan))
        with self.assertRaisesRegex(ValueError, 'view=illustration'):
            build(self.root, 'family_report.json', 'exports/invalid', FONT)
        fig.update(view='illustration', caption='Ілюстрація навчального епізоду')
        path.write_text(json.dumps(plan))
        pdf = build(self.root, 'family_report.json', 'exports/illustrated', FONT)
        matches = [p for p in PdfReader(pdf).pages if fig['caption'] in p.extract_text()]
        self.assertEqual(len(matches), 2)
        for pg in matches:
            self.assertTrue(pg.images)
            self.assertIn('ступінь не зазначено', pg.extract_text())

    def test_editorial_review_and_episode_evidence(self):
        path = self.root / 'family_report.json'
        original = json.loads(path.read_text())
        updates = [
            (lambda p: p.pop('story_review'), 'story_review'),
            (lambda p: p['story_review'].update(considered=[]), 'перечитали'),
            (lambda p: p['story_review'].update(focus='Інша назва'), 'focus'),
            (lambda p: p['story_review']['considered'][0].update(claim_ids=['C999']), 'родиною'),
            (lambda p: p['story_review']['considered'][0].update(claim_ids=['C5']), 'ґрунтується'),
            (lambda p: p['stories'][0]['passages'][0].update(quote_claim_id='C3'), 'quote_claim_id'),
            (lambda p: p['stories'][0]['passages'][0].update(claim_ids=[]), 'claim_ids'),
        ]
        for change, message in updates:
            plan = copy.deepcopy(original)
            change(plan)
            path.write_text(json.dumps(plan))
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                build(self.root, 'family_report.json', 'exports/check', FONT)

        from pypdf import PdfReader
        for mode in ('chapter', 'plain', 'legacy'):
            with self.subTest(mode=mode):
                plan = copy.deepcopy(original)
                item = plan['stories'].pop()
                item['branch'] = 'Материнська родина'
                plan['sections'].insert(1, item)
                if mode == 'plain':
                    plan['story_review']['focus'] = None
                if mode == 'legacy':
                    plan.pop('story_review')
                    plan['format_version'] = 4
                    item.pop('passages')
                    item.update(text='Короткий текст давнього плану.', claim_ids=['C2'])
                path.write_text(json.dumps(plan))
                pdf = build(self.root, 'family_report.json', 'exports/' + mode, FONT)
                html = (pdf.parent / 'index.html').read_text()
                self.assertEqual('<h2 class="feature">' in html, mode == 'chapter')
                if mode == 'chapter':
                    self.assertIn('<blockquote class="quotation">', html)
                    self.assertIn('Побачити цей запис', html)
                    self.assertNotIn(plan['story_review']['reason'], html)
                    body = ' '.join(p.extract_text() for p in PdfReader(pdf).pages)
                    self.assertNotIn(plan['story_review']['reason'], body)
                    self.assertLess(body.index('Три покоління під номером вісім'), body.index(item['title']))

    def test_interleaved_plan_keeps_branch_together_and_links_to_plates(self):
        from pypdf import PdfReader
        path = self.root / 'family_report.json'
        plan = json.loads(path.read_text())
        first, second, third = plan['sections']
        plan['sections'] = [second, first, third]
        path.write_text(json.dumps(plan))
        pdf = build(self.root, 'family_report.json', 'exports/chapters', FONT)
        reader = PdfReader(pdf)
        body = ' '.join(page.extract_text() for page in reader.pages)
        self.assertLess(body.index(second['title']), body.index(third['title']))
        self.assertLess(body.index(third['title']), body.index(first['title']))
        plates = {page.indirect_reference.idnum for page in reader.pages if page.images}
        linked = {a.get_object()['/Dest'][0].idnum for page in reader.pages for a in page.get('/Annots', [])
                  if a.get_object().get('/Dest')}
        self.assertTrue(plates and plates <= linked)
        self.assertNotIn(plan['decision']['reason'], body)
        self.assertIn(plan['decision']['reason'], (pdf.parent / 'index.html').read_text())

    def test_reject_vertical_trim_and_keep_legacy_editions_readable(self):
        from PIL import Image
        from pypdf import PdfReader
        plan_path = self.root / 'family_report.json'
        plan = json.loads(plan_path.read_text())
        figure = plan['documents'][0]['images'][0]
        crop = 'originals/trimmed.png'
        with Image.open(self.root / figure['path']) as full:
            full.crop((0, 2, full.width, full.height)).save(self.root / crop)
        sources_path = self.root / 'data/sources.json'
        sources = json.loads(sources_path.read_text())
        source = next(s for s in sources if s['id'] == 'S2')
        file = next(f for f in source['files'] if f['path'] == figure['path'])
        source['files'].append(dict(file, path=crop, bytes=(self.root / crop).stat().st_size, sha256=hashlib.sha256((self.root / crop).read_bytes()).hexdigest()))
        sources_path.write_text(json.dumps(sources))
        figure.update(view='excerpt', path=crop)
        plan_path.write_text(json.dumps(plan))
        with self.assertRaisesRegex(ValueError, 'повну висоту'):
            build(self.root, 'family_report.json', 'exports/bad-crop', FONT)
        self.assertFalse((self.root / 'exports/bad-crop').exists())
        plan['format_version'] = 3
        figure.pop('row_locator')
        figure.pop('view')
        plan_path.write_text(json.dumps(plan))
        pdf = build(self.root, 'family_report.json', 'exports/legacy', FONT)
        self.assertTrue(any(page.images and 'Транскрипція' in page.extract_text() for page in PdfReader(pdf).pages))

    def test_documents_and_claims_need_a_family_connection(self):
        plan_path = self.root / 'family_report.json'
        plan = json.loads(plan_path.read_text())
        plan['documents'].append({'source_id': 'S4', 'unillustrated_reason': 'Умовний запис'})
        plan_path.write_text(json.dumps(plan))
        with self.assertRaisesRegex(ValueError, 'підставу у родинному тексті'):
            build(self.root, 'family_report.json', 'exports/unrelated-doc', FONT)
        plan['documents'].pop()
        claims_path = self.root / 'data/claims.json'
        claims = json.loads(claims_path.read_text())
        # P4 є альтернативою, підставу якої вже наведено в L1. Інший акт про P4
        # не стає родинною подією через сам збіг імені.
        claims.append(dict(claims[0], id='C99', subject_person_ids=['P4']))
        claims_path.write_text(json.dumps(claims))
        plan['sections'].append(dict(title='Стороння подія', text='Навчальний запис.', claim_ids=['C99']))
        plan_path.write_text(json.dumps(plan))
        with self.assertRaisesRegex(ValueError, 'поза родиною'):
            build(self.root, 'family_report.json', 'exports/unrelated-claim', FONT)

    def test_each_figure_has_its_exact_page_link(self):
        from pypdf import PdfReader
        sources_path = self.root / 'data/sources.json'
        sources = json.loads(sources_path.read_text())
        sources[1]['digital_locator'] = {'viewer_url': 'https://example.org/wrong-frame'}
        first_image = sources[1]['files'][1]
        second_path = 'originals/act-a-next.png'
        shutil.copyfile(self.root / first_image['path'], self.root / second_path)
        sources[1]['files'].append(dict(first_image, path=second_path))
        sources_path.write_text(json.dumps(sources, ensure_ascii=False))

        plan_path = self.root / 'family_report.json'
        plan = json.loads(plan_path.read_text())
        figures = plan['documents'][0]['images']
        template = figures[0]
        targets = ['https://example.org/view?frame=11', 'https://example.org/view?frame=12']
        figures[0] = dict(template, locator='Кадр 11', viewer_url=targets[0])
        figures.append(dict(template, path=second_path, locator='Кадр 12', viewer_url=targets[1]))
        plan_path.write_text(json.dumps(plan, ensure_ascii=False))
        pdf = build(self.root, 'family_report.json', 'exports/two-frames', FONT)
        located = set()
        for page in PdfReader(pdf).pages:
            urls = {ref.get_object().get('/A', {}).get('/URI') for ref in page.get('/Annots', [])}
            self.assertNotIn('https://example.org/wrong-frame', urls)
            for i, url in enumerate(targets):
                if url in urls and page.images and f'Кадр {11 + i}' in page.extract_text():
                    located.add(url)
        self.assertEqual(located, set(targets))

    def test_version_two_requires_complete_entry_review_and_justified_omissions(self):
        plan_path = self.root / 'family_report.json'
        original = json.loads(plan_path.read_text())
        changes = [
            ('перевірка повноти', {'entry_review': {'complete': False}}),
            ('перевірка повноти', {'locator': ''}),
            ('точний URL кадру', {'no_viewer_reason': '', 'original_path': ''}),
            ('транскрипція', {'transcription': ' '}),
            ('row_locator', {'row_locator': ''}),
            ('іншого джерела', {'claim_ids': ['C3']}),
        ]
        for message, change in changes:
            with self.subTest(change=change):
                plan = copy.deepcopy(original)
                plan['documents'][0]['images'][0].update(change)
                plan_path.write_text(json.dumps(plan, ensure_ascii=False))
                with self.assertRaisesRegex(ValueError, message):
                    build(self.root, 'family_report.json', 'exports/missing-proof', FONT)
        plan = copy.deepcopy(original)
        plan['documents'].pop()
        plan_path.write_text(json.dumps(plan, ensure_ascii=False))
        with self.assertRaisesRegex(ValueError, 'причину його відсутності'):
            build(self.root, 'family_report.json', 'exports/missing-proof', FONT)
        self.assertFalse((self.root / 'exports/missing-proof').exists())

    def test_fail_closed_on_unreviewed_audience_unknown_id_and_image(self):
        plan_path = self.root / 'family_report.json'
        original = json.loads(plan_path.read_text())
        for change in ({'audience': 'public'}, {'root_person_id': 'missing'},
                       {'documents': [{'source_id': 'S2', 'image_paths': ['../../private.png']}]},
                       {'sections': [{'title': 'Без доказів', 'text': 'Твердження'}]}):
            plan = dict(original, **change)
            plan_path.write_text(json.dumps(plan, ensure_ascii=False))
            with self.assertRaises((ValueError, KeyError)):
                build(self.root, 'family_report.json', 'exports/rejected', FONT)
            self.assertFalse((self.root / 'exports/rejected').exists())
        with self.assertRaises(ValueError):
            local_file(self.root, '../private.txt')
        target = self.root / 'shortcut.json'
        target.symlink_to(plan_path)
        with self.assertRaises(ValueError):
            local_file(self.root, 'shortcut.json')


if __name__ == '__main__':
    unittest.main()
