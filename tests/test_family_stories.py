"""Зіставлення синтетичних родин і захист неперевірених підказок."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from family_stories import discover, select_stories


def link(key, child, parent, status='supported', kind='parent_child', nature='biological'):
    return dict(id=key, person_ids=[child, parent], kind=kind, status=status,
                roles=dict(child=child, parent=parent) if kind == 'parent_child' else {},
                claim_ids=['C1'], relationship_nature=nature,
                identity_confidence={'level': 'high'}, relationship_confidence={'level': 'high'})


def claim(key, people, text='', source='S'):
    return dict(id=key, subject_person_ids=people, source_id=source, locator='рядок 1',
                statement_kind='source_statement', reading_confidence={'level': 'high'},
                text_as_written=text, normalized_statement=text)


def family():
    return dict(people=[dict(id=i, display_name='Особа ' + i) for i in 'RABCDEFX'],
                links=[link('1','R','A'), link('2','A','B'), link('3','A','C'),
                       link('4','B','D'), link('5','C','D'), link('6','D','E')],
                claims=[claim('C1', list('RABCDE'))], sources=[dict(id='S', kind='original_record')])


def select(rows, **plan):
    indexes = {k: {r['id']:r for r in rows[t]}
               for k, t in zip('PLCS', ['people','links','claims','sources'])}
    return select_stories(dict({'audience': 'owner'}, **plan), indexes, discover(rows, 'R'))


class StoryTests(unittest.TestCase):
    def setUp(self):
        self.rows = family()
        self.links = self.rows['links']

    def results(self, topic='convergence'):
        return [c for c in discover(self.rows, 'R')['candidates'] if c['topic'] == topic]

    def test_first_convergence_not_each_older_ancestor_or_copy(self):
        self.links.extend([link('7','D','F'), link('8','B','D')])
        before = deepcopy(self.rows)
        case, = self.results()
        self.assertCountEqual(case['paths'], [list('RABD'),list('RACD')])
        self.assertCountEqual(case['link_ids'], list('12345'))
        self.assertEqual(self.rows, before)

    def test_join_on_path_and_at_end(self):
        self.links[4] = link('5','F','X')
        self.links += [link('7','F','C',kind='identity'), link('8','D','X','accepted_working','identity')]
        case, = self.results()
        self.assertIn('7', case['link_ids'])
        self.assertEqual(case['shared_identity'], ['8'])
        self.assertEqual(case['working'], ['8'])
        self.assertEqual(select(self.rows), ([], []))
        self.links[-1]['status'] = 'candidate'
        self.assertFalse(self.results())

    def test_one_assumption_at_a_time_including_shared_prefix(self):
        self.links[4]['status'] = 'unresolved'
        self.links.extend([link('7','A','X','candidate'),link('8','X','D','candidate')])
        case, = self.results()
        self.assertEqual(case['conditional'], ['5'])
        self.links[0]['status'] = 'candidate'
        self.assertFalse(self.results())
        self.links[4]['status'] = 'supported'
        self.assertEqual(self.results()[0]['conditional'], ['1'])
        self.links[0]['status'] = 'rejected'
        self.assertFalse(self.results())

    def test_context_and_adoption_are_never_automatic_blood_relationships(self):
        for nature in ('step','household','other'):
            self.links[4]['relationship_nature'] = nature
            self.assertFalse(self.results())
        for nature in ('adoptive','unspecified'):
            self.links[4]['relationship_nature'] = nature
            self.assertEqual(self.results()[0]['non_biological_or_unknown'], {'5': nature})
            self.assertEqual(select(self.rows), ([], []))
        for kind in ('family_circle','spouses','siblings'):
            self.links[4] = link('5','C','D',kind=kind)
            self.assertFalse(self.results())

    def test_conflicts_limits_and_inactive_people(self):
        self.assertTrue(discover(self.rows, 'R', limit=2)['warnings'])
        self.links.append(link('7','D','A',kind='identity'))
        self.assertTrue(discover(self.rows, 'R')['warnings'])
        self.assertFalse(select(self.rows)[0])
        self.rows['people'][0]['merged_into'] = 'A'
        with self.assertRaises(ValueError):
            discover(self.rows, 'R')

    def test_only_explicit_birth_years_suggest_near_peers(self):
        self.links[4] = link('5','X','D')
        self.rows['claims'] += [dict(claim(k,[p]), event_type='birth',
                                     event_date=dict(precision='exact',normalized=year))
                                 for k,p,year in [('C2','A','1820'),('C3','X','1822-05-03')]]
        case, = self.results('generations')
        self.assertCountEqual(case['link_ids'], ['2','4','5'])
        self.rows['claims'][-1]['event_date']['precision'] = 'approximate'
        self.assertFalse(self.results('generations'))

    def test_repeated_roles_survive_new_alias_and_no_new_parent(self):
        self.links = self.rows['links'] = [link('a','B','X',kind='identity')]
        for kind in ('family_circle', 'spouses'):
            self.links += [link('b'+kind,'R','B',kind=kind), link('c'+kind,'C','X',kind=kind)]
        for topic in ('circle', 'marriages'):
            item, = self.results(topic)
            self.assertIn('a', item['link_ids'])
        self.assertFalse(self.results())
        self.assertFalse(select(self.rows)[0])

    def test_word_matches_are_private_leads_even_for_unassigned_catalog_rows(self):
        self.rows['links'] = []
        self.rows['sources'].append(dict(id='I',kind='catalog',derived_from_source_ids=['S']))
        self.rows['claims'] += [claim('C2', [], 'Земельний позов до суду', 'I'),
                                claim('C3', ['B'], 'Козачка і селянин. Поручитель священник. Переїхав.')]
        for topic in ('property','court','circle','status','migration'):
            self.assertTrue(self.results(topic), topic)
        self.assertEqual(self.results('court')[0]['evidence'][0]['derived_from'], ['S'])
        self.assertFalse(select(self.rows)[0])
        item = dict(title='Згадка',text='У каталозі лише ініціали.',claim_ids=['C2'],priority='high')
        first, later = select(self.rows, stories=[item])
        self.assertFalse(first)
        self.assertIn('Зачіпка', later[0]['note'])

    def test_automatic_text_only_with_supported_direct_paths_for_owner(self):
        opening, later = select(self.rows)
        self.assertFalse(later)
        self.assertTrue(opening[0]['automatic'])
        self.assertIn('Особа D', opening[0]['text'])
        self.assertFalse(select(self.rows, audience='family')[0])
        self.assertFalse(select(self.rows, auto_stories=False)[0])
        self.rows['claims'][0]['review_status'] = 'machine_ocr_unverified'
        self.assertFalse(select(self.rows)[0])
        self.rows['claims'][0]['review_status'] = 'partial_review'
        self.links[0]['status'] = 'accepted_working'
        self.assertFalse(select(self.rows)[0])

    def test_priority_conditions_and_dependency_change(self):
        text = dict(title='Гілки', text='Умовний приклад.', claim_ids=['C1'])
        items = [dict(text,title=str(i)) for i in range(4)] + [dict(text,priority='high')]
        first, later = select(self.rows, stories=items)
        self.assertEqual([s['title'] for s in first], ['Гілки','0','1'])
        self.assertEqual([s['title'] for s in later], ['2','3'])
        self.rows['claims'][0]['depends_on'] = [dict(type='L',id='5')]
        self.links[4]['status'] = 'unresolved'
        self.assertFalse(select(self.rows, stories=[text])[0])
        text['condition'] = 'Якщо це та сама сім’я.'
        first, _ = select(self.rows, stories=[text])
        self.assertIn('Якщо', first[0]['note'])
        self.assertIn(('L','5'), first[0]['dependencies'])
        self.links[4]['status'] = 'rejected'
        self.assertFalse(select(self.rows, stories=[text])[0])

    def test_complete_crossing_outranks_partial_match_with_same_priority(self):
        stories = [dict(title='Один акт', text='Деталь', link_ids=['4']),
                   dict(title='Збіг ліній', text='Дві гілки', link_ids=list('12345'))]
        first, _ = select(self.rows, stories=stories)
        self.assertEqual(first[0]['title'], 'Збіг ліній')
        stories[0]['priority'] = 'high'
        first, _ = select(self.rows, stories=stories)
        self.assertEqual(first[0]['title'], 'Один акт')

    def test_person_and_catalog_claim_can_share_an_id(self):
        self.rows['claims'] += [claim('C2', ['B'], 'Позов'), claim('B', [], 'Позов')]
        self.assertEqual(len(self.results('court')), 2)

    def test_cli_reads_synthetic_copy(self):
        result = subprocess.run([sys.executable, str(ROOT / 'tools/family_stories.py'),
                                 str(ROOT / 'examples/synthetic'),'P1'], check=True, capture_output=True)
        self.assertTrue(json.loads(result.stdout)['candidates'])


if __name__ == '__main__':
    unittest.main()
