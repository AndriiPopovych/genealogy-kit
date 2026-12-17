"""Синтетичні перевірки шкали збігу; жодних родинних даних."""
import copy,json,shutil,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tools'))
from validate_registry import Validator
from affected_records import affected
class MatchGradeTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)/'fixture';shutil.copytree(ROOT/'examples/synthetic',self.root)
 def tearDown(self):self.tmp.cleanup()
 def data(self,f):return json.loads((self.root/'data'/f).read_text())
 def save(self,f,v):(self.root/'data'/f).write_text(json.dumps(v,ensure_ascii=False))
 def save_lines(self,f,rows):(self.root/'data'/f).write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in rows))
 def lines(self,f):return [json.loads(x) for x in (self.root/'data'/f).read_text().splitlines() if x.strip()]
 def run_v(self):v=Validator(self.root);code=v.run();return code,{x['code']:x['level'] for x in v.issues}
 def rejected(self,**extra):
  a=self.data('links.json');b=copy.deepcopy(a[0]);b.update(id='L9',status='rejected',**extra);a.append(b);self.save('links.json',a)
 def test_existing_rejected_without_kind_only_warns(self):
  self.rejected();code,issues=self.run_v();self.assertEqual(code,0);self.assertEqual(issues.get('rejection_kind'),'warning')
 def test_soft_rejection_is_error(self):
  # Умовно: рік народження за віком у двох вигаданих документах різниться на два роки.
  self.rejected(rejection_kind='hard_contradiction',match_grade='likely',field_matches=[{'field':'birth_year','record_value':'2001','expected_value':'2003','delta_years':2,'agreement':'hard_mismatch'}])
  code,issues=self.run_v();self.assertEqual(code,1);self.assertIn('soft_rejection',issues);self.assertEqual(issues.get('drift_called_hard'),'warning')
 def test_explained_drift_is_silent(self):
  a=self.data('links.json');a[0].update(match_grade='likely',field_matches=[{'field':'age','delta_years':2,'agreement':'hard_mismatch','note':'Умовно: інша дата події підтверджена окремо'}]);self.save('links.json',a)
  code,issues=self.run_v();self.assertEqual(code,0,issues);self.assertNotIn('drift_called_hard',issues)
 def test_hard_contradiction_needs_evidence(self):
  self.rejected(rejection_kind='hard_contradiction',hard_contradictions=[{'kind':'impossible_age','evidence_refs':[],'note':'Умовно'}])
  code,issues=self.run_v();self.assertEqual(code,1);self.assertIn('hard_evidence',issues)
 def test_hard_rejection_passes(self):
  self.rejected(rejection_kind='hard_contradiction',match_grade='unlikely',hard_contradictions=[{'kind':'died_before_event','evidence_refs':[{'type':'C','id':'C1'}],'note':'Умовна смерть до умовної події'}])
  code,issues=self.run_v();self.assertEqual(code,0,issues);self.assertNotIn('soft_rejection',issues)
 def test_likely_rejected_without_kind_is_error(self):
  self.rejected(match_grade='likely');code,issues=self.run_v();self.assertEqual(code,1);self.assertIn('soft_rejection',issues)
 def test_duplicate_needs_target(self):
  self.rejected(rejection_kind='duplicate');self.assertIn('duplicate_of',self.run_v()[1])
  a=self.data('links.json');a[-1]['duplicate_of']='L1';self.save('links.json',a);self.assertEqual(self.run_v()[0],0)
 def test_soft_premise_warns(self):
  self.rejected(rejection_kind='hard_contradiction',hard_contradictions=[{'kind':'different_proven_parents','evidence_refs':[{'type':'L','id':'L1'}],'note':'Спирається на робочий зв’язок'}])
  code,issues=self.run_v();self.assertEqual(code,0);self.assertEqual(issues.get('soft_premise'),'warning')
 def test_grade_conflicts(self):
  a=self.data('links.json');a[0].update(match_grade='most_likely',field_matches=[{'field':'surname','agreement':'hard_mismatch','note':'Інше прізвище в обох записах'}]);self.save('links.json',a)
  self.assertIn('grade_conflict',self.run_v()[1])
  a[0].update(status='supported',match_grade='unlikely',field_matches=[]);self.save('links.json',a);self.assertIn('grade_status',self.run_v()[1])
 def test_name_form_hard_needs_note(self):
  a=self.data('links.json');a[0].update(match_grade='likely',field_matches=[{'field':'patronymic','agreement':'hard_mismatch'}]);self.save('links.json',a)
  code,issues=self.run_v();self.assertEqual(code,0);self.assertEqual(issues.get('name_called_hard'),'warning')
 def test_search_hits(self):
  rows=self.lines('searches.jsonl')
  rows[0]['hits']=[{'as_written':'умовний рядок індексу','match_grade':'likely','disposition':'kept_in_search'},{'as_written':'інший рядок','match_grade':'unlikely','disposition':'rejected_hard'}]
  self.save_lines('searches.jsonl',rows);code,issues=self.run_v()
  self.assertEqual(code,1);self.assertEqual(issues.get('unregistered_hit'),'warning');self.assertIn('soft_rejection',issues)
  rows[0]['hits'][1]['hard_contradiction']='Умовно: народжений через 30 років після очікуваного';rows[0]['hits'][0].update(disposition='registered',record_refs=[{'type':'C','id':'C1'}])
  self.save_lines('searches.jsonl',rows);self.assertEqual(self.run_v()[0],1)
  rows[0]['hits'][1]['locator']='вигаданий рядок 7'
  self.save_lines('searches.jsonl',rows);self.assertEqual(self.run_v()[0],0)
 def test_duplicate_requires_same_kind_people_and_roles(self):
  self.rejected(rejection_kind='duplicate',duplicate_of='L1')
  a=self.data('links.json')
  for edit in [dict(kind='spouses'),dict(person_ids=['P1','P5'],roles={'parent':'P5','child':'P1'}),
               dict(roles={'parent':'P1','child':'P2'}),dict(relationship_nature='adoptive')]:
   with self.subTest(edit=edit):
    self.save('links.json',a[:-1]+[dict(a[-1],**edit)])
    self.assertEqual(self.run_v()[1].get('duplicate_mismatch'),'error')
  a[-1]['person_ids'].reverse()
  self.save('links.json',a);self.assertEqual(self.run_v()[0],0)
 def test_duplicate_self_cycle_and_wrong_status(self):
  self.rejected(rejection_kind='duplicate',duplicate_of='L9')
  self.assertEqual(self.run_v()[1].get('self_reference'),'error')
  a=self.data('links.json');a[-1]['duplicate_of']='L1'
  a[0].update(status='rejected',rejection_kind='duplicate',duplicate_of='L9')
  self.save('links.json',a);self.assertEqual(self.run_v()[1].get('cycle'),'error')
  a[0].update(status='candidate');self.save('links.json',a)
  self.assertEqual(self.run_v()[1].get('rejection_kind'),'error')
  del a[0]['rejection_kind'];self.save('links.json',a)
  self.assertEqual(self.run_v()[1].get('duplicate_of'),'error')
 def test_rejected_hit_has_explanation_and_traceable_origin(self):
  rows=self.lines('searches.jsonl')
  hit=dict(as_written='Умовний рядок',match_grade='unlikely',disposition='rejected_hard',
           hard_contradiction='В акті названо обох осіб окремо')
  for bad in [dict(),dict(locator='?'),dict(locator='n/a'),dict(locator='рядок 8',hard_contradiction='?'),
              dict(locator='рядок 8',hard_contradiction='не наш'),dict(evidence_refs=[]),
              dict(evidence_refs=[{'type':'C','id':'missing'}]),dict(evidence_refs=[{'type':'P','id':'P1'}])]:
   with self.subTest(bad=bad):
    rows[0]['hits']=[dict(hit,**bad)];self.save_lines('searches.jsonl',rows)
    self.assertEqual(self.run_v()[0],1)
  rows[0]['hits']=[dict(hit,evidence_refs=[{'type':'C','id':'C1'}])]
  self.save_lines('searches.jsonl',rows);self.assertEqual(self.run_v()[0],0)
 def test_self_and_circular_hard_evidence(self):
  self.rejected(rejection_kind='hard_contradiction',hard_contradictions=[
   dict(kind='both_in_one_record',evidence_refs=[dict(type='L',id='L9')],note='Дві окремі особи')])
  self.assertEqual(self.run_v()[1].get('self_reference'),'error')
  a=self.data('links.json');a[-1]['hard_contradictions'][0]['evidence_refs']=[dict(type='L',id='L1')]
  self.save('links.json',a)
  self.assertIn('L:L9',affected(self.root,['L:L1'])['needs_review'])
  a[0].update(status='rejected',rejection_kind='hard_contradiction',
              hard_contradictions=[dict(kind='other',evidence_refs=[dict(type='L',id='L9')],note='Умовна суперечність')])
  self.save('links.json',a);self.assertEqual(self.run_v()[1].get('cycle'),'error')
  del a[0]['hard_contradictions'];a[0].update(status='candidate',rejection_kind=None)
  self.save('links.json',a);claims=self.data('claims.json')
  claims[0]['depends_on']=[dict(type='L',id='L9')];self.save('claims.json',claims)
  self.assertEqual(self.run_v()[1].get('cycle'),'error')
 def test_nested_grade_and_legacy_form_are_exclusive(self):
  a=self.data('links.json')
  a[0]['match']=dict(grade='likely',agrees=['Місце збігається'],differs=['Вік приблизний'])
  self.save('links.json',a);self.assertEqual(self.run_v(),(0,{}))
  a[0]['match_grade']='unlikely';self.save('links.json',a)
  self.assertEqual(self.run_v()[1].get('alias_conflict'),'error')
  del a[0]['match_grade']
  for bad in [None, {}, {'grade':'certain'}, {'grade':'exact','agrees':'так'}, {'grade':'likely','differs':[' ']}]:
   with self.subTest(bad=bad):
    a[0]['match']=bad;self.save('links.json',a);self.assertEqual(self.run_v()[0],1)
 def test_nested_hit_without_date_preserves_input(self):
  rows=self.lines('searches.jsonl')
  hit=dict(as_written='Неповний запис',match=dict(grade='unlikely',differs=['Інше написання']),disposition='kept_in_search')
  rows[0]['hits']=[hit];self.save_lines('searches.jsonl',rows)
  self.assertEqual(self.run_v(),(0,{}));self.assertEqual(self.lines('searches.jsonl'),rows)
  hit.update(disposition='registered',record_refs=[dict(type='S',id='S1')])
  self.save_lines('searches.jsonl',rows);self.assertEqual(self.run_v()[0],1)
 def test_hard_evidence_requires_specific_record_and_note(self):
  self.rejected(rejection_kind='hard_contradiction',hard_contradictions=[
   dict(kind='other',evidence_refs=[dict(type='P',id='P1')],note='Умовна суперечність')])
  self.assertEqual(self.run_v()[1].get('hard_evidence'),'error')
  a=self.data('links.json');a[-1]['hard_contradictions'][0].update(evidence_refs=[dict(type='C',id='C1')],note='?')
  self.save('links.json',a);self.assertEqual(self.run_v()[0],1)
 def test_grade_is_not_sufficient_for_rejection(self):
  self.rejected(match=dict(grade='unlikely',differs=['Інше закінчення прізвища']))
  self.assertEqual(self.run_v()[1].get('soft_rejection'),'error')
 def test_malformed_field_is_local_error(self):
  a=self.data('links.json');a[0].update(field_matches=[dict(field=[],agreement='hard_mismatch')])
  self.save('links.json',a);code,issues=self.run_v();self.assertEqual(code,1);self.assertNotIn('shape',issues)
 def test_hit_evidence_triggers_review_and_detects_cycle(self):
  rows=self.lines('searches.jsonl')
  hit=dict(as_written='Умовний рядок',match=dict(grade='unlikely'),disposition='rejected_hard',
           hard_contradiction='Підписи двох різних осіб',evidence_refs=[dict(type='C',id='C1')])
  rows[0]['hits']=[hit];self.save_lines('searches.jsonl',rows)
  self.assertIn('SEARCH:'+rows[0]['id'],affected(self.root,['C:C1'])['needs_review'])
  claims=self.data('claims.json');claims[0]['depends_on']=[dict(type='SEARCH',id=rows[0]['id'])]
  self.save('claims.json',claims);self.assertEqual(self.run_v()[1].get('cycle'),'error')
 def test_dependencies_still_follow_derivative_sources_without_changing_old_cycles(self):
  links=self.data('links.json')
  links[0].update(claim_ids=['C4'],depends_on=[dict(type='L',id='L2')])
  links[1].update(depends_on=[dict(type='L',id='L1')]);self.save('links.json',links)
  self.assertEqual(self.run_v(),(0,{}));self.assertIn('L:L1',affected(self.root,['S:S2'])['needs_review'])
if __name__=='__main__':unittest.main()
