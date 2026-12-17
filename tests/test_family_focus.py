"""Синтетичні перевірки інтерактивного дерева без мережі."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from build_family_pdf import LEVELS, NATURES, STATUS, build
from family_focus import focus_data, focus_html

FONT = next((Path(p) for p in [os.environ.get('KIT_TEST_FONT', ''),
             '/System/Library/Fonts/Supplemental/Arial.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf']
             if p and Path(p).is_file()), None)


class FocusTests(unittest.TestCase):
    def setUp(self):
        self.plan = {'root_person_id': 'P1', 'tree_focus': {}}
        self.indexes = {
            'P': {'P1': {'display_name': 'Особа 1', 'notes': 'НЕ_ВИВОДИТИ'},
                  'P2': {'display_name': '</script><img onerror=alert(1)>'}},
            'L': {'L1': {'kind': 'parent_child', 'roles': {'child': 'P1', 'parent': 'P2'},
                         'status': 'accepted_working', 'person_ids': ['P1', 'P2'],
                         'relationship_confidence': {'level': 'medium'}}}}
        self.anchors = {'L1': 'link0'}

    def data(self):
        return focus_data(self.plan, self.indexes, self.anchors, STATUS, LEVELS, NATURES)

    def test_opt_in_no_inference_and_literal_text(self):
        data = self.data()
        self.assertEqual(data['records'][0]['side'], '')
        self.assertTrue(data['records'][0]['context'])
        style, widget = focus_html(data)
        self.assertNotIn('НЕ_ВИВОДИТИ', widget)
        self.assertNotIn('</script><img', widget)
        self.assertIn(r'\u003c/script>', widget)
        del self.plan['tree_focus']
        self.assertEqual(focus_html(self.data()), ('', ''))

    def test_only_edition_decisions_can_be_named(self):
        for sides in ({'L9': 'father'}, {'L1': 'unknown'}, ['L1']):
            self.plan['tree_focus']['parent_sides'] = sides
            with self.assertRaises(ValueError):
                self.data()
        self.plan['tree_focus']['parent_sides'] = {'L1': 'mother'}
        for kind, status in [('spouses', 'supported'), ('parent_child', 'candidate')]:
            self.indexes['L']['L1'].update(kind=kind, status=status)
            with self.assertRaises(ValueError):
                self.data()
        self.indexes['L']['L1'].update(kind='parent_child', status='rejected')
        self.plan['tree_focus'] = {}
        self.assertEqual(self.data()['names'], {'P1': 'Особа 1'})


def synthetic_edition(root, *, extra_groups=False):
    shutil.copytree(ROOT / 'examples/synthetic', root)
    plan = json.loads((root / 'family_report.json').read_text())
    people = json.loads((root / 'data/people.json').read_text())
    links = json.loads((root / 'data/links.json').read_text())
    for i in range(6, 16 if extra_groups else 11):
        people.append(dict(id='P' + str(i), display_name='Вигадана особа ' + str(i), living_status='unknown'))
    links[0]['relationship_nature'] = 'biological'
    relations = [
            ('L3', 'parent_child', ['P1', 'P3'], 'supported'),
            ('L4', 'spouses', ['P2', 'P3'], 'supported'),
            ('L5', 'spouses', ['P2', 'P4'], 'accepted_working'),
            ('L6', 'siblings', ['P1', 'P6', 'P7'], 'supported'),
            ('L7', 'parent_child', ['P1', 'P8'], 'candidate'),
            ('L8', 'siblings', ['P1', 'P9'], 'supported'),
            ('L9', 'parent_child', ['P2', 'P10'], 'supported')]
    if extra_groups:
        relations.extend([
            ('L10', 'parent_child', ['P2', 'P11'], 'supported'),
            ('L11', 'parent_child', ['P3', 'P11'], 'supported'),
            ('L12', 'siblings', ['P8', 'P12'], 'supported'),
            ('L13', 'spouses', ['P13', 'P14'], 'accepted_working'),
            ('L14', 'siblings', ['P12', 'P13'], 'unresolved'),
            ('L15', 'siblings', ['P1', 'P15'], 'candidate')])
        plan['sections'][0]['link_ids'].extend(['L12', 'L13', 'L14', 'L15'])
    for ident, kind, ids, status in relations:
        roles = {'child': ids[0], 'parent': ids[1]} if kind == 'parent_child' else {}
        edge = dict(links[0], id=ident, kind=kind, person_ids=ids, roles=roles, status=status)
        if not roles:
            del edge['relationship_nature']
        if ident == 'L9':
            edge['relationship_nature'] = 'household'
        links.append(edge)
    plan['tree_focus'] = {'parent_sides': {'L1': 'father', 'L3': 'mother'}}
    plan['sections'][0]['link_ids'].extend(['L6', 'L7'])
    for file, rows in [('family_report.json', plan), ('data/people.json', people), ('data/links.json', links)]:
        (root / file).write_text(json.dumps(rows), encoding='utf-8')
    pdf = build(root, 'family_report.json', 'exports/focus', FONT)
    return pdf.parent / 'index.html'


@unittest.skipUnless(FONT and importlib.util.find_spec('reportlab'), 'Потрібні ReportLab і TTF.')
class FocusEditionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.page = synthetic_edition(Path(tmp.name) / 'research')

    def test_edition_omits_unreferenced_links(self):
        html = self.page.read_text()
        self.assertIn('id="family-focus"', html)
        self.assertNotIn('Вигадана особа 9', html)
        self.assertIn('Вигадана особа 8', html)
        self.assertEqual(html.count('<polyline '), 3)
        self.assertTrue((self.page.parent / 'tree.pdf').is_file())

    @unittest.skipUnless(importlib.util.find_spec('playwright'), 'Потрібні Playwright і локальний Chromium.')
    def test_local_navigation(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            if not Path(pw.chromium.executable_path).exists():
                self.skipTest('Потрібен локальний Chromium.')
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(offline=True, reduced_motion='reduce')
            page.set_default_timeout(4000)
            page.goto(self.page.as_uri())
            view = page.locator('#family-focus')
            view.locator('summary').press('Enter')
            for width in [320, 390, 1200]:
                page.set_viewport_size({'width': width, 'height': 800})
                self.assertTrue(view.evaluate('(el) => el.scrollWidth <= el.clientWidth'))
                mother, father = view.locator('.ff-branch').all()
                self.assertIn('P3', mother.inner_text())
                self.assertIn('P2', father.inner_text())
                self.assertLess(mother.bounding_box()['x'], father.bounding_box()['x'])
                center = view.locator('.ff-current').bounding_box()
                self.assertAlmostEqual(center['x'] + center['width'] / 2, width / 2, delta=1)
            self.assertEqual(view.locator('.ff-card').count(), 4)
            self.assertIn('L7', view.locator('.ff-ref').inner_text())
            self.assertEqual(view.locator('.ff-card.ff-working').count(), 1)
            view.locator('button').filter(has_text='P6').click()
            self.assertEqual(view.locator('.ff-route').count(), 1)
            self.assertIn('P1', view.locator('.ff-route').inner_text())
            view.locator('.ff-trail button').first.click()
            father.locator('button').press('Enter')
            self.assertIn('P2', view.locator('.ff-current:focus').inner_text())
            self.assertEqual(view.locator('.ff-route').count(), 1)
            self.assertEqual(view.locator('.ff-below button').count(), 1)
            self.assertEqual(view.locator('div.ff-group').filter(has_text='Шлюби').locator('button').count(), 2)
            self.assertIn('L1', view.locator('.ff-trail .ff-working').inner_text())
            view.locator('button').filter(has_text='P10').click()
            self.assertIn('контекстний', view.locator('.ff-note').inner_text())
            view.locator('.ff-trail button').first.click()
            self.assertIn('P1', view.locator('.ff-current').inner_text())
            anchor = view.locator('.ff-ref a')
            href = anchor.get_attribute('href')
            anchor.click()
            self.assertTrue(page.url.endswith(href))
            self.assertEqual(page.locator(href).count(), 1)
            other = synthetic_edition(self.page.parents[3] / 'groups', extra_groups=True)
            page.goto(other.as_uri())
            view.locator('summary').press('Enter')
            self.check_shared_ancestor(view)
            self.check_disconnected_groups(view)
            browser.close()

    def check_shared_ancestor(self, view):
        for branch, first, second in [('Мати', 'L3', 'L11'), ('Батько', 'L1', 'L10')]:
            view.locator('.ff-branch').filter(has_text=branch).locator('button').click()
            view.locator('.ff-card button').filter(has_text='P11').click()
            self.assertIn('P11', view.locator('.ff-current').inner_text())
            self.assertEqual([label.split()[0] for label in view.locator('.ff-trail a').all_inner_texts()],
                             [first, second])
            self.assertEqual(view.locator('.ff-trail .ff-working').count(), int(first == 'L1'))
            self.assertEqual(view.locator('.ff-route').count(), 1)
            self.assertIn(second, view.locator('.ff-route').inner_text())
            view.locator('.ff-trail button').first.click()

    def check_disconnected_groups(self, view):
        groups = view.locator('.ff-groups button')
        self.assertEqual(groups.count(), 2)
        self.assertEqual(view.locator('.ff-card button').filter(has_text='P8').count(), 0)
        self.assertEqual(groups.filter(has_text='P15').count(), 0)
        groups.filter(has_text='P8').press('Enter')
        self.assertIn('P8', view.locator('.ff-current').inner_text())
        self.assertEqual(view.locator('.ff-trail a, .ff-route').count(), 0)
        self.assertIn('L7', view.locator('.ff-ref').inner_text())
        view.locator('.ff-card button').filter(has_text='P12').click()
        self.assertIn('L12', view.locator('.ff-trail a').inner_text())
        self.assertIn('L14', view.locator('.ff-ref').inner_text())
        groups.filter(has_text='P13').click()
        self.assertEqual(view.locator('.ff-trail a, .ff-route').count(), 0)
        self.assertIn('P14', view.locator('.ff-card.ff-working').inner_text())
        view.get_by_role('button', name='До початкової особи').click()
        self.assertIn('P1', view.locator('.ff-current').inner_text())
        self.assertEqual(view.locator('.ff-trail a, .ff-route, .ff-note').count(), 0)
