"""Real CLI + Blender on temporary fixtures. Only a local fake gh is used."""
import json
import subprocess
import sys
import unittest
from collections import Counter
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import dispatch_delta
from dispatch_drill import fixture
from studio.api import data, jsonfile, sha
from studio.capacity_migration import prepare, migrate
from studio.issue_store import initial,encode
from studio.project import Project


def expand(c):
    d=deepcopy(c)
    d["capacity"]["worker"]=4
    d["total_limit"]=7
    d["worker_ids"]+=["worker3","worker4"]
    return d


class Capacity(unittest.TestCase):
    def setUp(self):
        c=jsonfile(ROOT/"templates/dispatch-component.json")
        c["ready_backlog"]=4
        self.a,self.b=Project(c),Project(expand(c))
        b=initial(self.a)
        i=fixture(23)
        i['user']['login']=self.a.owner
        row=dict(seq=51,event="finish",issue="23",state="ready",source="previous",
                 role="research",basis=b['basis'],scope=["left"],requested_types=["mesh_vertex"])
        body=encode(row,self.a)
        i.update(comments=1,notes=[dict(id=11,body=body,user=i['user'])])
        b.update(seq=51,transition='a'*32,heads={'23':sha(body.encode())},pending=dict(issue='23',body=body))
        self.snap=('a'*40,b,{'23':i})

    def test_settings_and_fences(self):
        for key,value in [('state_ref','heads/state/other'),('worker_ids',['z','a','b','c']),
                          ('priorities',{'高':3}),('ready_backlog',5),('total_limit',6),
                          ('model',self.b.model|{'root':'/elsewhere'})]:
            with self.assertRaisesRegex(ValueError,'NON_CAPACITY_CHANGE'):
                prepare(self.a,Project(self.b.cfg|{key:value}),*self.snap)
        with self.assertRaisesRegex(ValueError,'CONFIG_WORKER'):
            Project(self.b.cfg|{'worker_ids':['a','a','b','c']})
        rev,b,i=self.snap
        for change in [dict(active={'job':{}}),dict(project='wrong'),dict(version=2),
                       dict(pending=dict(issue='23',body='edited'))]:
            with self.assertRaises(ValueError):
                prepare(self.a,self.b,rev,b|change,i)
        for kind in ('missing','duplicate','review_wait'):
            r,board,issues=deepcopy(self.snap)
            comments=issues['23']['notes']
            if kind=='missing':
                comments.clear()
            elif kind=='duplicate':
                comments.extend(deepcopy(comments))
            else:
                body=encode(dict(issue='23',job='1',role='worker',state='review_wait',seq=51,
                                 scope=['left'],event='finish',source='x',basis=board['basis'],
                                 resources=self.a.recorded_resources(['left'])),self.a)
                comments[0]['body']=board['pending']['body']=body
                board['heads']['23']=sha(body.encode())
            with self.assertRaises(ValueError):
                prepare(self.a,self.b,r,board,issues)

    def test_cas_and_readback(self):
        original=deepcopy(self.snap)
        after,plan=prepare(self.a,self.b,*self.snap)
        self.assertEqual(self.snap,original)
        self.assertEqual({'project','seq','transition'},{k for k in after if after[k]!=original[1][k]})
        token=plan['plan_sha256']
        for case in ['paused_flag_missing','stale_plan','new_tip','changed_issue','conflict','uncertain','ok']:
            read,write=Mock(project=self.a),Mock(project=self.b)
            rev,b,issues=deepcopy(self.snap)
            if case=='changed_issue':issues['23']['body']+='!'
            read.state_history.return_value=[(rev if seq==b["seq"] else format(seq+1,"040x"),
                dict(b,seq=seq),format(seq,"040x") if seq else None) for seq in range(b["seq"],-1,-1)]
            read.snapshot.side_effect=[self.snap,('b'*40 if case=='new_tip' else rev,b,issues)]
            write.snapshot.return_value=('c'*40,after if case!='uncertain' else b,issues)
            if case=='conflict':write.commit.side_effect=ValueError('CAS')
            def go():
                return migrate(self.a,self.b,read,write,stopped=case!='paused_flag_missing',
                               expected='bad' if case=='stale_plan' else token)
            if case=='ok':self.assertTrue(go()['receipt_verified'])
            elif case in ['conflict','uncertain']:self.assertRaisesRegex(RuntimeError,'UNCERTAIN',go)
            else:self.assertRaises(ValueError,go)
            if case in ['conflict','uncertain','ok']:write.commit.assert_called_once_with(rev,after)
            else:write.commit.assert_not_called()
            write.post.assert_not_called()

    def test_offline_cli(self):
        cls=dispatch_delta.DeltaTest
        cls.setUpClass()
        self.addCleanup(cls.tearDownClass)
        f=cls()
        f.setUp()
        self.addCleanup(f.doCleanups)
        old=f.config
        new=f.root/'target.json'
        cfg=jsonfile(old)
        cfg['ready_backlog']=4
        old.write_bytes(data(cfg))
        new.write_bytes(data(expand(cfg)))
        db=f.root/'db';obj=jsonfile(db)
        for n in range(5,10):
            i=fixture(n);i['user']['login']=cfg['owner'];obj['issues'][str(n)]=i
        db.write_bytes(data(obj))
        def call(*args,fail=None):
            q=subprocess.run([sys.executable,'-m',*map(str,args)],cwd=ROOT,env=f.env,
                             capture_output=True,text=True,timeout=180,stdin=subprocess.DEVNULL)
            v=json.loads(q.stdout)
            self.assertEqual(q.returncode,2 if fail else 0,(q.stdout,q.stderr))
            if fail:self.assertIn(fail,v['error'])
            return v
        def change(src,dst):
            args=['studio.capacity_migration','--source',src,'--target',dst]
            prev=db.read_bytes()
            plan=call(*args)
            self.assertFalse(plan['published'])
            opts=['--publish','--expected-plan',plan['plan_sha256']]
            call(*args,*opts,fail='PAUSE_AND_PIN')
            self.assertEqual(db.read_bytes(),prev)
            response=call(*args,*opts,'--old-launcher-stopped')
            self.assertEqual(json.loads(prev)['issues'],jsonfile(db)['issues'])
            self.assertTrue(response['receipt_verified'])
            self.assertEqual(response['plan_sha256'],plan['plan_sha256'])
            self.assertEqual(response['receipts_verified'],4)
            f.config=dst
            call('studio.dispatch','queue','--config',src,fail='CONFIG_MISMATCH')
            return response
        for scope in ('left','right','hair','color'):
            claim=call('studio.dispatch','tick','--live','--research-only','--config',old)
            f.research(claim,scope,scope)
        a=change(old,new);b=change(new,old);c=change(old,new)
        for field in ('basis','records_sha256','heads_sha256','pending_sha256'):
            self.assertEqual(a[field],b[field]);self.assertEqual(a[field],c[field])
        active={}
        for index in range(4):
            w=f.cmd('tick');self.assertEqual(w['job']['role'],'worker')
            active[w['job']['scope'][0]]=(w,f.start_worker(w,str(index)))
        self.assertEqual(len({v[1]['grant'] for v in active.values()}),4)
        f.cmd('extend',active['right'][1]|{'scope':['left']},fail='RESERVATION_CONFLICT')
        call('studio.capacity_migration','--source',new,'--target',old,fail='DRAIN_ACTIVE')
        research=f.cmd('tick');self.assertEqual(research['job']['role'],'research')
        f.research(research,'object','extra')
        r1=f.cmd('tick');self.assertEqual(r1['job']['role'],'research')
        f.cmd('start',{'job':r1['job_id'],'thread':'agent1'})
        r2=f.cmd('tick');self.assertEqual(r2['job']['role'],'research')
        f.cmd('start',{'job':r2['job_id'],'thread':'agent2'})
        self.assertFalse(f.cmd('tick')['launch'])
        f.submit(*active['left'],'left',0,[0,0,.1])
        review=f.cmd('tick');self.assertEqual(review['job']['role'],'review')
        f.cmd('start',{'job':review['job_id'],'thread':'critic'})
        last=f.cmd('tick');self.assertEqual(last['job']['scope'],['object'])
        f.start_worker(last,'4')
        q=f.cmd('queue')
        self.assertEqual(Counter(j['role'] for j in q['active_jobs']),dict(research=2,worker=4,review=1))
        self.assertTrue(all(j['state']=='running' for j in q['active_jobs']))
        self.assertEqual(q['effective_max'],7)
        self.assertFalse(f.cmd('tick')['launch'])


if __name__=='__main__':
    unittest.main(verbosity=2)
