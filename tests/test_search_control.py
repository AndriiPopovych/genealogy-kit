"""Коли порожня відповідь справді обмежує пошук."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from validate_registry import Validator


class SearchControlTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "fixture"
        shutil.copytree(ROOT / "examples/synthetic", self.root)
        self.log = self.root / "data/searches.jsonl"
        self.row = json.loads(self.log.read_text().splitlines()[0])
        self.coverage = self.row.pop("coverage_parts")
        self.control = dict(query="умовна книга, відомий запис", expected=1,
                            observed=1, checked_at="2001-02-03")

    def check(self, *, status="searched_no_match", code=0, **values):
        row = dict(self.row, access_status=status, **values)
        self.log.write_text(json.dumps(row) + "\n")
        original = self.log.read_bytes()
        v = Validator(self.root)
        self.assertEqual(v.run(), code, v.issues)
        self.assertEqual(original, self.log.read_bytes())
        return {x["code"] for x in v.issues}

    def test_missing_reference_invalidates_negative_even_with_coverage(self):
        control = dict(self.control, observed=0)
        for args in ({}, {"coverage_parts": self.coverage}):
            self.assertIn("failed_control", self.check(code=1, positive_control=control, **args))
        self.assertFalse(self.check(status="method_failed", positive_control=control))

    def test_partial_control_and_invalid_shapes(self):
        self.assertIn("failed_control", self.check(
            code=1, positive_control=dict(self.control, expected=2)))
        for bad in (True, None, [], {}, " ", dict(self.control, observed=-1),
                    dict(self.control, observed=True), dict(self.control, expected=0),
                    dict(self.control, checked_at="2001-02-29"), dict(self.control, query=" ")):
            with self.subTest(bad=bad):
                self.assertIn("control_shape", self.check(code=1, positive_control=bad))

    def test_coverage_or_success_or_legacy(self):
        self.assertFalse(self.check(coverage_parts=self.coverage))
        self.assertFalse(self.check(positive_control=self.control))
        self.assertFalse(self.check(positive_control="контроль пройдено"))
        self.assertIn("negative_scope", self.check())
        self.assertIn("negative_scope", self.check(coverage_parts=[]))
        self.assertFalse(self.check(status="access_blocked"))
        self.assertIn("access_coverage", self.check(
            status="access_blocked", coverage_parts=self.coverage, code=1))

    def test_legacy_coverage_remains_readable(self):
        self.assertFalse(self.check(positive_control=dict(
            self.control, checked_at="2001-02-03T12:00:00Z")))
        self.assertIn("negative_scope", self.check(coverage_parts=[dict(
            self.coverage[0], fields=[])]))

    def test_failed_control_never_inflates_review_totals(self):
        from research_metrics import metrics, coverage, load
        people = load(self.root)['people']
        source = dict(id='S2', archive_locator=dict(archive='A', fond='1', inventory='1', file='1'))
        row = dict(self.row, gaps=[], coverage_parts=self.coverage)
        self.assertEqual(metrics(people, [], [source], [row], 'P1')['reviewed_archive_cases'], 1)
        self.assertEqual(coverage([row])['known_units']['visual'], {'frame': 2})
        row.update(access_status='method_failed', positive_control=dict(self.control, observed=0))
        self.assertFalse(coverage([row])['known_units']['visual'])
        self.assertIsNone(metrics(people, [], [source], [row], 'P1')['reviewed_archive_cases'])
