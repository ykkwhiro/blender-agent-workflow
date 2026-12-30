"""Independent explicit dependency and receipt safety on real CLI fake REST."""
import unittest
from direct_worker_test import TestDirect
from studio.api import data,jsonfile
from studio.issue_store import decode
from dispatch_drill import fixture

class Independent(TestDirect):
 def edit(self,n,mut):
    db=jsonfile(self.root/'db');mut(db['issues'][str(n)]);(self.root/'db').write_bytes(data(db))
 def add(self,n):
    db=jsonfile(self.root/'db');i=fixture(n);i['user']['login']=self.project.owner
    i['body']=i['body'].replace('isolate factors #202 #101','local fixture')
    db['issues'][str(n)]=i;(self.root/'db').write_bytes(data(db))
 def test_historical_screen_deleted_after_plan_claim(self):
    self.simple_issues([1]);self.screen('proof');who,pin=self.planning('proof')
    def delete(i):
      c=next(c for c in i['notes'] if c['body'].startswith(self.project.record_marker) and decode(c['body'],self.project).get('role')=='screen' and decode(c['body'],self.project).get('event')=='finish')
      i['notes'].remove(c);i['comments']-=1
    self.edit(1,delete)
    result=self.cmd('prepare-worker',self.plan(who,pin,'mat','material'),fail='SCREEN_RETRY_PROOF_INVALID')
    self.assertFalse(result.get('edit_ready') and result.get('grant'),'historical screen proof deleted but grant issued')
    print('PASS historical screen receipt deleted: exact grant refusal',flush=True)
 def test_recurrence_target_reopened(self):
    self.simple_issues([1,2]);self.edit(1,lambda i:i.update(state='closed'))
    n=self.screen('recurrence','same','1');self.assertEqual(n,'2')
    who,pin=self.planning('recurrence');self.edit(1,lambda i:i.update(state='open'))
    result=self.cmd('prepare-worker',self.plan(who,pin,'mat','material'))
    q=self.cmd('queue')
    options=[o for o in q['queue'] if o['issue']=='2']
    print('REOPEN_RECURRENCE',result.get('state'),options,flush=True)
    self.assertEqual(result.get('state'),'discovered')
    self.assertTrue(any(o['role']=='screen' for o in options),'reopened canonical requires screen, not direct planner')
 def test_strict_frozen_cohort_new_direct_duplicate(self):
    self.simple_issues([1]);self.edit(1,lambda i:i.update(body=i['body']+'\nref ticket OTHER-1'))
    self.screen('strict');who,pin=self.planning('strict')
    self.add(2);self.screen('new-linked','same','1')
    result=self.cmd('prepare-worker',self.plan(who,pin,'mat','material'))
    print('STRICT_NEW_LINK',result.get('state'),result.get('edit_ready'),bool(result.get('grant')),flush=True)
    self.assertFalse(result.get('edit_ready') and result.get('grant'),'new related duplicate outside cohort was ignored')
 def test_strict_new_ambiguous_explicit_link(self):
    self.simple_issues([1]);self.edit(1,lambda i:i.update(body=i['body']+'\nref ticket OTHER-1'))
    self.screen('strict');who,pin=self.planning('strict')
    self.add(2);self.edit(2,lambda i:i.update(body=i['body']+'\nExplicit related #1 and ticket OTHER-2'))
    result=self.cmd('prepare-worker',self.plan(who,pin,'mat','material'))
    self.assertEqual(result.get('state'),'screened');self.assertFalse(result.get('edit_ready') or result.get('grant'))
    print('PASS ambiguous explicit related arrival outside cohort blocks strict grant',flush=True)
 def test_strict_undeclared_foreign_citation(self):
    self.simple_issues([1]);self.edit(1,lambda i:i.update(body=i['body']+'\nref ticket OTHER-1'))
    self.screen('strict');who,pin=self.planning('strict')
    plan=self.plan(who,pin,'mat','material')|{'method':'use ticket OTHER-999 for actual plan'}
    result=self.cmd('prepare-worker',plan,fail='PLANNING_UNVERIFIED_DEPENDENCY')
    print('PASS strict new foreign citation rejected',flush=True)
    self.assertFalse(result.get('edit_ready') and result.get('grant'),'ambiguous newly cited ticket improperly authorized edit')
if __name__=='__main__':unittest.main(defaultTest=[f'Independent.{n}' for n in Independent.__dict__ if n.startswith('test_')],verbosity=2)
