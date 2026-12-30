"""Actual native process continuation, isolated spool; dispatcher responses mocked."""
import json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio.project import load
from studio.api import data
from launcher.component_host import Host

class PlanningHost(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.root=Path(self.tmp.name);cfg=load().cfg;cfg['model']['root']=str(self.root)
  c=self.root/'config.json';c.write_bytes(data(cfg));s=self.root/'actor.py';self.marker=self.root/'calls'
  s.write_text('import sys,json;from pathlib import Path;p=json.load(sys.stdin);f=Path(sys.argv[1]);f.write_text(f.read_text()+"\\n"+json.dumps(p) if f.exists() else json.dumps(p));j=p["job"];print(json.dumps({"prepare":{"reference":"ref","method":"plan","scope":["panel_left"],"operation_types":["whole_blend"]}} if j.get("planning") else {"result":"edit"}))')
  self.host=Host(c,{'worker':[sys.executable,str(s),str(self.marker)]})
  self.job={'job':'fixture-job','role':'worker','planning':True,'allow_edit':False,'scope':[],'branch':None,'expected_seq':2,'basis':{'commit':'base'},'comparison':'fixed'}
  self.start={'run':True,'job':self.job,'grant':None}
  self.prepared={'job_id':'fixture-job','state':'running','launch':False,'run':False,'edit_ready':True,'grant':'verified','scope':['panel_left'],'job':{'job':'fixture-job','role':'worker','allow_edit':True,'scope':['panel_left']}}
 def run_first(self,response):
  self.host.dispatch=Mock(side_effect=[self.start,response,{'poll':True}]);self.host.launch({'job':self.job});self.host.jobs['fixture-job']['process'].wait(timeout=10)
 def test_two_turn(self):
  self.run_first(self.prepared);self.host.reap();self.host.jobs['fixture-job']['process'].wait(timeout=10);self.host.reap()
  calls=[json.loads(l) for l in self.marker.read_text().splitlines()]
  self.assertEqual(len(calls),2);self.assertIsNone(calls[0]['grant']);self.assertEqual(calls[1]['grant'],'verified')
  self.assertEqual(calls[0]['thread'],calls[1]['thread']);self.assertEqual(calls[0]['job']['job'],calls[1]['job']['job'])
  self.assertEqual([c.args[0] for c in self.host.dispatch.call_args_list],['start','prepare-worker','finish']);self.assertFalse(list(self.host.spool.iterdir()))
 def test_malformed_grant_preserves_spool(self):
  self.run_first(self.prepared|{'grant':None})
  with self.assertRaisesRegex(ValueError,'RESERVATION_NOT_CONFIRMED'):self.host.reap()
  self.assertEqual(len(self.marker.read_text().splitlines()),1)
  self.assertEqual(len(self.host.dispatch.call_args_list),2)
  folder=next(self.host.spool.iterdir());self.assertTrue((folder/'input.json').is_file());self.assertIn('prepare',json.loads((folder/'result.json').read_text()))
 def test_uncertain_transport_preserves_spool(self):
  self.run_first(ValueError('uncertain'))
  with self.assertRaisesRegex(ValueError,'uncertain'):self.host.reap()
  self.assertEqual(len(self.marker.read_text().splitlines()),1);self.assertTrue(list(self.host.spool.iterdir()))

if __name__=='__main__':unittest.main(verbosity=2)
