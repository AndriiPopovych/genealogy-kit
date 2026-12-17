"""Звірка лише вигаданих записів."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from consistency import report


def event(pid, year, kind='birth', precision='exact', **extra):
    return dict(subject_person_ids=[pid], source_id='S1', event_type=kind,
                event_date={'normalized': year, 'precision': precision}, **extra)


class ConsistencyTests(unittest.TestCase):
    def setUp(self):
        self.people = {'P1': {'display_name': 'Лук’ян Вигаданий'},
                       'P2': {'display_name': 'Марія Навчальна'}}
        self.claims = {'C1': event('P1', '1910'), 'C2': event('P2', '1901')}
        self.link = dict(id='L1', kind='parent_child', roles={'parent': 'P1', 'child': 'P2'},
                         person_ids=['P2', 'P1'], status='supported', relationship_nature='biological')
        self.index = {'P': self.people, 'C': self.claims, 'L': {}, 'S': {'S1': {}}}

    def codes(self, section='conflicts'):
        return [item['code'] for item in report(self.index)[section]]

    def test_marriage_requires_a_lifetime_but_may_repeat(self):
        self.claims.update(C3=event('P1', '1890', 'marriage'),
                           C4=event('P1', '1970', 'death'),
                           C5=event('P1', '1980', 'marriage'))
        self.assertEqual(set(self.codes()), {'marriage_before_birth', 'marriage_after_death'})
        self.claims.update(C3=event('P1', '1932', 'marriage'),
                           C5=event('P1', '1950', 'marriage'))
        self.assertFalse(self.codes())
        self.claims['C3'].update(subject_person_ids=['P1', 'P2'],
                                 event_date={'normalized': '1905', 'precision': 'exact'})
        self.assertFalse(self.codes())
        self.assertIn('unusable_event', self.codes('skipped'))
        self.claims['C3']['extensions'] = {'event_person_id': 'P1'}
        self.assertEqual(self.codes(), ['marriage_before_birth'])

    def test_only_two_exact_dates_can_establish_order_within_a_year(self):
        self.claims['C3'] = event('P1', '1910-03-01', 'marriage')
        self.assertFalse(self.codes())
        self.claims['C1'] = event('P1', '1910-04-15')
        self.assertEqual(self.codes(), ['marriage_before_birth'])
        self.claims['C3']['event_date']['calendar'] = 'julian'
        self.assertFalse(self.codes())
        self.assertIn('different_calendars', self.codes('skipped'))

    def test_disjoint_and_touching_ranges(self):
        self.claims['C3'] = event('P1', '1910–1918', precision='range')
        self.claims['C4'] = event('P1', '1919', precision='before')
        self.assertEqual(self.codes(), [])
        self.claims['C3'] = event('P1', '1911-1918', precision='range')
        self.assertEqual(self.codes(), ['disjoint_birth'])
        self.claims['C5'] = event('P1', '1934', 'death', 'after')
        self.claims['C6'] = event('P1', '1934-09-17', 'death')
        self.assertEqual(self.codes(), ['disjoint_birth', 'disjoint_death'])

    def test_death_and_calendar(self):
        self.claims['C3'] = event('P1', '1902', 'death')
        self.assertEqual(self.codes(), ['death_before_birth'])
        self.claims['C3']['event_date']['calendar'] = 'julian'
        self.assertEqual(self.codes(), [])
        self.assertEqual(self.codes('skipped'), ['different_calendars'])

    def test_no_guess_from_weak_or_invalid_dates(self):
        for value, precision in [('1890', 'approximate'), ('1890', 'unknown'),
                                 ('1890-13-34', 'exact'), ('1890–1880', 'range'),
                                 ('близько 1890', 'exact'), (None, 'exact')]:
            with self.subTest(value=value, precision=precision):
                self.claims['C3'] = event('P1', value, 'death', precision)
                self.assertEqual(self.codes(), [])
                self.assertEqual(self.codes('skipped'), ['unusable_event'])

    def test_generation_uses_roles_and_accepted_status(self):
        self.index['L']['L1'] = self.link
        for status in ('accepted_working', 'supported'):
            self.link['status'] = status
            row, = report(self.index)['conflicts']
            self.assertEqual(row['code'], 'parent_born_later')
            self.assertEqual(row['person_ids'], ['P1', 'P2'])
            self.assertEqual(row['link_ids'], ['L1'])
        for status in ('candidate', 'rejected', 'unresolved'):
            self.link['status'] = status
            self.assertFalse(self.codes() or self.codes('review'))
        self.link['status'] = 'supported'
        for nature in ('adoptive', 'step', 'household', 'other'):
            self.link['relationship_nature'] = nature
            self.assertFalse(self.codes() or self.codes('review'))
        self.link['relationship_nature'] = 'unspecified'
        self.assertFalse(self.codes())
        self.assertEqual(self.codes('review'), ['parent_born_later'])

    def test_multiple_subjects_require_explicit_target(self):
        self.claims['C2']['subject_person_ids'].append('P1')
        self.assertFalse(self.codes())
        self.assertEqual(self.codes('skipped'), ['unusable_event'])
        self.claims['C2']['extensions'] = {'event_person_id': 'P1'}
        self.assertEqual(self.codes(), ['disjoint_birth'])
        self.claims['C2']['extensions'] = {'event_person_id': 'P9'}
        self.assertEqual(self.codes('skipped'), ['unusable_event'])

    def test_document_year_needs_distinct_asserted_date(self):
        source = self.index['S']['S1']
        source.update(id='S1', creation_date_as_written='1910-06-02')
        self.assertFalse(self.codes('review'))
        claim = self.claims['C1']
        claim['assertion_context'] = {'asserted_event_date': 'торік'}
        self.assertFalse(self.codes('review'))
        claim['assertion_context'] = {'asserted_event_date': '1891'}
        self.assertEqual(self.codes('review'), ['document_year_as_birth'])
        source.update(creation_date_as_written=None, received_at='1910-06-02')
        self.assertFalse(self.codes('review'))

    def test_name_variants_no_automatic_merge_or_duplicate_pair(self):
        self.people['P2'].update(display_name="  ЛУК'ЯН   ВИГАДАНИЙ ",
                                 name_variants=[{'kind': 'as_written', 'text': 'Лукʼян Вигаданий'}])
        self.assertEqual(self.codes('review'), ['possible_duplicate'])
        self.assertNotIn('merged_into', self.people['P1'])
        self.people['P2']['merged_into'] = 'P1'
        self.assertFalse(self.codes('review'))

    def test_reverse_indexes_only_when_present(self):
        self.index['L']['L1'] = self.link
        self.assertEqual(self.codes('review'), [])
        self.people['P1'].update(claim_ids=['C2'], link_ids=[])
        self.assertCountEqual(self.codes('review'), ['missing_reverse', 'extra_reverse', 'missing_reverse'])

    def test_cli_read_only_and_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'sample'
            shutil.copytree(ROOT / 'examples' / 'synthetic', root)
            path = root / 'data' / 'claims.json'
            claims = json.loads(path.read_text())
            claims[0].update(event('P1', '1910'))
            claims[1].update(event('P1', '1890', 'death'))
            path.write_text(json.dumps(claims))

            def snapshot():
                return {p: p.read_bytes() for p in root.rglob('*') if p.is_file()}

            def run(*args):
                return subprocess.run([sys.executable, str(ROOT / 'tools' / 'consistency.py'), *args],
                                      cwd=root, text=True, capture_output=True)

            before = snapshot()
            result = run('--json')
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
            self.assertFalse(data['writes'])
            self.assertEqual(data['conflicts'][0]['claim_ids'], ['C1', 'C2'])
            self.assertIn('Смерть передує народженню', run('.').stdout)
            self.assertEqual(before, snapshot())
            (root / 'data/format.json').unlink()
            claims[0].pop('subject_person_ids')
            path.write_text(json.dumps(claims))
            legacy = run('--json')
            self.assertEqual(legacy.returncode, 1, legacy.stderr)
            self.assertIn('error', json.loads(legacy.stdout))
            path.write_text('[broken')
            result = run('--json')
            self.assertEqual(result.returncode, 2)
            self.assertIn('error', json.loads(result.stdout))


if __name__ == '__main__':
    unittest.main()
