"""Вигадані справи. Журнал дослідження лишається поза HTML."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from test_reports import FONT, PDF_READY, ROOT, affected, build
from family_research import render_research


def example():
    return {'question': 'Чи відомий рік?', 'status': 'partial', 'answer': 'Лише приблизно.',
            'steps': [{'kind': 'query', 'text': 'Перевірили покажчик.', 'search_ids': ['SEARCH1']},
                      {'kind': 'evidence', 'text': 'У записі є вік.', 'claim_ids': ['C7']}],
            'next_check': 'Розшукати оригінал.'}


class CaseTests(unittest.TestCase):
    def render(self, cases):
        return render_research(cases, {'C7'}, {'SEARCH1'}, set(), lambda ident: ident)

    def test_default_and_validation(self):
        self.assertEqual(self.render([]), '')
        for invalid in (None, {}, [{}], [dict(example(), status=[])], [dict(example(), steps=[])],
                        [dict(example(), steps=[example()['steps'][0]])], [dict(example(), next_check=' ')]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.render(invalid)

    def test_no_inclusion_by_reference(self):
        for change in (dict(search_ids=['SEARCH2']), dict(claim_ids=['C77']),
                       dict(kind='rejected'), dict(kind='evidence'), dict(search_ids=[])):
            steps = [dict(example()['steps'][0], **change)]
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.render([dict(example(), status='open', steps=steps)])

    def test_escape_and_omit_unselected_fields(self):
        case = dict(example(), notes='SECRET', question='<script>', answer='a&b')
        case['steps'][0].update(notes='SECRET', text='<img src=bad>')
        html = self.render([case])
        for hidden in ('SECRET', 'SEARCH1', '<script>', '<img'):
            self.assertNotIn(hidden, html)
        self.assertIn('a&amp;b', html)
        self.assertIn('&lt;img', html)

    @unittest.skipUnless(PDF_READY, 'Потрібні залежності PDF та шрифт.')
    def test_edition_links_and_private_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'research'
            shutil.copytree(ROOT / 'examples/synthetic', root)
            plan = root / 'family_report.json'
            plan.write_text(json.dumps(dict(json.loads(plan.read_text()), research_cases=[example()])))
            path = root / 'data/searches.jsonl'
            rows = [json.loads(s) for s in path.read_text().splitlines()]
            rows[0]['query_or_route'] = 'PRIVATE-QUERY'
            path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
            pdf = build(root, 'family_report.json', 'exports/check', FONT)
            html = (pdf.parent / 'index.html').read_text()
            self.assertNotIn('PRIVATE-QUERY', html)
            self.assertIn('href="#research"', html)
            self.assertIn('>Твердження C7</a>', html)
            self.assertTrue(any('SEARCH:SEARCH1' in e['affected_refs'] and 'check' in e['path']
                                for e in affected(root, ['SEARCH:SEARCH1'])['editions']))
