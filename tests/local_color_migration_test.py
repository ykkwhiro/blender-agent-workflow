"""Actual same-ref local color and existing legacy read-lock migration."""
import json,subprocess,sys,unittest
from local_color_dispatch_test import LocalColor
from studio.api import data,jsonfile,sha
from studio.durable import provider_receipt
from datetime import datetime,UTC
from studio.project import Project
from pathlib import Path
from dispatch_delta import ROOT
class Migration(LocalColor):
 def run_migrate(self,target,*opts,fail=None):
  r=subprocess.run([sys.executable,'-m','studio.additive_migration','--source',str(self.config),'--target',str(target),*opts],cwd=ROOT,env=self.env,capture_output=True,text=True,timeout=300)
  out=json.loads(r.stdout);self.assertEqual(r.returncode,2 if fail else 0,(out,r.stderr))
  if fail:self.assertIn(fail,out['error'])
  return out
 def test_drained_migration(self):
  cfg=jsonfile(self.config);policy=cfg['model']['dynamic_v1'];policy.pop('local_color_locks');policy.pop('max_color_edit');cfg['model']['resources']['hair'].pop('read_resources',None);cfg['model']['resources']['hair'].pop('read_meshes',None);identity=Project(cfg).identity;cfg['durable_endpoints_v1']={'durable-fixture-research':dict(project=identity,role='research',thread='fixture-chat',enabled=True)}
  self.config.write_bytes(data(cfg));self.project=Project(cfg)
  # Existing ready broad color scope must be explicitly re-planned, not
  # silently claimed in the new fine-grained lane.
  a=self.cmd('tick',{'allowed_roles':['research']});job=a['job_id'];issue=a['job']['issue'];claim=next(r for r in self.cmd('queue')['active_jobs'] if r['job']==job)
  st=self.cmd('durable-start',dict(project=identity,actor='durable-fixture-research',job=job,claim_seq=claim['claim_seq'],claim_receipt=claim['claim_receipt']))
  binding={k:st['durable_launch'][k] for k in ('project','actor','job','attempt','endpoint','start_receipt')};ev=sha(data(['fixture',job,'terminal']))
  ob=dict(binding,state='terminal',turn='fixture-completed',outcome='completed',provider_evidence=ev,provider_receipt=provider_receipt(binding,'terminal','fixture-completed','completed',ev),observed_at=datetime.now(UTC).isoformat())
  self.cmd('durable-observe',ob);self.cmd('durable-callback',dict(binding,turn=ob['turn'],provider_receipt=ob['provider_receipt'],operation='finish',payload=dict(comparison=a['job']['comparison'],verdict='different',reason='fixture',reference='fixture',method='broad legacy color',scope=['whole_color'],operation_types=['color'])))
  q=self.cmd('queue');old_identity=self.project.identity;old_callback=self.cmd('durable-status')['endpoints'][0]['callback']
  basis=self.root/'basis.json';basis.write_bytes(data(self.base));policy_file=self.root/'new-policy.json';policy_file.write_bytes(data(dict(policy,meshes=list(policy['meshes']),local_color_locks=True,max_color_edit=24)))
  target1=self.root/'dynamic-prepared.json';target=self.root/'registered-prepared.json';sel=self.root/'selectors.json';sel.write_bytes(data({'hair':dict(type='legacy_curve_point',data='Independent hair',upgrade_reads=True)}))
  for script,args in [('dynamic_prepare.py',[self.config,basis,policy_file,target1]),('block_prepare.py',[target1,basis,sel,target])]:
   r=subprocess.run(['blender','-b','-t','1','--disable-autoexec',str(self.root/'seed.blend'),'--python-exit-code','2','-P',str(ROOT/'adapters'/script),'--',*map(str,args)],capture_output=True,text=True,timeout=90);self.assertEqual(r.returncode,0,r.stderr)
  before=(self.root/'db').read_bytes();self.run_migrate(target,fail='DRAIN_LOCAL_COLOR_REPLAN_REQUIRED');self.assertEqual((self.root/'db').read_bytes(),before)
  self.cmd('retry',dict(issue=issue,seq=q['records'][issue]['seq'],reason='local reservation replan'))
  before=jsonfile(self.root/'db');plan=self.run_migrate(target);self.assertFalse(plan['published']);self.assertEqual(plan['legacy_read_upgrades'],['hair'])
  self.run_migrate(target,'--publish','--expected-plan',plan['plan_sha256'],fail='PAUSE_AND_PIN_REQUIRED')
  result=self.run_migrate(target,'--publish','--old-launcher-stopped','--expected-plan',plan['plan_sha256']);self.assertTrue(result['receipt_verified'])
  self.assertEqual(before['issues'],jsonfile(self.root/'db')['issues']);self.cmd('queue',fail='CONFIG_MISMATCH')
  self.config=target;self.project=Project(jsonfile(target));self.assertNotEqual(self.project.identity,old_identity)
  self.assertEqual(self.cmd('queue')['basis'],self.base)
  self.assertEqual(self.project.cfg['durable_endpoints_v1']['durable-fixture-research'],dict(cfg['durable_endpoints_v1']['durable-fixture-research'],project=self.project.identity))
  self.assertEqual(self.cmd('durable-status')['endpoints'][0]['callback'],old_callback)
  self.assertTrue(self.project.model['dynamic_v1']['local_color_locks'])
  self.assertIn('block:material:Hair shader',self.project.model['resources']['hair']['read_resources']);self.assertIn('Head',self.project.model['resources']['hair']['read_meshes'])
  # Every pre-existing selector, except exact additive read proof, is retained.
  self.assertEqual(cfg['scopes'],self.project.scopes)
  self.research_plan(self.req(0));w=self.cmd('tick');self.assertEqual(w['job']['dynamic_plan']['version'],2)
  self.assertTrue(self.start_worker(w,'local-new')['grant'])
  print('Drained same-ref local-color upgrade: old ready broad plan refused before write, explicit replan, exact checked local+legacy config, CAS publication, old writer fenced, new local grant PASS',flush=True)
if __name__=='__main__':unittest.main(defaultTest=['Migration.test_drained_migration'],verbosity=2)
