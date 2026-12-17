"""Синтетичні перевірки походження доказів і виправлень; жодних родинних даних."""
import copy,json,shutil,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tools'))
from validate_registry import Validator
class EvidenceTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)/'fixture';shutil.copytree(ROOT/'examples/synthetic',self.root)
 def tearDown(self):self.tmp.cleanup()
 def data(self,f):return json.loads((self.root/'data'/f).read_text())
 def save(self,f,v):(self.root/'data'/f).write_text(json.dumps(v,ensure_ascii=False))
 def save_lines(self,f,rows):(self.root/'data'/f).write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in rows))
 def lines(self,f):return [json.loads(x) for x in (self.root/'data'/f).read_text().splitlines() if x.strip()]
 def run_v(self):v=Validator(self.root);code=v.run();return code,{x['code']:x['level'] for x in v.issues}
 def test_supported_without_record_warns_only(self):
  s=self.data('sources.json');c=self.data('claims.json');src={x['id']:x for x in s}[{x['id']:x for x in c}['C1']['source_id']];src['kind']='tree_assertion';self.save('sources.json',s)
  a=self.data('links.json');a[0].update(status='supported',claim_ids=['C1']);self.save('links.json',a)
  code,issues=self.run_v();self.assertEqual(code,0);self.assertEqual(issues.get('supported_without_record'),'warning')
  a[0]['independence_note']='Умовно: дві незалежні розповіді різних гілок';self.save('links.json',a);self.assertNotIn('supported_without_record',self.run_v()[1])
  src['kind']='original_record';self.save('sources.json',s);del a[0]['independence_note'];self.save('links.json',a);self.assertNotIn('supported_without_record',self.run_v()[1])
 def test_change_hygiene(self):
  rows=self.lines('corrections.jsonl');r=copy.deepcopy(rows[0]);r.update(id='CHANGE9',field='status/basis',author_role='verifier',change_group='G1');rows.append(r);self.save_lines('corrections.jsonl',rows)
  self.assertEqual(self.run_v()[1].get('composite_field'),'warning')
  rows[-1]['change_group']=[];self.save_lines('corrections.jsonl',rows);self.assertEqual(self.run_v()[0],1)
 def test_status_change_without_evidence_warns(self):
  rows=self.lines('corrections.jsonl');r=copy.deepcopy(rows[0]);r.update(id='CHANGE9',field='status',author_role='verifier');r['evidence_refs']=[];rows.append(r);self.save_lines('corrections.jsonl',rows)
  code,issues=self.run_v();self.assertEqual(code,0,issues);self.assertEqual(issues.get('change_evidence'),'warning')
  rows[-1]['evidence_refs']=[{'type':'C','id':'C3'}];self.save_lines('corrections.jsonl',rows);self.assertNotIn('change_evidence',self.run_v()[1])
 def test_author_role_is_checked(self):
  rows=self.lines('corrections.jsonl');r=copy.deepcopy(rows[0]);r.update(id='CHANGE9',author_role='verifier',change_group='G1');rows.append(r);self.save_lines('corrections.jsonl',rows)
  v=Validator(self.root);self.assertEqual(v.run(),0,v.issues);self.assertFalse([x for x in v.issues if x['location'].endswith('.author_role')])
  rows[-1]['author_role']='reviewer';self.save_lines('corrections.jsonl',rows)
  v=Validator(self.root);self.assertEqual(v.run(),1)
  bad=[x for x in v.issues if x['location'].endswith('.author_role')];self.assertEqual([(x['code'],x['level']) for x in bad],[('enum','error')])
 def supported(self,claims,**changes):
  links=self.data('links.json');links[0].update(status='supported',claim_ids=claims,**changes)
  self.save('links.json',links)
 def messages(self,code):
  v=Validator(self.root);self.assertEqual(v.run(),0,v.issues)
  return [x['message'] for x in v.issues if x['code']==code and x['level']=='warning']
 def test_original_and_index_identify_common_record(self):
  self.supported(['C2','C4'])
  before=(self.root/'data/links.json').read_bytes()
  warnings=self.messages('dependent_sources');self.assertEqual(len(warnings),1)
  self.assertIn('S2, S4',warnings[0]);self.assertIn('джерело S2',warnings[0])
  self.assertEqual(before,(self.root/'data/links.json').read_bytes())
 def test_indirect_copies_name_ancestor_even_with_note(self):
  sources=self.data('sources.json')
  sources.append(dict(sources[3],id='S7',kind='research_report',derived_from_source_ids=['S4']))
  self.save('sources.json',sources);claims=self.data('claims.json')
  claims.append(dict(claims[3],id='C9',source_id='S7'));self.save('claims.json',claims)
  self.supported(['C4','C9'],independence_note='Окреме читання того самого акта')
  warnings=self.messages('dependent_sources');self.assertEqual(len(warnings),1)
  self.assertIn('S4, S7',warnings[0]);self.assertIn('джерело S2',warnings[0])
 def test_single_record_distinct_records_and_multiple_claims(self):
  for ids in (['C2'],['C4'],['C2','C5'],['C2','C3']):
   with self.subTest(ids=ids):
    self.supported(ids);self.assertEqual(self.run_v(),(0,{}))
 def test_indirect_note_and_shared_nonrecord_origin(self):
  sources=self.data('sources.json');sources[3]['derived_from_source_ids']=['S1']
  self.save('sources.json',sources)
  self.supported(['C4'],independence_note='   ')
  self.assertIn('S1',self.messages('supported_without_record')[0])
  self.supported(['C1','C4'],independence_note='Походження підтверджено окремим описом')
  self.assertEqual(self.messages('supported_without_record'),[])
  self.assertEqual(len(self.messages('dependent_sources')),1)
 def test_cycle_warns_without_inferring_independence(self):
  sources=self.data('sources.json');sources[1]['derived_from_source_ids']=['S4']
  self.save('sources.json',sources);self.supported(['C2'])
  self.assertIn('S2',self.messages('source_cycle')[0])
 def test_working_status_unchanged(self):
  links=self.data('links.json');links[0].update(claim_ids=['C1'])
  self.save('links.json',links);self.assertEqual(self.run_v(),(0,{}))
if __name__=='__main__':unittest.main()
