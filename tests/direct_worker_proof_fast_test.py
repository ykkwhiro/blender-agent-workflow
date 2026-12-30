import unittest
from types import SimpleNamespace
from research_guard_rehearsal_test import ResearchGuard
from studio.project import Project
from rehearsal_store import Rehearsal
from studio.dispatch import Queue
from studio.issue_store import decode

class Fast(ResearchGuard):
 def setUp(self):
    super().setUp();self.project=Project(self.project.cfg|{'direct_worker_v1':True})
    self.store=Rehearsal(self.path,self.project)
    self.store.delta=lambda:SimpleNamespace(preflight=lambda basis:None)
    self.store.api=lambda *a,**kw:None;self.store.model.verify_source=lambda *a,**kw:None
    a=self.call('tick');who={'job':a['job_id'],'thread':'inspector'}
    self.call('start',**who);self.call('finish',**(who|{'findings':[]}))
 def planning(self):
    a=self.call('tick');self.assertTrue(a['job']['planning'])
    who={'job':a['job_id'],'thread':'planner'}
    j=self.call('start',**who)['job']
    return who|{k:j[k] for k in ('expected_seq','basis','comparison')}|{'reference':'fixture','method':'local correction','scope':['left'],'operation_types':['mesh_vertex']}
 def delete(self):
    i=self.store.state['issues']['10']
    c=next(c for c in i['notes'] if c['body'].startswith(self.project.record_marker) and decode(c['body'],self.project).get('role')=='screen' and decode(c['body'],self.project).get('event')=='finish')
    i['notes'].remove(c);i['comments']-=1;self.store.save()
 def test_deleted(self):
    self.issue(10,'[高] subject','screen source');self.screen();p=self.planning();self.delete()
    with self.assertRaisesRegex(ValueError,'SCREEN_RETRY_PROOF_INVALID'):self.call('prepare-worker',**p)
    print('PASS missing historical screen receipt rejects reservation')
 def test_recurrence(self):
    self.issue(1,'[低] original','source');self.store.state['issues']['1']['state']='closed';self.store.save()
    self.issue(10,'[高] recurrence','source');self.screen('1');p=self.planning()
    self.store.state['issues']['1']['state']='open';self.store.save()
    out=self.call('prepare-worker',**p);q=Queue(self.store)
    print('RECURRENCE',out.get('state'),[o for o in q.options if o['issue']=='10'])
    self.assertEqual(out.get('state'),'discovered')
 def test_strict_new_duplicate(self):
    self.issue(10,'[高] subject','source ticket OTHER-1');self.screen();p=self.planning()
    self.issue(2,'[中] duplicate','source ticket OTHER-1');self.screen('10')
    out=self.call('prepare-worker',**p);print('STRICT_NEW',out.get('state'),out.get('edit_ready'),bool(out.get('grant')))
    self.assertFalse(out.get('edit_ready') and out.get('grant'))
 def test_strict_foreign(self):
    self.issue(10,'[高] subject','source ticket OTHER-1');self.screen();p=self.planning()
    with self.assertRaisesRegex(ValueError,'PLANNING_UNVERIFIED_DEPENDENCY'):
      self.call('prepare-worker',**(p|{'method':'use ticket OTHER-999 for plan'}))
    print('PASS strict unknown new citation refuses grant')
 def test_strict_ambiguous_new_explicit_link(self):
    self.issue(10,'[高] subject','source ticket OTHER-1');self.screen();p=self.planning()
    self.issue(2,'[中] late ambiguous','Explicit related #10 and ticket OTHER-2')
    out=self.call('prepare-worker',**p);self.assertEqual(out.get('state'),'screened');self.assertFalse(out.get('edit_ready'));self.assertFalse(out.get('grant'))
    print('PASS strict all-visible hash rejects new ambiguous explicit related arrival')
 def test_linked_unrelated_arrival_allowed(self):
    self.issue(10,'[高] subject','local source');self.screen();p=self.planning()
    self.issue(2,'[中] unrelated','entirely separate symptom')
    out=self.call('prepare-worker',**p);self.assertTrue(out.get('edit_ready'));self.assertTrue(out.get('grant'))
 def test_strict_unchanged_can_reserve(self):
    self.issue(10,'[高] subject','source ticket OTHER-1');self.screen();p=self.planning()
    out=self.call('prepare-worker',**p);self.assertTrue(out.get('edit_ready'));self.assertTrue(out.get('grant'))
 def test_waiting_recurrence_reopen(self):
    self.issue(1,'[低] original','source');self.store.state['issues']['1']['state']='closed';self.store.save()
    self.issue(20,'[高] lock owner','other symptom');self.screen();owner=self.planning();g=self.call('prepare-worker',**owner);self.assertTrue(g['edit_ready'])
    self.issue(10,'[高] recurrence','source');self.screen('1')
    a=self.call('tick');who={'job':a['job_id'],'thread':'wait-planner'};j=self.call('start',**who)['job']
    p=who|{k:j[k] for k in ('expected_seq','basis','comparison')}|{'reference':'fixture','method':'local correction','scope':['left'],'operation_types':['mesh_vertex']}
    out=self.call('prepare-worker',**p);self.assertEqual(out.get('state'),'ready')
    self.store.state['issues']['1']['state']='open';self.store.save()
    q=Queue(self.store);self.assertTrue(any(o['issue']=='10' and o['role']=='screen' for o in q.options))
    self.assertFalse(any(o['issue']=='10' and o['role']=='worker' for o in q.options))
    print('PASS waiting recurrence canonical reopened: screen, no stale worker reservation')
 def test_deleted_before_claim(self):
    self.issue(10,'[高] subject','screen source');self.screen()
    # Screen finish is still current head, but the historical start proof is gone.
    i=self.store.state['issues']['10']
    note=next(c for c in i['notes'] if c['body'].startswith(self.project.record_marker) and decode(c['body'],self.project).get('role')=='screen' and decode(c['body'],self.project).get('event')=='start')
    i['notes'].remove(note);i['comments']-=1;self.store.save()
    out=self.call('tick');self.assertEqual(out.get('event'),'direct_screen_invalid');self.assertFalse(out.get('launch'));self.assertFalse(out.get('run'))
    self.assertEqual(Queue(self.store).options[0]['role'],'screen')
 def test_deleted_after_grant(self):
    self.issue(10,'[高] subject','screen source');self.screen();p=self.planning()
    g=self.call('prepare-worker',**p);self.assertTrue(g['edit_ready']);self.delete()
    who={'job':p['job'],'thread':p['thread'],'grant':g['grant']}
    for action,payload in [('check',{}),('extend',{'scope':['left']}),('finish',{})]:
      with self.assertRaisesRegex(ValueError,'SCREEN_RETRY_PROOF_INVALID'):self.call(action,**(who|payload))
if __name__=='__main__':unittest.main(defaultTest=[f'Fast.{n}' for n in Fast.__dict__ if n.startswith('test_')],verbosity=2)
