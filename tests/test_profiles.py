"""Локальні перевірки профілів на вигаданих записах."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from test_reports import FONT, PDF_READY, ROOT, build
from family_profiles import check_box, check_privacy


class BoxTests(unittest.TestCase):
    def test_unknown_legacy_values_are_not_deceased(self):
        for state in ('alive', 'Living', None, []):
            with self.subTest(value=state), self.assertRaisesRegex(ValueError, 'living_status'):
                check_privacy(dict(profiles=True, format_version=3, audience='owner'),
                              [dict(living_status=state)])

    def test_finite_normalized_coordinates_only(self):
        check_box([0, 0, 1, 1])
        for box in (None, '', {}, [0, 0, 1], [0, 0, True, 1], [0, 0, 0, 1],
                    [0, -1, .8, .2], [.2, .5, .4, .8], [.9, .3, .2, .1],
                    [0, 0, float('nan'), .1], [0, 0, .1, float('inf')]):
            with self.subTest(box=box), self.assertRaises(ValueError):
                check_box(box)


@unittest.skipUnless(PDF_READY, 'Потрібні залежності PDF і шрифт із кирилицею.')
class ProfileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'research'
        shutil.copytree(ROOT / 'examples/synthetic', self.root)
        self.path = self.root / 'family_report.json'
        self.plan = json.loads(self.path.read_text())
        self.plan.update(profiles=True, privacy_review={
            'by': 'Автор прикладу', 'date': '2026-11-22', 'scope': 'Вигадані імена, акти та цитати'})
        self.figure = self.plan['documents'][1]['images'][0]
        self.figure['claim_boxes'] = {'C7': [.04, .405, .40, .15]}
        self.plan['source_quotes']['C7'] = 'Вік Тихона: 30 років.'

    def render(self, name='check'):
        self.path.write_text(json.dumps(self.plan))
        pdf = build(self.root, 'family_report.json', 'exports/' + name, FONT)
        return (pdf.parent / 'index.html').read_text()

    def test_event_claim_source_and_media_are_not_interchangeable(self):
        path = self.root / 'data/claims.json'
        claims = json.loads(path.read_text())
        claims.extend([
            dict(claims[-1], id='C8', source_id='S1', event_type='birth',
                 normalized_statement='За переказом, народився на рік раніше.'),
            dict(claims[1], id='C9', event_type='death', locator='L03', extensions={'event_person_id': 'P1'},
                 normalized_statement='Рік смерті з іншого вигаданого акта.'),
        ])
        claims[-1]['text_as_written'] = 'НЕ ДЛЯ ЦИТУВАННЯ'
        claims[0]['notes'] = 'ПРИВАТНА НОТАТКА'
        path.write_text(json.dumps(claims))
        self.plan['life_events'] += [
            dict(person_id='P1', kind='birth', label='1902?', claim_id='C8'),
            dict(person_id='P1', kind='death', label='після 1933', claim_id='C9')]
        self.plan['documents'][0]['images'][0]['claim_ids'].append('C9')
        self.plan['source_quotes']['C8'] = 'Слова <оповідача> & інше'
        page = self.render()
        self.assertIn('href="#person-0"', page)
        self.assertIn('id="choices"', page)
        self.assertNotIn('НЕ ДЛЯ ЦИТУВАННЯ', page)
        self.assertNotIn('ПРИВАТНА НОТАТКА', page)
        self.assertEqual(page.count('<details id="person-'), 2)
        birth, other, death = [chunk.split('</article>')[0] for chunk in page.split('<article id="event-')[1:]]
        self.assertIn('Версія 1', birth)
        self.assertIn('Твердження C7', birth)
        self.assertIn('«Вік Тихона: 30 років.»', birth)
        self.assertIn('S3 ·', birth)
        self.assertIn('L02', birth)
        self.assertIn('data-box="0.04 0.405 0.4 0.15"', birth)
        self.assertIn('Версія 2', other)
        self.assertIn('Слова &lt;оповідача&gt; &amp; інше', other)
        self.assertNotIn('<img', other)
        self.assertIn('Смерть', death)
        self.assertIn('Твердження C9', death)
        self.assertIn('S2 ·', death)
        self.assertNotIn('data-box', death)
        self.assertNotIn('Вік Тихона', death)
        self.assertNotEqual(birth.split('src="')[1].split('"')[0], death.split('src="')[1].split('"')[0])

    def test_unsupported_and_unreviewed_profiles_never_publish(self):
        for key, value in [('profiles', 'yes'), ('format_version', 2), ('privacy_review', {})]:
            before = self.plan[key]
            self.plan[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.render()
            self.plan[key] = before
        path = self.root / 'data/people.json'
        people = json.loads(path.read_text())
        people[0]['living_status'] = 'living'
        path.write_text(json.dumps(people))
        with self.assertRaisesRegex(ValueError, 'живих'):
            self.render()
        self.assertFalse((self.root / 'exports/check').exists())

    def test_reject_unrelated_frame_quote_or_event_type(self):
        self.figure['claim_boxes'] = {'C2': [0, 0, 1, 1]}
        with self.assertRaisesRegex(ValueError, 'claim_boxes'):
            self.render()
        del self.figure['claim_boxes']
        self.plan['source_quotes']['C7'] = 'Рядок з іншого документа'
        with self.assertRaisesRegex(ValueError, 'source_quotes'):
            self.render()
        del self.plan['source_quotes']['C7']
        path = self.root / 'data/claims.json'
        claims = json.loads(path.read_text())
        claims[-1]['event_type'] = 'death'
        path.write_text(json.dumps(claims))
        with self.assertRaisesRegex(ValueError, 'event_type'):
            self.render()
        self.assertFalse((self.root / 'exports/check').exists())

    def test_unrelated_image_is_not_a_fallback_and_default_is_off(self):
        self.figure['claim_ids'] = ['C3']
        del self.figure['claim_boxes']
        event = self.render().split('<article id="event-0"')[1].split('</article>')[0]
        self.assertNotIn('<img', event)
        self.assertIn('немає кадру', event)
        del self.plan['profiles']
        default = self.render('default')
        self.assertNotIn('id="profiles"', default)
        self.assertNotIn('scan-dialog', default)
        self.assertIn('id="choices"', default)

    def test_birth_of_child_does_not_transfer_to_other_subject(self):
        path = self.root / 'data/claims.json'
        claims = json.loads(path.read_text())
        claims[-1].update(subject_person_ids=['P1', 'P2'], event_type='birth',
                          extensions={'event_person_id': 'P1'})
        path.write_text(json.dumps(claims))
        self.plan['life_events'][0]['person_id'] = 'P2'
        with self.assertRaisesRegex(ValueError, 'event_person_id'):
            self.render()
        self.assertFalse((self.root / 'exports/check').exists())
        self.plan['life_events'][0]['person_id'] = 'P1'
        self.assertIn('Твердження C7', self.render())

    def test_ambiguous_event_requires_a_person_even_if_parent_is_listed(self):
        path = self.root / 'data/claims.json'
        claims = json.loads(path.read_text())
        claims[-1].update(subject_person_ids=['P1', 'P2'])
        path.write_text(json.dumps(claims))
        self.plan['life_events'][0]['person_id'] = 'P2'
        for kind in ('birth', 'death'):
            self.plan['life_events'][0]['kind'] = kind
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, 'event_person_id'):
                self.render(kind)
            self.assertFalse((self.root / 'exports' / kind).exists())

    def test_modified_scan_never_keeps_a_stale_highlight(self):
        scan = self.root / self.figure['path']
        scan.write_bytes(scan.read_bytes() + b'changed')
        with self.assertRaises(ValueError):
            self.render()
        self.assertFalse((self.root / 'exports/check').exists())
