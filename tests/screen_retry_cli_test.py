"""Actual dispatcher CLI local REST/CAS with owner-authentic state history."""
import unittest
from workflow_test import Workflow,data,jsonfile
from role_filter_test import CLI
from studio.issue_store import decode
from durable_cli_test import DurableCLI

class Retry(CLI,Workflow):
    def setup_hold(self):
        a=self.claim_role('inspection');self.cmd('finish',self.start_job(a,'initial-inspector')|{'findings':[]})
        self.add_issues(1);self.screen(1)
        r=self.filtered('tick',['research']);who=self.start_job(r,'researcher')
        self.assertEqual(self.cmd('finish',who|dict(comparison=r['job']['comparison'],verdict='hold',reason='fresh approach needed'))['state'],'held')
        return r

    def record(self):
        return decode(jsonfile(self.root/'db')['issues']['1']['notes'][-1]['body'],self.project)

    def tip(self):
        db=jsonfile(self.root/'db');ref=db['refs']['refs/'+self.project.state_ref]
        tree=db['commits'][ref]['tree']
        import json
        return ref,json.loads(db['trees'][tree]['tree'][0]['content'])

    def test_repeat_no_screen_fresh_research(self):
        self.setup_hold();original_project=self.project.identity;previous=None;proof=None
        for cycle in range(3):
            r=self.record()
            # After the first retry, edit the final plan only.
            if cycle==1:
                db=jsonfile(self.root/'db');body=db['issues']['1']['body']
                self.assertIn('方針',body)
                import re
                db['issues']['1']['body']=re.sub(r'(?m)^方針[：:].*\Z','方針：replacement research direction',body)
                (self.root/'db').write_bytes(data(db))
            out=self.cmd('retry',dict(issue='1',seq=r['seq'],reason='retry policy '+str(cycle)))
            self.assertEqual((out['state'],out['screen_reused']),('screened',True),out)
            q=self.cmd('queue');self.assertEqual(q['next']['role'],'research');self.assertEqual(q['project'],original_project)
            r=self.filtered('tick',['research']);self.assertEqual(r['job']['role'],'research')
            self.assertNotEqual(r['job_id'],previous);previous=r['job_id']
            self.assertEqual(r['job']['retry_reason'],'retry policy '+str(cycle))
            if cycle>=1:self.assertEqual(r['job']['input_data']['proposal'],'replacement research direction')
            who=self.start_job(r,'researcher')
            self.assertEqual(self.cmd('finish',who|dict(comparison=r['job']['comparison'],verdict='hold',reason='fresh research still needs work'))['state'],'held')
            current=self.record()
            if proof:self.assertEqual(current['screen_retry_proof'],proof)
            proof=current['screen_retry_proof']
        db=jsonfile(self.root/'db')
        notes=[decode(n['body'],self.project) for n in db['issues']['1']['notes'] if n['body'].startswith(self.project.record_marker)]
        self.assertEqual(sum(r.get('role')=='screen' and r.get('event')=='finish' for r in notes),1)
        self.assertEqual(sum(r.get('role')=='research' and r.get('event')=='start' for r in notes),4)
        print('PASS actual CLI one screen, original research + three retries with fresh start',flush=True)

    def test_problem_changed_requires_screen(self):
        self.setup_hold();old=self.record();db=jsonfile(self.root/'db')
        db['issues']['1']['body']=db['issues']['1']['body'].replace('問題：','問題：new symptom ')
        (self.root/'db').write_bytes(data(db))
        r=self.cmd('retry',dict(issue='1',seq=old['seq'],reason='new symptom'))
        self.assertFalse(r['screen_reused']);self.assertEqual(r['state'],'discovered')
        self.assertEqual(self.cmd('queue')['next']['role'],'screen')
        self.screen(1)


    def screen_note_id(self,event):
        db=jsonfile(self.root/'db')
        for c in db['issues']['1']['notes']:
            if c['body'].startswith(self.project.record_marker):
                r=decode(c['body'],self.project)
                if r.get('role')=='screen' and r.get('event')==event:return c['id']
        self.fail('screen note missing')

    def edit_during_cas(self,event):
        (self.root/'edit-owner-during-commit').write_bytes(data({'issue':'1','id':self.screen_note_id(event)}))

    def test_retry_cas_screen_finish_receipt_changed(self):
        self.setup_hold();old=self.record();self.edit_during_cas('finish')
        out=self.cmd('retry',dict(issue='1',seq=old['seq'],reason='retry race'),fail='POST_CAS_UNCERTAIN')
        self.assertTrue(out['unknown'] and out['reconcile']);self.assertFalse(out['launch'] or out['run'])
        self.assertNotIn('screen_reused',out)
        self.assertEqual(self.cmd('queue')['blocked']['1'],'screen_retry_proof_invalid')
        self.assertFalse(self.filtered('tick',['research'])['launch'])
        print('PASS historical screen finish edit during retry CAS gives unknown/no research launch',flush=True)

    def test_claim_cas_receipt_changed_and_start_blocked(self):
        self.setup_hold();old=self.record()
        self.assertTrue(self.cmd('retry',dict(issue='1',seq=old['seq'],reason='retry'))['screen_reused'])
        self.edit_during_cas('start')
        out=self.filtered('tick',['research'],fail='POST_CAS_UNCERTAIN')
        self.assertTrue(out['unknown']);self.assertFalse(out['launch'] or out['run'])
        stale=self.record();self.assertEqual(stale['state'],'assigned')
        self.cmd('start',dict(job=stale['job'],thread='researcher'),fail='SCREEN_RETRY_PROOF_INVALID')
        print('PASS proof-bearing claim CAS historical start edit cannot launch research',flush=True)

    def test_after_retry_receipt_deleted_no_claim(self):
        self.setup_hold();old=self.record()
        self.assertTrue(self.cmd('retry',dict(issue='1',seq=old['seq'],reason='retry'))['screen_reused'])
        oldid=self.screen_note_id('claim');db=jsonfile(self.root/'db')
        issue=db['issues']['1'];issue['notes']=[c for c in issue['notes'] if c['id']!=oldid];issue['comments']-=1
        (self.root/'db').write_bytes(data(db))
        self.assertEqual(self.cmd('queue')['blocked']['1'],'screen_retry_proof_invalid')
        self.assertFalse(self.filtered('tick',['research'])['launch'])

class DurableRetry(Retry,DurableCLI):
    def test_native_screen_retry_then_durable_start_missing_receipt(self):
        self.setup_hold();old=self.record()
        self.assertTrue(self.cmd('retry',dict(issue='1',seq=old['seq'],reason='retry'))['screen_reused'])
        r=self.filtered('tick',['research']);req=self.admission(r,'durable-research')
        oldid=self.screen_note_id('finish');db=jsonfile(self.root/'db')
        issue=db['issues']['1'];issue['notes']=[c for c in issue['notes'] if c['id']!=oldid];issue['comments']-=1
        (self.root/'db').write_bytes(data(db));ref,before=self.tip()
        rejected=self.cmd('durable-start',req,fail='SCREEN_RETRY_PROOF_INVALID')
        self.assertFalse(rejected['launch'] or rejected['run']);self.assertNotIn('durable_launch',rejected)
        self.assertEqual(self.tip(),(ref,before))
        self.assertNotIn('durable-research',before.get('durable_runtime_v1',{}))
        print('PASS native screen -> retry -> deleted historical finish -> durable intent denied',flush=True)

    def test_native_screen_retry_valid_durable_start(self):
        self.setup_hold();old=self.record()
        self.assertTrue(self.cmd('retry',dict(issue='1',seq=old['seq'],reason='retry'))['screen_reused'])
        r=self.filtered('tick',['research']);intent,grant=self.launch(r,'durable-research')
        self.assertIsNone(grant)
        held=self.complete(intent,'fixture-retry-turn',dict(comparison=r['job']['comparison'],verdict='hold',reason='retry still needs work'))
        self.assertEqual(held['state'],'held')
        print('PASS valid owner screen proof permits native-to-durable research and verified callback',flush=True)
if __name__=='__main__':unittest.main(defaultTest=[f'Retry.{n}' for n in Retry.__dict__ if n.startswith('test_')]+[f'DurableRetry.{n}' for n in DurableRetry.__dict__ if n.startswith('test_')],verbosity=2)
